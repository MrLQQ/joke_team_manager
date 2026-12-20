"""Local Codex team records. No implicit config, notifications or network I/O."""

import argparse
import json
import os
import sqlite3
import sys

import prd
import quality
import selection
import work
from store import (
    READS,
    ROLES,
    connect,
    event,
    ident,
    manage,
    member,
    need,
    project,
    records,
)

MANAGE = {
    "init",
    "member",
    "member-state",
    "role",
    "named",
    "rotate",
    "route",
    "revoke",
    "dissolve",
}
WORK = {
    "iteration",
    "rebind",
    "task",
    "bug",
    "pair",
    "dispatch",
    "claim",
    "checkpoint",
    "wake-sent",
    "wake-return",
    "block",
    "resume",
    "finish",
    "retest",
    "integrate",
    "cancel",
    "priority",
    "offer",
    "receive",
    "withdraw",
}
ACTIONS = sorted(MANAGE | WORK | READS | quality.ACTIONS | prd.ACTIONS | selection.ACTIONS)


def summary(db, d):
    modern = db.execute("PRAGMA user_version").fetchone()[0] == 2
    iterations = (
        "SELECT i.*,p.stage AS prd_stage,p.revision AS prd_revision "
        "FROM iterations i LEFT JOIN prds p ON i.id=p.iteration "
        "ORDER BY i.rowid DESC LIMIT 10"
        if modern
        else "SELECT *, 'legacy' AS prd_stage FROM iterations ORDER BY rowid DESC LIMIT 10"
    )
    cols = (
        "id,iteration,kind,scope,status,assignee,priority,first_at,updated,"
        "primary_dev,backup,tester,candidate,version,"
        "(SELECT role FROM members m WHERE m.id=tasks.assignee) AS role,"
        "CASE WHEN status IN ('queued','retest','triage') THEN "
        "MAX(0,CAST(strftime('%s','now') AS INTEGER) - first_at / 1000000000) END AS waiting_seconds"
    )
    if modern:
        cols += ",prd_revision"
    filters, args = [], []
    for key in ("iteration", "assignee", "status", "kind", "priority"):
        if key in d:
            filters.append(key + "=?")
            args.append(d[key])
    if "role" in d:
        need(d["role"] in ROLES, "未知岗位")
        filters.append("assignee IN (SELECT id FROM members WHERE role=?)")
        args.append(d["role"])
    sql = " FROM tasks" + (" WHERE " + " AND ".join(filters) if filters else "")
    return {
        "project": project(db),
        "counts": records(db, "SELECT status,COUNT(*) AS n" + sql + " GROUP BY status", *args),
        "tasks": records(
            db,
            "SELECT " + cols + sql + " ORDER BY " + work.ORDER + " LIMIT ? OFFSET ?",
            *args,
            d.get("limit", 25),
            d.get("offset", 0),
        ),
        "handover": records(db, "SELECT * FROM transfers ORDER BY task"),
        "iterations": records(db, iterations),
        "candidates": records(
            db, "SELECT id,iteration,created_at FROM quality_candidates ORDER BY seq DESC LIMIT 10"
        ),
        "wakes": records(db, "SELECT * FROM wakes ORDER BY token"),
    }


def read(db, action, d):
    for k in ("limit", "offset"):
        if k in d:
            need(
                type(d[k]) is int and (0 <= d[k] if k == "offset" else 1 <= d[k] <= 100),
                "limit 应为 1 至 100，offset 为非负整数",
            )
    if action == "status":
        return summary(db, d)
    if action == "wakes":
        return records(db, "SELECT * FROM wakes ORDER BY token")
    if action == "show":
        key = ident(d)
        t = work.task(db, key)
        t["details"] = json.loads(t["details"])
        t["dependencies"] = records(
            db,
            """SELECT t.id,t.status FROM tasks t
                  JOIN deps d ON d.requires=t.id WHERE d.task=?""",
            key,
        )
        t["pending_transfer"] = records(db, "SELECT * FROM transfers WHERE task=?", key)
        return t
    if action == "queue":
        who = ident(d, "actor")
        current = work.current(db, who)
        return {
            "status": member(db, who, active=False)["status"],
            "running": current["id"] if current else None,
            "ready": records(
                db,
                "SELECT id,scope,priority,status,version FROM ready WHERE assignee=? ORDER BY "
                + work.ORDER
                + " LIMIT ? OFFSET ?",
                who,
                d.get("limit", 10),
                d.get("offset", 0),
            ),
            "triage": records(
                db, "SELECT id,scope,priority FROM tasks WHERE assignee=? AND status='triage'", who
            ),
            "incoming": records(db, "SELECT * FROM transfers WHERE to_id=?", who),
        }
    if action == "routes":
        return records(db, "SELECT * FROM routes ORDER BY sender,recipient,purpose")
    if action == "history":
        clause = "WHERE ref=?" if "id" in d else ""
        args = [ident(d)] if clause else []
        entries = records(
            db,
            f"SELECT * FROM events {clause} ORDER BY seq DESC LIMIT ? OFFSET ?",
            *args,
            d.get("limit", 10),
            d.get("offset", 0),
        )
        for entry in entries:
            entry["payload"] = json.loads(entry["payload"])
        return entries
    if action == "roster":
        return {
            "project": project(db),
            "members": records(db, "SELECT id,host,thread,role,status FROM members ORDER BY id"),
        }
    members = records(db, "SELECT * FROM members ORDER BY id")
    if action == "members":
        return members
    if action == "team":
        lines = [
            f"# {project(db)} · 团队名册",
            "",
            "内部资料。实时工单和通信依据以本项目数据库及用户授权为准。",
            "",
            "| 成员 | 岗位 | 状态 | 主机 | 会话 |",
            "|---|---|---|---|---|",
        ]
        for m in members:
            lines.append(
                f"| {m['id']} | {ROLES[m['role']]} | {m['status']} | {m['host']} | {m['thread']} |"
            )
        lines.extend(
            [
                "",
                "产品负责需求口径和 PRD，PM 决定方向和投入，重大未决事项由 PM 请用户裁决。",
                "四方评审后由产品回写，产研测确认同一版 PRD 后才拆单、制定技术方案与测试计划。",
                "缺陷按修复目标迭代和工单匹配主备。发布操作逐项核对实际授权。",
            ]
        )
        return "\n".join(lines)
    raise ValueError("不支持的查询")


