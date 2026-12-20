"""Plan a Codex turn from the current work, never from the member's job title."""

import json
from datetime import date, datetime
from pathlib import Path

import advanced
import catalog
from store import event, field, ident, member, need, row

ACTIONS = {"model-sync", "model-plan", "model-assess", "model-status"}
GOALS = ("economy", "balanced", "quality")
LEVELS = ("simple", "standard", "complex", "critical")
GUIDE = Path(__file__).resolve().parents[1] / "assets" / "model-guide.json"


def today():
    return date.today()


def read_file(data, key):
    path = Path(field(data, key))
    need(path.is_absolute() and path.is_file(), f"{key} 需指定本地文件的绝对路径")
    need(path.stat().st_size <= 8 * 1024 * 1024, f"{key} 资料过大，请仅保留所需字段")
    return path.read_text(encoding="utf-8")


def read_models(data):
    raw = json.loads(read_file(data, "catalog"))
    models = {k: sorted(v) for k, v in catalog.load_models(raw).items()}
    checked = today()
    payload = raw.get("result", raw)
    if "models" in payload or "fetched_at" in payload:
        stamp = field(payload, "fetched_at").replace("Z", "+00:00")
        checked = datetime.fromisoformat(stamp).astimezone().date()
    else:
        checked = datetime.fromtimestamp(Path(data["catalog"]).stat().st_mtime).date()
    need(checked <= today(), "模型目录的采集日期异常")
    return models, checked.isoformat()


