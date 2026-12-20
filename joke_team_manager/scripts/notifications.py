"""Plan and explicitly apply local Codex completion hints. Never grant hook trust."""

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path

HOOKS = "hooks.json"
LIST = "joke_team_manager.notifications.json"
EVENT = "joke-team-manager-session-start"
MATCHER = "^(startup|resume|compact|clear)$"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
ROLES = {"pm", "product", "dev_lead", "dev", "qa_lead", "qa", "release"}
STATES = {"active", "standby", "draining", "left"}
MARKER = "<heartbeat><decision>DONT_NOTIFY</decision></heartbeat>"
HINT = (
    "仅为当前会话设置完成提醒静音。保留完整的正常答复和 PM 回执，"
    f"普通任务最终回复的末尾单独加一行 {MARKER} 。"
    "不改变审批、提问和用户指定的严格输出格式。此约定不适用于任何其他会话、分支或子 Agent。"
)
OLD_PREFIX = 'case "$(/usr/bin/plutil -extract transcript_path raw -o - - 2>/dev/null)" in '
OLD_SUFFIX = f") /usr/bin/printf '%s\\n' '{HINT}' ;; esac"


def require(valid, message):
    if not valid:
        raise ValueError(message)


def decode(text):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), "JSON contains duplicate keys")
        return data

    return json.loads(text, object_pairs_hook=unique)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def read(path):
    require(not path.is_symlink(), f"Refusing symbolic link: {path.name}")
    if not path.exists():
        return None
    require(path.is_file(), f"Not a regular file: {path.name}")
    return path.read_bytes().decode("utf-8")


def validate_list(text):
    if text is None:
        return {}
    data = decode(text)
    require(
        isinstance(data, dict)
        and data.get("version") == 1
        and isinstance(data.get("projects"), dict),
        "Unknown notification list format",
    )
    for name, entry in data["projects"].items():
        require(
            name and isinstance(entry, dict) and set(entry) == {"pm", "quiet", "roots"},
            "Invalid project notification record",
        )
        for key in ("pm", "quiet"):
            require(
                isinstance(entry[key], list)
                and all(isinstance(x, str) and re.fullmatch(UUID, x) for x in entry[key]),
                "Invalid thread identity",
            )
        require(len(entry["pm"]) == 1, "Expected one local PM")
        require(
            isinstance(entry["roots"], list)
            and all(
                isinstance(p, str) and Path(p).is_absolute() and Path(p) != Path("/")
                for p in entry["roots"]
            ),
            "Invalid project root",
        )
    return data["projects"]


def muted(projects):
    quiet, pm = set(), set()
    for entry in projects.values():
        pm.update(entry["pm"])
        quiet.update(entry["quiet"])
    return quiet - pm


def session_start(root, event):
    # Never fall back to session_id. A fork may share its parent's session_id.
    if event.get("hook_event_name") != "SessionStart" or event.get("source") not in (
        "startup",
        "resume",
        "compact",
        "clear",
    ):
        return
    path = Path(event["transcript_path"])
    if not path.is_absolute():
        return
    match = re.fullmatch(r"rollout-.+-(" + UUID + r")\.jsonl", path.name)
    if not match or event.get("thread_id", match[1]) != match[1]:
        return
    projects = validate_list(read(root / LIST))
    if match[1] not in muted(projects):
        return
    for entry in projects.values():
        if match[1] not in entry["quiet"]:
            continue
        if entry["roots"]:
            cwd = Path(event["cwd"])
            if not cwd.is_absolute() or not any(
                cwd.resolve().is_relative_to(p) for p in entry["roots"]
            ):
                continue
        print(HINT)
        return