def execute(state, action, data):
    """Execute one command. Transaction includes the work queue and wake records."""
    need(action in ACTIONS and isinstance(data, dict), "未知操作或非 JSON 对象")
    db = connect(state, action, quality.SCHEMA)
    try:
        if action in selection.ACTIONS:
            result = selection.run(db, action, data)
        elif action in prd.ACTIONS:
            result = prd.run(db, action, data)
        elif action in quality.ACTIONS:
            if action == "candidate":
                revision = prd.baseline(db, ident(data, "iteration"))
                need(data.get("prd_revision", revision) == revision, "请核对候选对应的定稿版本")
                data = dict(data, prd_revision=revision)
            elif action != "quality":
                current = quality.run(db, "quality", data)
                need(
                    current.get("prd_revision") == prd.baseline(db, current["iteration"]),
                    "候选仍绑定旧 PRD，请重新提测",
                )
            result = quality.run(db, action, data)
            if action == "quality":
                spec = prd.snapshot(db, result["iteration"])
                result["prd_stage"] = spec["stage"]
                if (
                    spec["stage"] not in ("ready", "legacy")
                    or spec["revision"] != result["prd_revision"]
                ):
                    result["current"] = False
        elif action in READS:
            result = read(db, action, data)
        elif action in MANAGE:
            if action in ("role", "rotate", "member-state"):
                prd.guard_change(db, action, data)
            result = manage(db, action, data)
        else:
            result = work.run(db, action, data)
        if action not in READS:
            actor = data["id"] if action == "init" else ident(data, "actor")
            ref = data.get("candidate") if action in quality.ACTIONS else data.get("id")
            if action in prd.ACTIONS:
                ref = data["iteration"]
            if action in ("wake-sent", "wake-return"):
                ref = data["recipient"] if action == "wake-sent" else actor
            if action == "bug" and "duplicate_of" in result:
                ref = result["duplicate_of"]
            if action in ("claim", "checkpoint"):
                ref = result["current"]["id"] if result["current"] else result["previous"]
                if result["previous"] and (result["acquired"] or not result["current"]):
                    event(db, actor, "paused", result["previous"], data)
            if action in {"finish", "block", "retest"} and result["next"]:
                event(db, actor, "auto-claim", result["next"]["id"], {"after": ref})
            if (
                action in {"task", "bug", "dispatch", "integrate", "rebind", "resume", "receive"}
                and "profile" in data
                and "duplicate_of" not in result
            ):
                selection.record(db, actor, result, data["profile"])
            if (
                isinstance(result, dict)
                and result.get("switch")
                and action in {"finish", "block", "retest", "checkpoint"}
            ):
                event(db, actor, "model-switch", result["switch"]["id"], result["switch"])
            if action != "model-assess":
                event(db, actor, action, ref, result if action == "model-sync" else data)
            work.sync_wakes(db)
        db.commit()
        return result
    finally:
        db.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="草台班子管理 · Codex 本地工单工具")
    parser.add_argument("--state", required=True, help="项目私有状态目录，所有工作树须使用同一位置")
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("data", nargs="?", default="{}", help="JSON 对象，- 从标准输入读取")
    args = parser.parse_args()
    try:
        data = json.loads(sys.stdin.read() if args.data == "-" else args.data)
        result = execute(args.state, args.action, data)
        print(result if args.action == "team" else json.dumps(result, ensure_ascii=False))
    except (ValueError, TypeError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
