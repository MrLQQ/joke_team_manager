"""SQLite store shared by worktrees on one machine. No network or thread calls."""

import json
import re
import sqlite3
import time
from pathlib import Path
from uuid import UUID

ROLES = {
    "pm": "PM Agent",
    "product": "产品 Agent",
    "dev_lead": "开发组长 Agent",
    "dev": "开发 Agent",
    "qa_lead": "QA 组长 Agent",
    "qa": "QA Agent",
    "release": "发布 Agent",
}
DEV = {"dev", "dev_lead"}
QA = {"qa", "qa_lead"}
READS = {
    "model-plan",
    "model-status",
    "prd",
    "status",
    "roster",
    "show",
    "wakes",
    "queue",
    "history",
    "quality",
    "members",
    "routes",
    "team",
}
SCHEMA = """
CREATE TABLE project(name TEXT PRIMARY KEY, created INTEGER NOT NULL);
CREATE TABLE members(
 id TEXT PRIMARY KEY, host TEXT NOT NULL, thread TEXT NOT NULL,
 role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
 original TEXT NOT NULL, title TEXT NOT NULL, suggested TEXT NOT NULL, managed TEXT,
 UNIQUE(host,thread)
);
CREATE UNIQUE INDEX single_lead ON members(role)
 WHERE role IN ('pm','dev_lead','qa_lead') AND status!='left';
CREATE TABLE numbers(role TEXT, member TEXT, number INTEGER,
 PRIMARY KEY(role,member), UNIQUE(role,number));
CREATE TABLE routes(sender TEXT, recipient TEXT, purpose TEXT, evidence TEXT NOT NULL,
 PRIMARY KEY(sender,recipient,purpose));
CREATE TABLE iterations(id TEXT PRIMARY KEY, goal TEXT NOT NULL, criteria TEXT NOT NULL);
CREATE TABLE tasks(
 id TEXT PRIMARY KEY, iteration TEXT NOT NULL REFERENCES iterations(id),
 kind TEXT NOT NULL, scope TEXT NOT NULL, criteria TEXT NOT NULL,
 priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 3),
 status TEXT NOT NULL, assignee TEXT NOT NULL REFERENCES members(id),
 primary_dev TEXT, backup TEXT, tester TEXT, source TEXT, target TEXT,
 fingerprint TEXT, candidate TEXT, first_at INTEGER NOT NULL, updated INTEGER NOT NULL,
 version INTEGER NOT NULL DEFAULT 1, details TEXT NOT NULL
);
CREATE UNIQUE INDEX one_runner ON tasks(assignee) WHERE status='running';
CREATE UNIQUE INDEX bug_key ON tasks(iteration,fingerprint) WHERE kind='bug';
CREATE TABLE deps(task TEXT, requires TEXT REFERENCES tasks(id), PRIMARY KEY(task,requires));
CREATE TABLE transfers(task TEXT PRIMARY KEY, from_id TEXT, to_id TEXT, field TEXT, note TEXT, version INTEGER);
CREATE TABLE wakes(member TEXT PRIMARY KEY, token INTEGER NOT NULL, sent TEXT);
CREATE TABLE events(seq INTEGER PRIMARY KEY, at INTEGER, actor TEXT, action TEXT, ref TEXT, payload TEXT);
CREATE VIEW ready AS
 SELECT t.* FROM tasks t JOIN members m ON t.assignee=m.id
 WHERE m.status='active' AND t.status IN ('queued','retest')
 AND NOT EXISTS(SELECT 1 FROM transfers h WHERE h.task=t.id)
 AND NOT EXISTS(SELECT 1 FROM deps d JOIN tasks x ON d.requires=x.id
                WHERE d.task=t.id AND x.status!='done');
PRAGMA user_version=1;
"""

# Upgrade once inside the caller's first write transaction. Never infer an
# exemption from absent records. Only already-existing iterations are legacy.
PRD_SCHEMA = """
CREATE TABLE prds(
 iteration TEXT PRIMARY KEY REFERENCES iterations(id),
 stage TEXT NOT NULL, revision TEXT, details TEXT NOT NULL
);
INSERT INTO prds SELECT id,'legacy',NULL,'{}' FROM iterations;
ALTER TABLE tasks ADD COLUMN prd_revision TEXT;
DROP VIEW ready;
CREATE VIEW ready AS
 SELECT t.* FROM tasks t JOIN members m ON t.assignee=m.id
 JOIN prds p ON p.iteration=t.iteration
 WHERE m.status='active' AND t.status IN ('queued','retest')
 AND (t.kind IN ('product','research') OR p.stage='legacy'
      OR (p.stage='ready' AND p.revision=t.prd_revision))
 AND NOT EXISTS(SELECT 1 FROM transfers h WHERE h.task=t.id)
 AND NOT EXISTS(SELECT 1 FROM deps d JOIN tasks x ON d.requires=x.id
                WHERE d.task=t.id AND x.status!='done');
PRAGMA user_version=2;
"""


