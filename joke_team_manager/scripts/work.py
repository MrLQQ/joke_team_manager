"""Work queue. Call within one BEGIN IMMEDIATE transaction."""

import json
import time

import prd
import selection
from store import DEV, QA, field, ident, member, need, row

ASSIGNEES = {
    "dev": DEV,
    "qa": QA,
    "release": {"release"},
    "product": {"product"},
    "research": {"pm"},
    "plan": {"pm", "dev_lead", "qa_lead", "qa"},
}
ORDER = "priority,first_at,id"
CLOSED = {"done", "cancelled"}


def task(db, key):
    t = row(db, "SELECT * FROM tasks WHERE id=?", key)
    need(t, f"工单不存在 {key}")
    return dict(t)


def iteration(db, name):
    need(row(db, "SELECT 1 FROM iterations WHERE id=?", name), "迭代尚未登记")
    return name


def update(db, t, **changes):
    # Column names come from local keyword arguments only.
    cols = ",".join(f"{key}=?" for key in changes)
    cur = db.execute(
        f"UPDATE tasks SET {cols},updated=?,version=version+1 WHERE id=? AND version=?",
        (*changes.values(), time.time_ns(), t["id"], t["version"]),
    )
    need(cur.rowcount == 1, "工单状态已变化，请重新读取")
    return task(db, t["id"])


def lead(db, roles):
    result = row(
        db,
        """SELECT id FROM members WHERE role=? AND status='active'""",
        "dev_lead" if roles == DEV else "qa_lead",
    )
    return result[0] if result else None


def can_assign(db, who, kind):
    role = member(db, who)["role"]
    if role == "pm":
        return
    need(
        (kind in ("dev", "bug") and role == "dev_lead")
        or (kind == "qa" and (role == "qa_lead" or (role == "qa" and not lead(db, QA)))),
        "只有 PM 或相应组长可分配",
    )


def priority(data):
    p = data.get("priority", 2)
    need(type(p) is int and p in range(4), "priority 需要 0 至 3 的整数")
    return p


def check_pair(db, primary, backup):
    member(db, primary, DEV)
    if backup is not None:
        member(db, backup, DEV)
        need(primary != backup, "主备不能相同")


