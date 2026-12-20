"""Versioned product requirements. One current snapshot, full action history in events."""

import json

from store import field, ident, member, need, row

ACTIONS = {
    "prd",
    "prd-submit",
    "prd-review",
    "prd-decide",
    "prd-final",
    "prd-confirm",
    "prd-clarify",
}
REVIEWERS = ("dev_lead", "qa_lead", "product", "pm")
CONFIRMERS = ("product", "dev_lead", "qa_lead")
DISCOVERY = {"product", "research"}


def snapshot(db, it):
    if db.execute("PRAGMA user_version").fetchone()[0] == 1:
        need(row(db, "SELECT 1 FROM iterations WHERE id=?", it), "迭代不存在")
        return {"iteration": it, "stage": "legacy", "revision": None}
    entry = row(db, "SELECT * FROM prds WHERE iteration=?", it)
    need(entry, "迭代不存在或需求状态缺失")
    return dict(
        iteration=it,
        stage=entry["stage"],
        revision=entry["revision"],
        **json.loads(entry["details"]),
    )


def baseline(db, it):
    state = snapshot(db, it)
    need(
        state["stage"] in ("ready", "legacy"),
        f"{it} 的 PRD 尚未完成产研测同版确认，当前阶段 {state['stage']}",
    )
    return state["revision"]


def seat(db, actor):
    role = member(db, actor)["role"]
    if role == "qa":
        count = row(
            db,
            """SELECT COUNT(*) FROM members WHERE role IN ('qa','qa_lead')
                        AND status IN ('active','draining')""",
        )[0]
        need(count == 1, "多人 QA 请由 QA 组长参加评审和确认")
        role = "qa_lead"
    need(role in REVIEWERS, "请由产品、PM、开发组长或 QA 负责人参与")
    return role


def separate(entries, role, who):
    need(
        all(item["actor"] != who for key, item in entries.items() if role != key),
        "不得通过换岗代替其他参与人",
    )


def validate_seats(db, entries):
    for role, entry in entries.items():
        need(seat(db, entry["actor"]) == role, f"请由在岗的 {role} 重新参与")


def guard_change(db, action, data):
    """Protect the two handoff points that cannot be restarted from a new draft."""
    who = ident(data)
    if action == "member-state" and data.get("status") != "draining":
        return
    if action == "role" and data.get("role") == member(db, who, active=False)["role"]:
        return
    for it, stage, details in db.execute(
        "SELECT iteration,stage,details FROM prds WHERE stage IN ('await_user','decided')"
    ):
        need(stage != "await_user" or action != "rotate", f"{it} 等待用户答复，记录决定后再更换 PM")
        need(json.loads(details)["author"] != who, f"{it} 等待产品完成本轮决策回写，暂不可换岗")


def new_version(state, rev):
    versions = state.setdefault("versions", [])
    need(rev not in versions, "草稿和定稿版本号在本轮不能重复使用")
    versions.append(rev)
    state["revision"] = rev


def run(db, action, d):
    it = ident(d, "iteration")
    state = snapshot(db, it)
    if action == "prd":
        return state
    who = ident(d, "actor")
    role = seat(db, who)
    revision = ident(d, "revision")
    stage = state["stage"]
    if action == "prd-submit":
        need(role == "product", "仅产品负责人提交 PRD")
        need(
            stage in ("research", "review", "rework", "confirming", "ready", "deferred", "legacy"),
            "待用户决定或待产品回写时不可覆盖评审",
        )
        if state["revision"]:
            need(field(d, "previous") == state["revision"], "修订须引用当前 PRD 的 previous")
        new_version(state, revision)
        state = {
            "iteration": it,
            "stage": "review",
            "revision": revision,
            "versions": state["versions"],
            "author": who,
            "findings": field(d, "findings"),
            "document": field(d, "document"),
            "reviews": {},
            "confirmations": {},
        }
    else:
        need(revision == state["revision"], "PRD 版本已变化，请重新阅读")
        if role == "product" and action != "prd-clarify":
            need(state["author"] == who, "请由本稿的产品负责人处理")
        elif role != "product":
            need(who != state["author"], "产品作者不能兼任本轮其他评审席位")
        if action == "prd-clarify":
            need(role == "product" and stage == "ready", "仅产品可解释已确认的需求")
            state.setdefault("clarifications", []).append(
                {
                    "actor": who,
                    "section": field(d, "section"),
                    "question": field(d, "question"),
                    "answer": field(d, "answer"),
                }
            )
        elif action == "prd-review":
            need(stage == "review", "当前不在四方评审阶段")
            reviews = state["reviews"]
            separate(reviews, role, who)
            item = {"actor": who, "feedback": field(d, "feedback")}
            if role == "pm":
                item["comparison"] = field(d, "comparison")
            if role == "product":
                need({"dev_lead", "qa_lead"} <= reviews.keys(), "产品需先收到研发与 QA 的意见")
            elif role in ("dev_lead", "qa_lead") and reviews.get(role) != item:
                # The response must address the latest engineering and testing feedback.
                reviews.pop("product", None)
            reviews[role] = item
        elif action == "prd-decide":
            need(role == "pm" and stage in ("review", "await_user"), "需要 PM 在评审后作出决策")
            reviews = state["reviews"]
            need(all(k in reviews for k in REVIEWERS), "缺少四方评审意见")
            if stage == "review":
                validate_seats(db, reviews)
            need(reviews["pm"]["actor"] == who, "请由本轮评审 PM 记录决策")
            outcome = field(d, "outcome")
            stages = {
                "approve": "decided",
                "rework": "rework",
                "defer": "deferred",
                "ask_user": "await_user",
            }
            need(outcome in stages, "决定应为 approve、rework、defer 或 ask_user")
            decision = {"actor": who, "outcome": outcome, "reason": field(d, "reason")}
            if stage == "await_user":
                need(outcome != "ask_user", "已在等待用户决定")
                decision["user_evidence"] = field(d, "user_evidence")
            state["decision"] = decision
            state["stage"] = stages[outcome]
        elif action == "prd-final":
            need(role == "product" and stage == "decided", "PM 或用户决定后，由产品回写定稿")
            new_version(state, ident(d, "final"))
            state.update(
                stage="confirming",
                draft=revision,
                document=field(d, "document"),
                changes=field(d, "changes"),
                goal=field(d, "goal"),
                criteria=field(d, "criteria"),
            )
        elif action == "prd-confirm":
            need(
                stage == "confirming" and role in CONFIRMERS,
                "本阶段由产品、开发组长、QA 负责人确认定稿",
            )
            confirmations = state["confirmations"]
            separate(confirmations, role, who)
            need(who != state["decision"]["actor"], "PM 不代替产研测确认")
            item = {"actor": who, "note": field(d, "note")}
            if d.get("agree", True) is True:
                confirmations[role] = item
                if all(k in confirmations for k in CONFIRMERS):
                    validate_seats(db, confirmations)
                    state["stage"] = "ready"
                    db.execute(
                        "UPDATE iterations SET goal=?,criteria=? WHERE id=?",
                        (state["goal"], state["criteria"], it),
                    )
            else:
                need(d["agree"] is False, "agree 必须为布尔值")
                state.update(stage="rework", objection=dict(role=role, **item))
        else:
            raise ValueError("未知 PRD 操作")

    details = {k: v for k, v in state.items() if k not in ("iteration", "stage", "revision")}
    db.execute(
        "UPDATE prds SET stage=?,revision=?,details=? WHERE iteration=?",
        (state["stage"], state["revision"], json.dumps(details, ensure_ascii=False), it),
    )
    return state