def policy(db):
    if row(db, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_policy'"):
        return json.loads(row(db, "SELECT value FROM model_policy WHERE id=1")[0])
    base = json.loads(GUIDE.read_text(encoding="utf-8"))
    return dict(base, models={}, catalog_checked=None, source_kind="bundled")


def status(config):
    def due(key):
        stamp = config[key]
        return not stamp or not 0 <= (today() - date.fromisoformat(stamp)).days < 7

    return {
        "source": config["source"],
        "source_kind": config["source_kind"],
        "guide_checked": config["checked"],
        "catalog_checked": config["catalog_checked"],
        "model_count": len(config["models"]),
        "guide_due": due("checked"),
        "catalog_due": due("catalog_checked"),
    }


def sync(db, config, data):
    member(db, ident(data, "actor"), {"pm"})
    models, checked = read_models(data)
    changed = config["models"] != models
    if "guide" in data:
        config["tasks"] = catalog.load_guide(read_file(data, "guide"))
        fetched = datetime.fromtimestamp(Path(data["guide"]).stat().st_mtime).date()
        need(fetched <= today(), "指南日期异常")
        config.update(checked=fetched.isoformat(), source_kind="reviewed")
    elif changed and config["models"]:
        # A changed picker calls for a fresh official comparison, not a guess
        # based on model numbering. Do not discard the previous good guide.
        raise ValueError("模型目录已变化，请同时提供最新官方指南 guide")
    config.update(models=models, catalog_checked=checked)
    db.execute(
        "CREATE TABLE IF NOT EXISTS model_policy(id INTEGER PRIMARY KEY, value TEXT NOT NULL)"
    )
    db.execute("INSERT OR REPLACE INTO model_policy VALUES(1,?)", (json.dumps(config),))
    return dict(status(config), catalog_changed=changed)


def goal(profile, tasks):
    need(isinstance(profile, dict), "需要当前阶段的 profile")
    activity = field(profile, "activity")
    level = field(profile, "level")
    need(activity in tasks and level in LEVELS, "未知任务场景或难度")
    keys = {"activity", "level", "goal", "conflict", "high_risk", "verified", "failures", "batch"}
    need(profile.keys() <= keys | advanced.FIELDS, "含未知的选型字段")
    advanced.validate(profile)
    for flag in ("conflict", "high_risk", "verified", "batch"):
        need(type(profile.get(flag, False)) is bool, f"{flag} 应为布尔值")
    failures = profile.get("failures", 0)
    need(type(failures) is int and failures >= 0, "failures 应为非负整数")
    preferred = profile.get("goal", "economy" if level == "simple" else "balanced")
    need(preferred in GOALS, "goal 应为 economy、balanced 或 quality")
    index = GOALS.index(preferred)
    reasons = [level]
    if level == "complex" or profile.get("verified") is False or failures:
        index = max(index, 1)
        reasons.append("复杂、难验证或已返工")
    if level == "critical" or profile.get("conflict") or profile.get("high_risk") or failures >= 2:
        index = 2
        reasons.append("关键决策、证据冲突、高风险或多次未通过")
    return activity, level, index, reasons


def recommend(config, profile, db=None, task=None):
    activity, level, index, reasons = goal(profile, config["tasks"])
    choices = config["tasks"][activity]
    target = choices[index]
    result = {
        "activity": activity,
        "level": level,
        "goal": GOALS[index],
        "recommended": {"model": target[0], "thinking": target[1]},
        "tool_args": {},
        "reasons": reasons,
    }
    health = status(config)
    if health["guide_due"] or health["catalog_due"]:
        result["reasons"].append("请刷新指南或模型目录，当前仅供参考")
        return result
    # Even if a future guide lists Max or Ultra, ordinary fallback must not
    # bypass the cost, availability and delegation checks.
    for model, effort in choices[index : index + 2]:
        if effort in advanced.MODES:
            continue
        if effort == "xhigh" and target[1] != "xhigh":
            continue
        if effort in config["models"].get(model, ()):
            result["tool_args"] = {"model": model, "thinking": effort}
            if [model, effort] != list(target):
                result["reasons"].append("首选不可用，采用同场景下一档可用组合")
            break
    advanced.consider(result, config["models"], choices[2][0], profile, db, task, assessment)
    if not result["tool_args"]:
        result["reasons"].append("没有满足目标的可用组合，请复核目录或拆小任务")
    return result


def signature(task):
    # Claiming changes the row version, but not the actual work. A new owner,
    # changed requirements or a retest on a new build calls for reevaluation.
    return {key: dict(task).get(key) for key in ("assignee", "prd_revision", "candidate", "tester")}


def record(db, actor, task, profile):
    goal(profile, catalog.ACTIVITIES)
    event(
        db,
        actor,
        "model-assess",
        task["id"],
        {"profile": profile, "version": task["version"], "stage": signature(task)},
    )


def assessment(db, task):
    record = row(
        db,
        """SELECT payload FROM events WHERE ref=? AND action='model-assess'
                       ORDER BY seq DESC LIMIT 1""",
        task["id"],
    )
    if record:
        saved = json.loads(record["payload"])
        if saved["stage"] == signature(task):
            return saved["profile"]
    return None


def plan_version(db, key):
    return row(
        db,
        """SELECT COALESCE(MAX(seq),0) FROM events WHERE action='model-sync'
                    OR (action='model-assess' AND ref=?)""",
        key,
    )[0]


def plan(db, config, data):
    result = {}
    profile = data.get("profile")
    task = None
    if "id" in data:
        task = row(db, "SELECT * FROM tasks WHERE id=?", ident(data))
        need(task, "工单不存在")
        result = {
            k: task[k] for k in ("id", "version", "assignee", "status", "iteration", "candidate")
        }
        result["prd_revision"] = dict(task).get("prd_revision")
        if "recipient" in data:
            need("profile" not in data, "发单预检请先登记正式评估")
            who = ident(data, "recipient")
            head = row(
                db,
                """SELECT id,version FROM ready WHERE assignee=?
                           ORDER BY priority,first_at,id LIMIT 1""",
                who,
            )
            need(
                head
                and head["id"] == task["id"]
                and head["version"] == data.get("version")
                and type(data["version"]) is int,
                "队首或版本变化，请重新评估",
            )
            wake = row(db, "SELECT token,sent FROM wakes WHERE member=?", who)
            need(
                wake
                and wake["sent"] is None
                and wake["token"] == data.get("token")
                and type(data["token"]) is int,
                "唤醒已变化或已发送",
            )
            result["claim"] = {
                "expected_id": task["id"],
                "expected_version": task["version"],
                "expected_plan": plan_version(db, task["id"]),
            }
        if profile is None:
            profile = assessment(db, task)
    elif "recipient" in data:
        raise ValueError("派单预检需要指定工单 id")
    if profile is None:
        need(result, "请指定工单或本次工作的 profile")
        return dict(result, tool_args={}, reasons=["该版本尚未评估，请按实际工作重评"])
    result.update(recommend(config, profile, db, task))
    if "claim" in result and profile.get("costs"):
        if result["tool_args"]:
            result["claim"]["expected_thinking"] = result["tool_args"]["thinking"]
        else:
            del result["claim"]
    return result


def run(db, action, data):
    config = policy(db)
    if action == "model-sync":
        return sync(db, config, data)
    if action == "model-assess":
        task = row(db, "SELECT * FROM tasks WHERE id=?", ident(data))
        need(task and task["status"] not in ("done", "cancelled"), "请指定未结工单")
        need(
            type(data.get("version")) is int and data["version"] == task["version"],
            "工单版本已变化",
        )
        actor = ident(data, "actor")
        role = member(db, actor)["role"]
        need(
            actor == task["assignee"]
            or role == "pm"
            or (
                role == "dev_lead"
                and task["kind"] in ("dev", "bug")
                and task["tester"] != task["assignee"]
            )
            or (role == "qa_lead" and (task["kind"] == "qa" or task["assignee"] == task["tester"])),
            "请由负责人或当前执行人重评",
        )
        need("profile" in data, "缺少 profile")
        record(db, actor, task, data["profile"])
    changed = False
    if "catalog" in data:
        models, stamp = read_models(data)
        changed = models != config["models"]
        if config["catalog_checked"]:
            config.update(models=models, catalog_checked=min(stamp, config["catalog_checked"]))
    result = status(config) if action == "model-status" else plan(db, config, data)
    if changed:
        result["catalog_changed"] = True
        if action != "model-status":
            result["tool_args"] = {}
            result.pop("claim", None)
            result["reasons"].append("目标模型目录有变，请 PM 刷新选型依据")
    return result


def waiting(db, who, session):
    if not isinstance(session, dict) or session.get("waiting") is not True:
        return False
    if not all(
        isinstance(session.get(k), str) and session[k].strip()
        for k in ("model", "thinking", "coordinator", "purpose")
    ):
        return False
    return row(
        db,
        """SELECT 1 FROM routes r JOIN members m ON m.id=r.sender
                       WHERE r.sender=? AND r.recipient=? AND r.purpose=? AND m.status='active'""",
        session["coordinator"],
        who,
        session["purpose"],
    )


def premium_session(session):
    return isinstance(session, dict) and session.get("thinking") in advanced.MODES


def switch(db, task, session):
    """At a safe boundary, defer an unsuitable premium session even without a route."""
    premium = premium_session(session)
    can_switch = waiting(db, task["assignee"], session)
    if not premium and not can_switch:
        return None
    profile = assessment(db, task)
    result = recommend(policy(db), profile, db, task) if profile else {"tool_args": {}}
    args = result["tool_args"]
    if args and all(session.get(k) == v for k, v in args.items()):
        return None
    if premium and (not args or not can_switch):
        return {
            "id": task["id"],
            "version": task["version"],
            "recipient": task["assignee"],
            "deferred": True,
            "tool_args": {},
            "reasons": [*result.get("reasons", []), "暂停沿用高档，等待复核选型与接续权限"],
        }
    if not args:
        return None
    if (
        not premium
        and result["level"] == "simple"
        and result["goal"] == "economy"
        and not profile.get("batch")
    ):
        return None
    return dict(
        result,
        id=task["id"],
        version=task["version"],
        recipient=task["assignee"],
        coordinator=session["coordinator"],
        purpose=session["purpose"],
    )