def project_snapshot(roster, roots, projects):
    require(isinstance(roster, dict), "Expected a roster object")
    name = roster.get("project")
    require(isinstance(name, str) and name.strip() == name and name, "Missing project identifier")
    members = roster.get("members")
    require(isinstance(members, list) and members, "Expected a nonempty full roster")
    pm, quiet, known = set(), set(), set()
    for m in members:
        require(
            isinstance(m, dict)
            and m.get("id")
            and m.get("role") in ROLES
            and m.get("status") in STATES,
            "Unknown roster member, role or status",
        )
        require(m.get("host") == "local", "Only local Codex rosters are supported")
        thread = m.get("thread")
        require(
            isinstance(thread, str) and re.fullmatch(UUID, thread),
            "Expected a lowercase thread UUID",
        )
        known.add(thread)
        if m["status"] != "left":
            (pm if m["role"] == "pm" else quiet).add(thread)

    require(
        (not pm and not quiet) or len(pm) == 1, "Expected exactly one local PM for an active team"
    )
    for path in roots:
        require(
            path.is_absolute() and path.is_dir() and path.resolve() != Path("/"),
            "Use an absolute project directory, not a filesystem root",
        )
    paths = sorted({str(p.resolve()) for p in roots})
    old = projects.get(name)
    if old:
        if paths and old["roots"]:
            require(
                set(paths).intersection(old["roots"]),
                "Project root conflict. Use a unique project ID",
            )
        else:
            require(
                known.intersection(old["quiet"] + old["pm"]),
                "No shared project identity. Check the project ID",
            )
        paths = paths or old["roots"]
    if pm:
        projects[name] = {"pm": sorted(pm), "quiet": sorted(quiet - pm), "roots": paths}
    else:
        projects.pop(name, None)
    return name


def definition(root):
    cmd = shlex.join(
        [
            sys.executable,
            "-I",
            "-S",
            str(Path(__file__).resolve()),
            "--config-dir",
            str(root),
            EVENT,
        ]
    )
    return {"matcher": MATCHER, "hooks": [{"type": "command", "command": cmd, "timeout": 3}]}


def legacy_ids(group):
    # Match the complete historical rule. Never parse or execute arbitrary shell fragments.
    if (
        group.keys() != {"matcher", "hooks"}
        or group["matcher"] != MATCHER
        or len(group["hooks"]) != 1
    ):
        return None
    hook = group["hooks"][0]
    cmd = hook.get("command", "")
    if hook != {"type": "command", "timeout": 3, "command": cmd}:
        return None
    if not cmd.startswith(OLD_PREFIX) or not cmd.endswith(OLD_SUFFIX):
        return None
    patterns = cmd[len(OLD_PREFIX) : -len(OLD_SUFFIX)].split("|")
    if all(re.fullmatch(r"\*-(" + UUID + r")\.jsonl", item) for item in patterns):
        return {item[2:-6] for item in patterns}
    return None


def inspect_hooks(text, root):
    doc = decode(text) if text is not None else {}
    require(isinstance(doc, dict) and isinstance(doc.get("hooks", {}), dict), "Invalid hooks.json")
    groups = doc.setdefault("hooks", {}).setdefault("SessionStart", [])
    require(isinstance(groups, list), "Invalid SessionStart hooks")
    managed, legacy = False, None
    for index, group in enumerate(groups):
        require(
            isinstance(group, dict)
            and isinstance(group.get("hooks"), list)
            and all(isinstance(h, dict) for h in group["hooks"]),
            "Invalid hook group",
        )
        if group == definition(root):
            require(not managed, "Duplicate managed hooks")
            managed = True
        elif EVENT in str(group) or "DONT_NOTIFY" in str(group):
            ids = legacy_ids(group)
            require(ids and not legacy, "Conflicting completion hook. Review manually")
            legacy = (index, ids)
    require(not (managed and legacy), "Both legacy and managed hooks detected. Review manually")
    return doc, groups, managed, legacy