def insert(
    db,
    d,
    kind,
    assignee,
    *,
    status="queued",
    primary=None,
    backup=None,
    tester=None,
    source=None,
    target=None,
    fingerprint=None,
):
    key, it = ident(d), iteration(db, ident(d, "iteration"))
    revision = None if kind in prd.DISCOVERY else prd.baseline(db, it)
    if "prd_revision" in d:
        need(d["prd_revision"] == revision, "工单引用了过期的 PRD")
    now = time.time_ns()
    db.execute(
        """INSERT INTO tasks(id,iteration,kind,scope,criteria,priority,status,assignee,
        primary_dev,backup,tester,source,target,fingerprint,first_at,updated,details,prd_revision)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            key,
            it,
            kind,
            field(d, "scope"),
            field(d, "criteria"),
            priority(d),
            status,
            assignee,
            primary,
            backup,
            tester,
            source,
            target,
            fingerprint,
            now,
            now,
            json.dumps(d, ensure_ascii=False),
            revision,
        ),
    )
    deps = d.get("depends", [])
    need(isinstance(deps, list), "depends 应为工单号数组")
    for dep in deps:
        need(isinstance(dep, str) and dep != key, "依赖编号无效")
        need(task(db, dep)["status"] != "cancelled", "不能依赖取消的任务")
        db.execute("INSERT INTO deps VALUES(?,?)", (key, dep))
    return task(db, key)


def create_task(db, d, who):
    kind, owner = field(d, "kind"), ident(d, "assignee")
    need(kind in ASSIGNEES, "未知工单类型，缺陷请用 bug")
    can_assign(db, who, kind)
    member(db, owner, ASSIGNEES[kind])
    primary = owner if kind == "dev" else None
    if primary:
        check_pair(db, owner, d.get("backup"))
    else:
        need(d.get("backup") is None, "只有开发任务能指定备开发")
    return insert(db, d, kind, owner, primary=primary, backup=d.get("backup"))


def eligible(db, who, p):
    if not who:
        return False
    m = member(db, who, active=False)
    if m["role"] not in DEV or m["status"] != "active":
        return False
    return not row(
        db,
        """SELECT 1 FROM tasks WHERE assignee=? AND priority<?
            AND (status='running' OR id IN (SELECT id FROM ready))""",
        who,
        p,
    )


def defect(db, d, who):
    member(db, who, QA)
    it, fp = iteration(db, ident(d, "iteration")), field(d, "fingerprint")
    revision = prd.baseline(db, it)
    for key in ("observed", "steps", "severity", "evidence", "found_in"):
        field(d, key)
    old = row(
        db,
        "SELECT id,status,prd_revision FROM tasks WHERE kind='bug' AND iteration=? AND fingerprint=?",
        it,
        fp,
    )
    if old:
        need(
            old["status"] not in CLOSED,
            f"旧缺陷 {old['id']} 已结单。复发时用新指纹登记回归单，source 关联旧编号",
        )
        need(old["prd_revision"] == revision, "已有旧版缺陷，请先复核并关联当前定稿")
        return {"duplicate_of": old[0], "evidence_in_history": True}
    source, target = d.get("source"), d.get("target")
    if source is not None:
        ident(d, "source")
        task(db, source)
    need(target is None or isinstance(target, str) and target, "target 必须是有效工单号")
    primary = backup = owner = None
    if target:
        t = task(db, target)
        need(
            t["iteration"] == it and t["kind"] == "dev" and t["status"] != "cancelled",
            "target 必须是修复目标迭代的开发任务",
        )
        need(t["prd_revision"] == revision, "旧版开发单只可作 source，请选新版 target 或交组长定责")
        primary, backup = t["primary_dev"], t["backup"]
        for candidate in (primary, backup):
            if eligible(db, candidate, priority(d)):
                owner = candidate
                break
    state = "queued"
    if not owner:
        owner = lead(db, DEV) or row(db, "SELECT id FROM members WHERE role='pm'")[0]
        state = "triage"
    # Keep the source and target references, not stale ownership copies.
    return insert(
        db, d, "bug", owner, status=state, tester=who, source=source, target=target, fingerprint=fp
    )


def sync_wakes(db):
    # Advisory queue only. Nothing here can send a message.
    db.execute("""DELETE FROM wakes WHERE member NOT IN
           (SELECT assignee FROM ready UNION SELECT assignee FROM tasks WHERE status='triage'
            UNION SELECT to_id FROM transfers)
           OR member NOT IN (SELECT id FROM members WHERE status='active')
           OR member IN (SELECT assignee FROM tasks WHERE status='running')""")
    db.execute(
        """INSERT OR IGNORE INTO wakes(member,token)
        SELECT id,? FROM members WHERE status='active'
        AND id IN (SELECT assignee FROM ready UNION SELECT assignee FROM tasks WHERE status='triage'
                   UNION SELECT to_id FROM transfers)
        AND id NOT IN (SELECT assignee FROM tasks WHERE status='running')""",
        (time.time_ns(),),
    )


def current(db, who):
    return row(db, "SELECT * FROM tasks WHERE assignee=? AND status='running'", who)


def matches(db, task, expected):
    if (
        not task
        or task["id"] != ident(expected, "expected_id")
        or task["version"] != expected.get("expected_version")
    ):
        return False
    if (
        "expected_plan" in expected
        and selection.plan_version(db, task["id"]) != expected["expected_plan"]
    ):
        return False
    # Older ordinary dispatches need no effort field. An assessed cost comparison
    # requires the complete preflight, including when it chose the regular option.
    profile = selection.assessment(db, task)
    if not profile or not profile.get("costs"):
        return "expected_thinking" not in expected
    if "expected_thinking" not in expected or "expected_plan" not in expected:
        return False
    current = selection.recommend(selection.policy(db), profile, db, task)
    return current["tool_args"].get("thinking") == expected["expected_thinking"]


def take(db, who, action, d):
    """Return the running task or leave the next task ready for a new turn."""
    m = member(db, who, active=False)
    running = current(db, who)
    guarded = action == "claim" and any(
        k in d for k in ("expected_id", "expected_version", "expected_plan", "expected_thinking")
    )
    if guarded:
        if "expected_thinking" in d:
            need(
                type(d.get("expected_plan")) is int and field(d, "expected_thinking"),
                "请传递预检返回的完整选型信息",
            )
        need(
            "expected_id" in d
            and type(d.get("expected_version")) is int
            and ("expected_plan" not in d or type(d["expected_plan"]) is int),
            "领取指定工单需要同时提供 expected_id 和整数 expected_version",
        )
        need(not running and m["status"] == "active", "成员状态已变化，请重新核对队列")
    if running and action != "checkpoint":
        return dict(running), None
    if m["status"] == "draining":
        return (dict(running) if running else None), None
    need(m["status"] == "active", "该成员不在本轮排班")
    next_task = row(db, f"SELECT * FROM ready WHERE assignee=? ORDER BY {ORDER} LIMIT 1", who)
    if guarded:
        need(
            matches(db, next_task, d),
            "队首、版本或选型已变化，请重新核对队列和模型选择",
        )
    if running:
        if (
            not next_task
            or next_task["priority"] >= running["priority"]
            or next_task["priority"] > 1
        ):
            # Team coverage can change during a turn without an explicit replan.
            stays_first = not next_task or tuple(
                running[k] for k in ("priority", "first_at", "id")
            ) < tuple(next_task[k] for k in ("priority", "first_at", "id"))
            replan = d.get("replan") is True
            if not ((replan and stays_first) or selection.premium_session(d.get("session"))):
                return dict(running), None
            need(
                all(d.get(k) == running[k] for k in ("id", "version") if replan or k in d),
                "阶段变更请核对当前工单和版本",
            )
            change = selection.switch(db, dict(running), d.get("session"))
            if not change:
                return dict(running), None
            paused = update(db, running, status="retest" if running["tester"] == who else "queued")
            if stays_first:
                change["version"] = paused["version"]
                return None, change
        else:
            update(db, running, status="retest" if running["tester"] == who else "queued")
    if not next_task:
        return None, None
    if action != "claim":
        switch = selection.switch(db, dict(next_task), d.get("session"))
        if switch:
            return None, switch
    return update(db, next_task, status="running"), None


def transfer(db, action, d, who, t):
    key = t["id"]
    request = row(db, "SELECT * FROM transfers WHERE task=?", key)
    if action == "offer":
        need(not request, "已有交接等待确认")
        field_name = d.get("field", "assignee")
        need(field_name in {"assignee", "tester"}, "仅支持 assignee 或 tester")
        need(who == t[field_name], "由当前负责人发起交接")
        need(t["status"] != "triage", "先由组长分配实际修复人")
        is_qa = t["kind"] == "bug" and (field_name == "tester" or t["tester"] == who)
        roles = (QA if is_qa else DEV) if t["kind"] == "bug" else ASSIGNEES[t["kind"]]
        dest = ident(d, "to")
        member(db, dest, roles)
        need(dest != who, "接手人相同")
        need(
            not (t["status"] == "running" and t["assignee"] != who),
            "他人正在修复，先等到安全节点再移交复测",
        )
        if t["status"] == "running":
            t = update(db, t, status="retest" if t["tester"] == who else "queued")
        db.execute(
            "INSERT INTO transfers VALUES(?,?,?,?,?,?)",
            (key, who, dest, field_name, field(d, "note"), t["version"]),
        )
        return {"pending": key, "to": dest}
    need(request, "没有待确认交接")
    if action == "withdraw":
        need(who == request["from_id"] or member(db, who)["role"] == "pm", "无权撤回")
        db.execute("DELETE FROM transfers WHERE task=?", (key,))
        return {"withdrawn": key}
    need(request["to_id"] == who and t["version"] == request["version"], "接手人或版本不符")
    if t["kind"] == "bug":
        roles = QA if t["tester"] == request["from_id"] else DEV
    else:
        roles = ASSIGNEES[t["kind"]]
    member(db, who, roles)
    changes = {request["field"]: who}
    if t["tester"] == request["from_id"]:
        changes["tester"] = who
        if t["assignee"] == t["tester"]:
            changes["assignee"] = who
    db.execute("DELETE FROM transfers WHERE task=?", (key,))
    return update(db, t, **changes)


def run(db, action, d):
    who = ident(d, "actor")
    m = member(db, who, active=False)
    need(m["status"] in ("active", "draining"), "成员未在岗")
    if action == "iteration":
        member(db, who, {"pm"})
        db.execute(
            "INSERT INTO iterations VALUES(?,?,?)",
            (ident(d), field(d, "goal"), field(d, "criteria")),
        )
        db.execute("INSERT INTO prds VALUES(?,'research',NULL,'{}')", (ident(d),))
        return d
    if action == "task":
        return create_task(db, d, who)
    if action == "bug":
        return defect(db, d, who)
    if action in {"claim", "checkpoint"}:
        before = current(db, who)
        if action == "checkpoint":
            field(d, "note")
        if before and before["kind"] not in prd.DISCOVERY:
            state = prd.snapshot(db, before["iteration"])
            if (
                state["stage"] not in ("ready", "legacy")
                or state["revision"] != before["prd_revision"]
            ):
                need(action == "checkpoint", "PRD 变化，请在安全点用 checkpoint 或 block 暂停")
                update(db, before, status="blocked")
        after, switch = take(db, who, action, d)
        return {
            "current": after,
            "acquired": bool(after and (not before or before["id"] != after["id"])),
            "previous": before["id"] if before else None,
            **({"switch": switch} if switch else {}),
        }
    if action == "wake-sent":
        target = ident(d, "recipient")
        member(db, who)
        need(
            row(
                db,
                "SELECT 1 FROM routes WHERE sender=? AND recipient=? AND purpose=?",
                who,
                target,
                ident(d, "purpose"),
            ),
            "无对应通信依据记录",
        )
        cur = db.execute(
            "UPDATE wakes SET sent=? WHERE member=? AND token=? AND sent IS NULL",
            (field(d, "receipt"), target, d.get("token")),
        )
        need(cur.rowcount == 1, "唤醒已经变更或已发出，请先核实")
        return {"recorded": target}
    if action == "wake-return":
        # Only the receiver can acknowledge a delivered but obsolete dispatch.
        # The successor wake is created by sync_wakes in the same transaction.
        session = d.get("session")
        need(selection.waiting(db, who, session), "请确认接续人和原通信方向")
        field(d, "note")
        receipt = row(db, "SELECT sent FROM wakes WHERE member=? AND token=?", who, d.get("token"))
        need(receipt and receipt["sent"], "唤醒未发送或已变化")
        last = row(
            db,
            "SELECT payload FROM events WHERE action='wake-sent' AND ref=? ORDER BY seq DESC LIMIT 1",
            who,
        )
        sent = json.loads(last["payload"]) if last else {}
        expected = sent.get("claim")
        need(
            sent.get("actor") == session["coordinator"]
            and sent.get("purpose") == session["purpose"]
            and sent.get("token") == d["token"]
            and sent.get("receipt") == receipt["sent"]
            and isinstance(expected, dict)
            and type(expected.get("expected_version")) is int,
            "没有对应的派单记录",
        )
        head = row(db, f"SELECT * FROM ready WHERE assignee=? ORDER BY {ORDER} LIMIT 1", who)
        need(head and not matches(db, head, expected), "派单仍适用或无下一单，不重复唤醒")
        db.execute("DELETE FROM wakes WHERE member=?", (who,))
        return {"returned": expected["expected_id"], "pending": head["id"]}
    t = task(db, ident(d))
    need(t["status"] not in CLOSED, "任务已结束")
    if "version" in d:
        need(d["version"] == t["version"], "过期回执，请重新核对工单")
    if action in {"offer", "receive", "withdraw"}:
        return transfer(db, action, d, who, t)
    need(not row(db, "SELECT 1 FROM transfers WHERE task=?", t["id"]), "先完成或撤回交接")
    bug = t["kind"] == "bug"
    if t["kind"] not in prd.DISCOVERY and action not in ("cancel", "block"):
        revision = prd.baseline(db, t["iteration"])
        if action == "rebind":
            can_assign(db, who, t["kind"])
            need(
                revision and revision == field(d, "prd_revision") and t["prd_revision"] != revision,
                "请核对旧任务和新定稿",
            )
            need(t["status"] != "running", "先在安全点暂停旧任务")
            field(d, "note")
            changes = {"prd_revision": revision, "criteria": field(d, "criteria")}
            if bug and t["tester"] == t["assignee"]:
                changes["status"] = "blocked"  # Requires integration of a fresh candidate.
            return update(db, t, **changes)
        need(t["prd_revision"] == revision, "工单仍绑定旧 PRD，请复核后改派或重新关联")
    if action == "pair":
        can_assign(db, who, "dev")
        need(t["kind"] == "dev", "请指定开发任务")
        primary = ident(d, "primary")
        check_pair(db, primary, d.get("backup"))
        return update(db, t, primary_dev=primary, backup=d.get("backup"))
    if action == "dispatch":
        can_assign(db, who, "bug")
        need(bug and t["status"] in ("triage", "queued"), "已经开工的缺陷需先移交")
        owner = ident(d, "assignee")
        member(db, owner, DEV)
        field(d, "note")
        return update(db, t, assignee=owner, status="queued")
    if action in {"cancel", "priority"}:
        member(db, who, {"pm"})
        field(d, "note")
        if action == "priority":
            need("priority" in d, "缺少 priority")
            return update(db, t, priority=priority(d))
        need(t["status"] != "running", "先确认停止点并暂停")
        return update(db, t, status="cancelled")
    if action == "integrate":
        member(db, who, DEV)
        replacing = t["status"] in ("retest", "blocked") and t["tester"] == t["assignee"]
        need(
            bug
            and (t["status"] == "fixed" or replacing)
            and (m["role"] == "dev_lead" or not lead(db, DEV)),
            "请由集成人确认已修复缺陷，复测中请先暂停",
        )
        candidate = field(d, "candidate")
        record = row(
            db,
            "SELECT * FROM quality_candidates WHERE iteration=? ORDER BY seq DESC LIMIT 1",
            t["iteration"],
        )
        need(record and record["id"] == candidate, "需要本轮最新候选")
        need(
            json.loads(record["details"]).get("prd_revision") == t["prd_revision"],
            "缺陷必须集成到当前 PRD 对应的候选",
        )
        revision = json.loads(record["details"])["revision"]
        for old_id in (t["candidate"], json.loads(t["details"])["found_in"]):
            if not old_id:
                continue
            previous = row(db, "SELECT details FROM quality_candidates WHERE id=?", old_id)
            old_revision = json.loads(previous[0])["revision"] if previous else old_id
            need(candidate != old_id and old_revision != revision, "复测需要不同的候选和构建")
        member(db, t["tester"], QA)
        return update(db, t, status="retest", assignee=t["tester"], candidate=candidate)
    need(t["assignee"] == who, "只能操作自己名下的任务")
    if action == "resume":
        need(t["status"] == "blocked", "任务未阻塞")
        if bug and t["tester"] == who:
            candidate = row(db, "SELECT details FROM quality_candidates WHERE id=?", t["candidate"])
            need(
                candidate
                and json.loads(candidate["details"]).get("prd_revision") == t["prd_revision"],
                "请先集成对应新定稿的候选",
            )
        field(d, "note")
        return update(db, t, status="retest" if t["tester"] == who else "queued")
    need(t["status"] == "running", "先领取任务")
    if action == "block":
        field(d, "note")
        outcome = update(db, t, status="blocked")
    elif action == "finish":
        field(d, "evidence")
        if bug:
            need(m["role"] in DEV, "复测人请用 retest")
        outcome = update(db, t, status="fixed" if bug else "done")
    elif action == "retest":
        need(bug and t["tester"] == who and m["role"] in QA, "仅当前复测人可复测")
        field(d, "evidence")
        current_candidate = row(
            db,
            "SELECT * FROM quality_candidates WHERE iteration=? ORDER BY seq DESC LIMIT 1",
            t["iteration"],
        )
        need(
            current_candidate
            and current_candidate["id"] == t["candidate"] == field(d, "candidate"),
            "拒绝旧候选回执",
        )
        spec = json.loads(current_candidate["details"])
        need(spec.get("prd_revision") == t["prd_revision"], "候选的 PRD 已过期")
        need(who not in spec["authors"] and who != spec["actor"], "不能复测自己的实现")
        result = field(d, "result")
        need(result in {"pass", "fail"}, "需要 pass 或 fail")
        if result == "pass":
            outcome = update(db, t, status="done")
        else:
            owner = lead(db, DEV) or row(db, "SELECT id FROM members WHERE role='pm'")[0]
            outcome = update(db, t, status="triage", assignee=owner)
    else:
        raise ValueError("未知操作")
    after, switch = take(db, who, action, d)
    return {"result": outcome, "next": after, **({"switch": switch} if switch else {})}