def execute_schema(db, sql):
    # executescript would commit before the migration finishes.
    stmt = ""
    for line in sql.splitlines(keepends=True):
        stmt += line
        if sqlite3.complete_statement(stmt):
            db.execute(stmt)
            stmt = ""
    if stmt.strip():
        db.execute(stmt)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def field(data, key):
    s = data.get(key)
    need(isinstance(s, str) and bool(s.strip()), f"需要非空文本 {key}")
    return s.strip()


def ident(data, key="id"):
    s = field(data, key)
    need(re.fullmatch(r"[\w.-]{1,96}", s), f"{key} 只允许文字、数字、点、下划线或连字符")
    return s


def row(db, sql, *args):
    return db.execute(sql, args).fetchone()


def records(db, sql, *args):
    return [dict(x) for x in db.execute(sql, args)]


def member(db, who, roles=None, active=True):
    m = row(db, "SELECT * FROM members WHERE id=?", who)
    need(m, f"成员不存在 {who}")
    if active:
        need(m["status"] == "active", f"成员未在岗 {who}")
    if roles is not None:
        need(m["role"] in roles, f"{who} 岗位不符，应为 {sorted(roles)}")
    return m


def event(db, actor, action, ref, data):
    db.execute(
        "INSERT INTO events(at,actor,action,ref,payload) VALUES(?,?,?,?,?)",
        (time.time_ns(), actor, action, ref, json.dumps(data, ensure_ascii=False)),
    )


def project(db):
    result = row(db, "SELECT name FROM project")
    need(result, "请先初始化项目")
    return result[0]