def replace(path, text):
    if text is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(text.encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def change(root, changes):
    """Refuse intervening edits, including during restore, and roll back partial writes."""
    require(changes and changes.keys() <= {LIST, HOOKS}, "Invalid backup targets")
    for key, pair in changes.items():
        require(
            isinstance(pair, list)
            and len(pair) == 2
            and all(x is None or isinstance(x, str) for x in pair),
            "Invalid backup contents",
        )
        require(read(root / key) == pair[0], f"{key} changed. Review before retrying")
    done = []
    try:
        for key, (before, after) in changes.items():
            require(read(root / key) == before, f"{key} changed. Review before retrying")
            replace(root / key, after)
            done.append(key)
    except Exception:
        for key in reversed(done):
            before, after = changes[key]
            if read(root / key) == after:
                replace(root / key, before)
        raise


def run(args, root):
    if args.action == "restore":
        backup = args.backup.absolute()
        require(
            backup.parent.resolve() == root and backup.match("jtm-*.bak.json"),
            "Select a notification backup from this configuration directory",
        )
        saved = decode(read(backup))
        require(saved["root"] == str(root), "Backup directory mismatch")
        files = saved["files"]
        require(files and files.keys() <= {LIST, HOOKS}, "Invalid backup targets")
        # A crash may leave only the first update on disk. Skip already-restored files.
        undo = {}
        for name, pair in files.items():
            require(isinstance(pair, list) and len(pair) == 2, "Invalid backup contents")
            if read(root / name) != pair[0]:
                undo[name] = [pair[1], pair[0]]
        if undo:
            change(root, undo)
        return {"restored": list(undo), "trust": "unchecked"}

    old = {key: read(root / key) for key in (LIST, HOOKS)}
    projects = validate_list(old[LIST])
    doc, groups, managed, legacy = inspect_hooks(old[HOOKS], root)
    previous = muted(projects)
    result = {
        "managed_hook": managed,
        "legacy_hook": bool(legacy),
        "trust": "unchecked",
        "projects": len(projects),
        "muted_count": len(previous),
    }
    if args.action == "status":
        return result
    require(
        managed == (old[LIST] is not None),
        "Managed hook and notification list are out of sync. Review the backup first",
    )
    raw = sys.stdin.read() if args.roster == "-" else Path(args.roster).read_text(encoding="utf-8")
    name = project_snapshot(decode(raw), args.project_root, projects)
    after = muted(projects)
    if legacy:
        index, ids = legacy
        require(
            args.migrate_legacy, "Existing legacy hook. Review and use --migrate-legacy explicitly"
        )
        require(
            ids == set(projects.get(name, {}).get("quiet", ())) and ids <= after,
            "Legacy targets must exactly match the new team's quiet threads",
        )
        groups[index] = definition(root)
    elif not managed and projects:
        groups.append(definition(root))
    new = {
        LIST: encode({"version": 1, "projects": projects}) if projects or managed else None,
        HOOKS: old[HOOKS] if managed or not projects else encode(doc),
    }
    changes = {key: [old[key], val] for key, val in new.items() if old[key] != val}
    result.update(
        project=name,
        action=args.action,
        changes=list(changes),
        add_quiet=sorted(after - previous),
        remove_quiet=sorted(previous - after),
        projects=len(projects),
        muted_count=len(after),
        review_hook=HOOKS in changes,
    )
    if args.action == "apply" and changes:
        with tempfile.NamedTemporaryFile(
            dir=root, prefix="jtm-", suffix=".bak.json", delete=False
        ) as backup:
            backup.write(encode({"root": str(root), "files": changes}).encode())
            backup.flush()
            os.fsync(backup.fileno())
        change(root, changes)
        result.update(
            backup=backup.name, managed_hook=managed or HOOKS in changes, legacy_hook=False
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, required=True)
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("status")
    sub.add_parser(EVENT)
    for action in ("plan", "apply"):
        p = sub.add_parser(action)
        p.add_argument("--roster", required=True, help="Full project roster JSON or - for stdin")
        p.add_argument("--project-root", action="append", default=[], type=Path)
        p.add_argument("--migrate-legacy", action="store_true")
    sub.add_parser("restore").add_argument("--backup", required=True, type=Path)
    args = parser.parse_args()
    if args.action == EVENT:
        try:
            session_start(args.config_dir, decode(sys.stdin.read()))
        except (ValueError, KeyError, TypeError, OSError, AttributeError, RuntimeError):
            pass  # Malformed input must not affect any chat or emit developer instructions.
        return
    try:
        require(
            args.config_dir.is_dir() and not args.config_dir.is_symlink(),
            "Use an existing, explicit configuration directory",
        )
        require(os.name == "posix", "Notification helper requires macOS or Linux")
        import fcntl

        root = args.config_dir.resolve()
        args.action = args.action or "status"
        fd = os.open(root, os.O_RDONLY)
        try:
            writing = args.action in ("apply", "restore")
            fcntl.flock(fd, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
            print(json.dumps(run(args, root), ensure_ascii=False))
        finally:
            os.close(fd)
    except (ValueError, TypeError, OSError, KeyError, AttributeError, RuntimeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
