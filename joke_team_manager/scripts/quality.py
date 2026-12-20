"""Local candidate, test and release records. The caller owns the transaction."""

import json

ACTIONS = frozenset(
    {"candidate", "quality", "check", "signoff", "product-check", "accept", "release"}
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_candidates (
    seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, iteration TEXT NOT NULL,
    details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS quality_iteration ON quality_candidates(iteration, seq);
CREATE TABLE IF NOT EXISTS quality_events (
    id INTEGER PRIMARY KEY, candidate TEXT NOT NULL REFERENCES quality_candidates(id),
    action TEXT NOT NULL, details TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS quality_history ON quality_events(candidate, id);
"""


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空文本")
    return value.strip()


def _fields(data, names):
    return {name: _text(data.get(name), name) for name in names.split()}


def _values(data, field):
    values = data.get(field)
    if not isinstance(values, list) or not values:
        raise ValueError(f"{field} 必须是非空列表")
    return list(dict.fromkeys(_text(value, field) for value in values))


def _role(db, actor, *, active_only=False):
    row = db.execute("SELECT role, status FROM members WHERE id=?", (actor,)).fetchone()
    if (
        not row
        or row["status"] not in ("active", "draining")
        or (active_only and row["status"] != "active")
    ):
        raise ValueError("成员不存在或已停止工作")
    return row["role"]


def _new_candidate(db, candidate, actor, role, data):
    if role not in ("dev_lead", "dev"):
        raise ValueError("只能由开发组长或开发提交候选")
    record = _fields(data, "iteration revision location")
    # The CLI binds the confirmed PRD. Legacy iterations have no revision.
    prd = data.get("prd_revision")
    record["prd_revision"] = None if prd is None else _text(prd, "prd_revision")
    record.update(actor=actor, cases=_values(data, "cases"), authors=_values(data, "authors"))
    for author in record["authors"]:
        if not db.execute("SELECT 1 FROM members WHERE id=?", (author,)).fetchone():
            raise ValueError(f"未登记的实现人 {author}")
    previous = db.execute(
        "SELECT details FROM quality_candidates WHERE id=?", (candidate,)
    ).fetchone()
    if previous:
        existing = json.loads(previous["details"])
        existing.setdefault("prd_revision", None)
        if existing != record:
            raise ValueError("候选已存在且内容不同，请使用新的候选编号")
        return
    db.execute(
        "INSERT INTO quality_candidates(id,iteration,details) VALUES(?,?,?)",
        (candidate, record["iteration"], json.dumps(record, ensure_ascii=False)),
    )


def _snapshot(db, candidate):
    row = db.execute("SELECT * FROM quality_candidates WHERE id=?", (candidate,)).fetchone()
    if not row:
        raise ValueError("候选不存在")
    spec = json.loads(row["details"])
    spec.setdefault("prd_revision", None)
    current = not db.execute(
        "SELECT 1 FROM quality_candidates WHERE iteration=? AND seq>?",
        (row["iteration"], row["seq"]),
    ).fetchone()
    checks, releases = {}, []
    signoff = product_check = acceptance = None
    # Results and decisions stay attached to the exact evidence on which they were made.
    for event in db.execute(
        "SELECT * FROM quality_events WHERE candidate=? ORDER BY id", (candidate,)
    ):
        item = dict(json.loads(event["details"]), id=event["id"], at=event["created_at"])
        if event["action"] == "check":
            checks[item["case"]] = item
            signoff = product_check = acceptance = None
        elif event["action"] == "signoff":
            signoff, product_check, acceptance = item, None, None
        elif event["action"] == "product-check":
            product_check, acceptance = item, None
        elif event["action"] == "accept":
            acceptance = item
        else:
            releases.append(item)
    results = {checks.get(case, {}).get("result", "blocked") for case in spec["cases"]}
    result = "fail" if "fail" in results else "pass" if results == {"pass"} else "blocked"
    bugs = [
        task["id"]
        for task in db.execute(
            """SELECT id FROM tasks WHERE iteration=? AND kind='bug'
           AND status NOT IN ('done','cancelled') ORDER BY id""",
            (row["iteration"],),
        )
    ]
    return dict(
        spec,
        candidate=candidate,
        current=current,
        result=result,
        checks=checks,
        signoff=signoff,
        product_check=product_check,
        acceptance=acceptance,
        open_bugs=bugs,
        releases=releases,
    )


def _qa_record(db, action, actor, data, state):
    if actor in state["authors"] or actor == state["actor"]:
        raise ValueError("实现人和提交人不得独立验收同一候选")
    if action == "check":
        item = _fields(data, "case result environment steps expected actual evidence")
        if item["case"] not in state["cases"] or item["result"] not in ("pass", "fail", "blocked"):
            raise ValueError("用例不在清单中或测试结论无效")
        item["method"] = data.get("method", "tested")
        if item["method"] not in ("tested", "review", "self_test", "untested"):
            raise ValueError("未知验收方法")
        if item["method"] != "tested" and item["result"] != "blocked":
            raise ValueError("代码审查、开发自测或未测项不能代替独立实测")
        old = state["checks"].get(item["case"])
        if old:
            if old["result"] == "fail" and item["result"] != "fail":
                raise ValueError("失败用例修复后请提交新候选再复测")
            if type(data.get("supersedes")) is not int or data["supersedes"] != old["id"]:
                raise ValueError(f"已有用例记录，请核实后传 supersedes={old['id']}")
        return item
    qa = db.execute("""SELECT id,role FROM members WHERE role IN ('qa','qa_lead')
                       AND status IN ('active','draining')""").fetchall()
    if len(qa) > 1 and not any(m["id"] == actor and m["role"] == "qa_lead" for m in qa):
        raise ValueError("多人 QA 须由 QA 组长汇总结论")
    if state["result"] == "pass":
        if state["open_bugs"]:
            raise ValueError("本轮仍有未关闭缺陷，不能签署通过")
        if not any(check["actor"] == actor for check in state["checks"].values()):
            raise ValueError("QA 负责人必须亲测至少一项必验用例")
    return {"result": state["result"]}


def _decision(action, actor, data, state):
    item = _fields(data, "decision evidence")
    if item["decision"] not in ("accept", "reject"):
        raise ValueError("核验或验收结论只能为 accept 或 reject")
    approved = item["decision"] == "accept"
    signoff = state["signoff"]
    if action == "product-check":
        item.update(_fields(data, "prd_revision"))
        if item["prd_revision"] != state["prd_revision"]:
            raise ValueError("产品核验必须对应候选绑定的定稿 PRD")
        if not signoff:
            raise ValueError("产品核验前需 QA 签署结论")
        if (
            actor in state["authors"]
            or actor == state["actor"]
            or actor == signoff["actor"]
            or any(check["actor"] == actor for check in state["checks"].values())
        ):
            raise ValueError("产品核验人须独立于开发和 QA")
    elif approved and state["prd_revision"] is not None:
        review = state["product_check"]
        if (
            not review
            or review["decision"] != "accept"
            or review["prd_revision"] != state["prd_revision"]
        ):
            raise ValueError("需产品按同版 PRD 核验通过")
        if review["actor"] == actor:
            raise ValueError("PM 不得兼任同一候选的产品核验人")
    if approved and (not signoff or signoff["result"] != "pass" or state["open_bugs"]):
        raise ValueError("需 QA 签署通过且无未关闭缺陷")
    return item


def _release_record(data, state):
    item = _fields(data, "operation repo target revision result evidence")
    if item["operation"] not in (
        "push",
        "pr",
        "merge",
        "tag",
        "release",
        "deploy",
        "install",
        "rollback",
    ):
        raise ValueError("未知发布动作")
    if item["revision"] != state["revision"]:
        raise ValueError("发布目标版本与验收版本不符")
    if item["result"] == "stopped":
        item.update(_fields(data, "reason"))
        for key in ("authorization", "observed"):
            if key in data:
                item.update(_fields(data, key))
        return item
    if item["result"] != "verified":
        raise ValueError("发布记录只能为 verified 或 stopped")
    if not state["acceptance"] or state["acceptance"]["decision"] != "accept" or state["open_bugs"]:
        raise ValueError("PM 最终验收未通过或仍有未关闭缺陷")
    item.update(_fields(data, "authorization observed"))
    if item["observed"] != item["revision"]:
        raise ValueError("实际版本与验收版本不一致，请登记停止原因并复核")
    for old in state["releases"]:
        if old["result"] == "verified" and all(
            old[key] == item[key] for key in ("operation", "repo", "target")
        ):
            raise ValueError("同一候选的此操作已经核验，禁止重复登记")
    return item


def run(db, action, data):
    """Validate a record and append local evidence. No repository or network operations."""
    if action not in ACTIONS:
        raise ValueError("未知验收操作")
    candidate = _text(data.get("candidate"), "candidate")
    if action == "quality":
        return _snapshot(db, candidate)
    actor = _text(data.get("actor"), "actor")
    role = _role(db, actor, active_only=action == "product-check")
    if action == "candidate":
        _new_candidate(db, candidate, actor, role, data)
    state = _snapshot(db, candidate)
    if not state["current"]:
        raise ValueError("已存在本轮更新的候选，旧候选只允许查询")
    if action == "candidate":
        return state
    if action in ("check", "signoff") and role in ("qa", "qa_lead"):
        item = _qa_record(db, action, actor, data, state)
    elif (action, role) in (("product-check", "product"), ("accept", "pm")):
        item = _decision(action, actor, data, state)
    elif action == "release" and role == "release":
        item = _release_record(data, state)
    else:
        raise ValueError("岗位不匹配，无法登记此记录")
    item["actor"] = actor
    event = db.execute(
        "INSERT INTO quality_events(candidate,action,details) VALUES(?,?,?)",
        (candidate, action, json.dumps(item, ensure_ascii=False)),
    )
    return dict(item, id=event.lastrowid, candidate=candidate)