def connect(directory, action, extra_schema):
    state = Path(directory).expanduser().resolve()
    dbfile = state / "team.sqlite3"
    need(not dbfile.is_symlink(), "拒绝跟随数据库文件软链接")
    if action == "init":
        state.mkdir(parents=True, mode=0o700, exist_ok=True)
    else:
        need(dbfile.is_file(), "项目未初始化，请核对 --state")
    mode = "ro" if action in READS else ("rwc" if action == "init" else "rw")
    db = sqlite3.connect(
        f"{dbfile.as_uri()}?mode={mode}", uri=True, timeout=8, isolation_level=None
    )
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if action == "init":
            # Initialise once, including on concurrent first access.
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                need(
                    not row(db, "SELECT 1 FROM sqlite_master LIMIT 1"),
                    "目标含有其他数据库表，请选择专用目录",
                )
                execute_schema(db, SCHEMA + "\n" + extra_schema)
        else:
            db.execute("BEGIN" if action in READS else "BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        need(version in (1, 2), "不支持的数据库版本")
        if version == 1 and action not in READS:
            execute_schema(db, PRD_SCHEMA)
        return db
    except Exception:
        db.close()
        raise


def suggested(db, who, role):
    if role not in ("dev", "qa"):
        return ROLES[role]
    db.execute(
        """INSERT OR IGNORE INTO numbers(role,member,number)
        SELECT ?,?,COALESCE(MAX(number),0)+1 FROM numbers WHERE role=?""",
        (role, who, role),
    )
    n = row(db, "SELECT number FROM numbers WHERE role=? AND member=?", role, who)[0]
    return f"{ROLES[role]} {n:02d}"


def add_member(db, data, initial=False):
    who, role = ident(data), ("pm" if initial else field(data, "role"))
    need(role in ROLES and (role != "pm" or initial), "无效岗位，更换 PM 请用 rotate")
    host = ident(data, "host") if "host" in data else "local"
    thread = str(UUID(field(data, "thread")))
    previous = row(
        db, "SELECT * FROM members WHERE id=? OR (host=? AND thread=?)", who, host, thread
    )
    if previous:
        need(
            (previous["id"], previous["host"], previous["thread"], previous["role"])
            == (who, host, thread, role),
            "成员或会话已登记，禁止覆盖",
        )
        return dict(previous)
    old_title = field(data, "title") if "title" in data else ""
    target = suggested(db, who, role)
    db.execute(
        """INSERT INTO members(id,host,thread,role,original,title,suggested)
                  VALUES(?,?,?,?,?,?,?)""",
        (who, host, thread, role, old_title, old_title, target),
    )
    return dict(member(db, who))


def set_role(db, who, role):
    need(role in ROLES, "无效岗位")
    db.execute(
        "UPDATE members SET role=?,suggested=? WHERE id=?", (role, suggested(db, who, role), who)
    )
    db.execute("DELETE FROM routes WHERE sender=? OR recipient=?", (who, who))


def ensure_clear(db, who):
    busy = row(
        db,
        """SELECT id FROM tasks WHERE status NOT IN ('done','cancelled')
        AND (assignee=? OR tester=? OR primary_dev=? OR backup=?) LIMIT 1""",
        who,
        who,
        who,
        who,
    )
    if busy:
        raise ValueError(f"先移交在途任务或主备关系 {busy[0]}")
    need(
        not row(db, "SELECT 1 FROM transfers WHERE from_id=? OR to_id=?", who, who),
        "请先处理未确认的交接",
    )


def manage(db, action, data):
    if action == "init":
        name = ident(data, "project")
        if row(db, "SELECT * FROM project"):
            need(name == project(db), "该目录属于其他项目")
            need(
                row(db, "SELECT 1 FROM members WHERE role='pm' AND status='active'"),
                "此团队已解散，请保留原记录并选择新目录",
            )
            return add_member(db, data, True)
        db.execute("INSERT INTO project VALUES(?,?)", (name, time.time_ns()))
        return add_member(db, data, True)
    actor = ident(data, "actor")
    member(db, actor, {"pm"})
    if action == "dissolve":
        need(field(data, "confirm") == project(db), "需要确认当前项目标识")
        need(
            not row(db, "SELECT 1 FROM tasks WHERE status NOT IN ('done','cancelled')"),
            "请先处理所有未结工单",
        )
        need(not row(db, "SELECT 1 FROM transfers"), "请先处理未确认的交接")
        db.execute("UPDATE members SET status='left'")
        db.execute("DELETE FROM routes")
        return {"closed": project(db), "retained": "history"}
    if action == "member":
        return add_member(db, data)
    if action in {"route", "revoke"}:
        sender, recipient, purpose = (ident(data, k) for k in ("sender", "recipient", "purpose"))
        member(db, sender)
        member(db, recipient)
        need(sender != recipient, "无需向自己发信")
        if action == "route":
            db.execute(
                "INSERT OR REPLACE INTO routes VALUES(?,?,?,?)",
                (sender, recipient, purpose, field(data, "evidence")),
            )
        else:
            db.execute(
                "DELETE FROM routes WHERE sender=? AND recipient=? AND purpose=?",
                (sender, recipient, purpose),
            )
        return {"recorded": action, "sent": False}
    who = ident(data)
    old = member(db, who, active=False)
    if action == "named":
        title = field(data, "title")
        managed = old["managed"]
        if data.get("by_skill") is True:
            need(title == old["suggested"], "请核实实际标题与建议标题")
            need(
                not old["title"] or old["title"] == managed or data.get("authorized") is True,
                "已有自定义标题，保留原名或核实单独授权",
            )
            managed = title
        elif old["title"] != title:
            managed = None
        db.execute("UPDATE members SET title=?,managed=? WHERE id=?", (title, managed, who))
    elif action == "rotate":
        need(old["status"] == "active" and who != actor, "新 PM 必须为其他在岗成员")
        former = field(data, "former_role")
        need(former in ROLES and former != "pm", "请指定原 PM 的新岗位")
        ensure_clear(db, who)
        ensure_clear(db, actor)
        db.execute("UPDATE members SET role='transition' WHERE id=?", (who,))
        set_role(db, actor, former)
        set_role(db, who, "pm")
    elif action == "role":
        role = field(data, "role")
        need(
            "pm" not in (old["role"], role) and old["status"] == "active", "请核对角色或使用 rotate"
        )
        if old["role"] != role:
            if {old["role"], role} not in (DEV, QA):
                ensure_clear(db, who)
            set_role(db, who, role)
    elif action == "member-state":
        state = field(data, "status")
        allowed = {
            "active": {"draining"},
            "draining": {"standby", "left", "active"},
            "standby": {"active", "left"},
            "left": set(),
        }
        need(old["role"] != "pm", "先安排新的 PM")
        if old["status"] != state:
            need(state in allowed[old["status"]], "应先停止派单再待命或退组")
            if state in {"standby", "left"}:
                ensure_clear(db, who)
                db.execute("DELETE FROM routes WHERE sender=? OR recipient=?", (who, who))
            db.execute("UPDATE members SET status=? WHERE id=?", (state, who))
    else:
        raise ValueError("不支持的成员操作")
    return dict(member(db, who, active=False))
