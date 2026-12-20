"""Use a synthetic config directory and synthetic rollout names exclusively."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import UUID

SCRIPT = Path(__file__).resolve().parents[1] / "joke_team_manager/scripts/notifications.py"
PM, DEV, QA, RELEASE, OTHER = [str(UUID(int=i)) for i in range(1, 6)]


def member(thread, role, status="active"):
    return {"id": role, "host": "local", "thread": thread, "role": role, "status": status}


@unittest.skipUnless(os.name == "posix", "Codex notification helper supports local POSIX hosts")
class NotificationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="测试 组 ' ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.hooks = self.root / "hooks.json"
        self.rules = self.root / "joke_team_manager.notifications.json"
        self.roster = {
            "project": "demo",
            "members": [
                member(PM, "pm"),
                member(DEV, "dev"),
                member(QA, "qa", "standby"),
                member(RELEASE, "release", "draining"),
                member(OTHER, "product", "left"),
            ],
        }
        self.env = dict(os.environ, HOME=str(self.root), CODEX_HOME=str(self.root))

    def call(self, *args, success=True):
        cmd = [sys.executable, "-IBS", str(SCRIPT), "--config-dir", str(self.root), *args]
        if args and args[0] in ("plan", "apply"):
            cmd.extend(["--roster", "-"])
        p = subprocess.run(
            cmd,
            text=True,
            check=False,
            capture_output=True,
            env=self.env,
            cwd=self.root,
            input=json.dumps(self.roster),
        )
        self.assertEqual(p.returncode, 0 if success else 1, p.stderr)
        return json.loads(p.stdout if success else p.stderr)

    def hint(self, thread, **kwargs):
        event = {
            "hook_event_name": "SessionStart",
            "source": "resume",
            "transcript_path": str(self.root / f"rollout-2026-01-01T00-00-00-{thread}.jsonl"),
            "cwd": str(self.root),
            "session_id": DEV,
        }
        event.update(kwargs)
        group = json.loads(self.hooks.read_text())["hooks"]["SessionStart"][-1]
        cmd = shlex.split(group["hooks"][0]["command"])
        self.assertIn(str(SCRIPT), cmd)
        p = subprocess.run(
            cmd,
            input=json.dumps(event),
            text=True,
            env=self.env,
            cwd=self.root,
            capture_output=True,
            check=True,
        )
        self.assertEqual(p.stderr, "")
        return p.stdout.strip()

    def test_preview_and_install_are_separate_then_undo(self):
        self.assertFalse(self.call()["managed_hook"])
        self.assertTrue(self.call("plan")["review_hook"])
        self.assertEqual(list(self.root.iterdir()), [])
        result = self.call("apply")
        self.assertEqual(result["muted_count"], 3)
        self.assertEqual(self.call("status")["trust"], "unchecked")
        self.assertNotIn("draining", self.rules.read_text())
        self.assertNotIn("release", self.rules.read_text())
        self.assertNotIn(OTHER, self.rules.read_text())
        for path in (self.hooks, self.rules, Path(result["backup"])):
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        before = self.hooks.stat()
        self.assertEqual(self.call("apply")["changes"], [])
        self.assertEqual(self.hooks.stat().st_ino, before.st_ino)
        self.call("restore", "--backup", result["backup"])
        self.assertFalse(self.hooks.exists())
        self.assertFalse(self.rules.exists())

    def test_full_team_export_and_file_input(self):
        state = str(self.root / "private")
        team = [sys.executable, "-BES", str(SCRIPT.with_name("team.py")), "--state", state]
        for action, data in (
            ("init", {"project": "demo", "id": "pm", "thread": PM}),
            ("member", {"actor": "pm", "role": "dev", "id": "dev", "thread": DEV}),
        ):
            subprocess.run(
                team + [action, json.dumps(data)],
                check=True,
                env=self.env,
                cwd=self.root,
                capture_output=True,
            )
        roster = self.root / "members.json"
        roster.write_bytes(subprocess.check_output(team + ["roster"], cwd=self.root, env=self.env))
        p = subprocess.run(
            [
                sys.executable,
                "-IBS",
                str(SCRIPT),
                "--config-dir",
                str(self.root),
                "plan",
                "--roster",
                str(roster),
            ],
            env=self.env,
            cwd=self.root,
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(json.loads(p.stdout)["add_quiet"], [DEV])
        self.assertFalse(self.hooks.exists())

    def test_only_exact_matches_and_known_sources(self):
        self.call("apply")
        for target in (DEV, QA, RELEASE):
            self.assertIn("DONT_NOTIFY", self.hint(target))
        for other in (PM, OTHER, str(UUID(int=42))):
            self.assertFalse(self.hint(other))
        for fields in (
            {"source": "fork"},
            {"source": "unknown"},
            {"thread_id": OTHER},
            {"transcript_path": None},
            {"hook_event_name": "Stop"},
            {"transcript_path": f"/test/copy-{DEV}.jsonl"},
        ):
            self.assertFalse(self.hint(DEV, **fields))
        self.rules.write_text("{not-json")
        self.assertFalse(self.hint(DEV))
        self.call("apply", success=False)
        self.assertEqual(self.rules.read_text(), "{not-json")

    def test_new_pm_and_old_member_removal_touch_only_data(self):
        self.call("apply")
        original = self.hooks.stat().st_ino
        self.roster["members"] = [member(PM, "dev"), member(DEV, "pm"), member(QA, "qa", "left")]
        changed = self.call("apply")
        self.assertEqual(changed["changes"], [self.rules.name])
        self.assertFalse(changed["review_hook"])
        self.assertEqual(self.hooks.stat().st_ino, original)
        self.assertTrue(self.hint(PM))
        self.assertFalse(self.hint(DEV))
        self.assertFalse(self.hint(QA))
        self.call("restore", "--backup", changed["backup"])
        self.assertTrue(self.hint(DEV))

    def test_interrupted_install_has_a_safe_recovery_path(self):
        result = self.call("apply")
        self.hooks.unlink()
        self.call("apply", success=False)
        self.assertFalse(self.hooks.exists())
        self.assertEqual(
            self.call("restore", "--backup", result["backup"])["restored"], [self.rules.name]
        )
        self.assertEqual(self.call("restore", "--backup", result["backup"])["restored"], [])
        self.assertFalse(self.rules.exists())
        for m in self.roster["members"]:
            m["status"] = "left"
        self.assertEqual(self.call("apply")["changes"], [])
        self.assertFalse(self.rules.exists())

    def test_pm_precedence_and_project_boundaries(self):
        self.call("apply", "--project-root", str(self.root))
        self.assertTrue(self.hint(DEV))
        self.assertFalse(self.hint(DEV, cwd=str(self.root.parent)))
        self.call("apply", "--project-root", str(self.root.parent), success=False)
        self.roster = {"project": "another", "members": [member(DEV, "pm"), member(PM, "qa")]}
        self.assertEqual(self.call("apply")["projects"], 2)
        self.assertFalse(self.hint(PM))
        self.assertFalse(self.hint(DEV))
        self.assertTrue(self.hint(QA))
        for m in self.roster["members"]:
            m["status"] = "left"
        self.assertEqual(self.call("apply")["projects"], 1)
        self.assertTrue(self.hint(DEV))

    def test_other_configuration_and_intervening_edits_are_preserved(self):
        extra = {
            "hooks": {
                "Stop": [],
                "SessionStart": [{"hooks": [{"type": "command", "command": "echo keep"}]}],
            }
        }
        raw = json.dumps(extra) + "\r\n"
        self.hooks.write_bytes(raw.encode())
        config = self.root / "config.toml"
        config.write_text('notify = ["original"]')
        result = self.call("apply")
        latest = json.loads(self.hooks.read_text())
        latest["hooks"]["SessionStart"].pop()
        self.assertEqual(latest, extra)
        self.call("restore", "--backup", result["backup"])
        self.assertEqual(self.hooks.read_bytes(), raw.encode())
        result = self.call("apply")
        self.hooks.write_text('{"new_user_change": true}')
        self.call("restore", "--backup", result["backup"], success=False)
        self.assertTrue(json.loads(self.hooks.read_text())["new_user_change"])
        self.assertTrue(self.rules.exists())
        self.assertEqual(config.read_text(), 'notify = ["original"]')

    def test_reject_bad_roster_unknown_rule_or_symlink(self):
        for wrong in (
            member(DEV, "owner"),
            member(DEV, "dev", "unknown"),
            member("invalid", "dev"),
            dict(member(DEV, "dev"), host="remote"),
        ):
            self.roster["members"][1] = wrong
            self.call("apply", success=False)
        self.assertFalse(self.hooks.exists())
        self.roster["members"][1] = member(DEV, "dev")
        self.hooks.write_text('{"hooks":{},"hooks":{}}')
        self.call("apply", success=False)
        self.hooks.unlink()
        self.hooks.symlink_to(self.root / "not-the-hook")
        self.call("apply", success=False)
        self.assertFalse(self.rules.exists())

    def test_only_explicit_exact_legacy_migration(self):
        first = self.call("apply")
        hint = self.hint(DEV)
        group = json.loads(self.hooks.read_text())["hooks"]["SessionStart"][0]
        self.call("restore", "--backup", first["backup"])
        targets = "|".join(f"*-{i}.jsonl" for i in (DEV, QA, RELEASE))
        command = (
            'case "$(/usr/bin/plutil -extract transcript_path raw -o - - 2>/dev/null)" in '
            f"{targets}) /usr/bin/printf '%s\\n' '{hint}' ;; esac"
        )
        group["hooks"][0]["command"] = command
        old = json.dumps({"hooks": {"SessionStart": [group]}})
        self.hooks.write_text(old)
        self.call("apply", success=False)
        self.roster["members"][1]["status"] = "left"
        self.call("apply", "--migrate-legacy", success=False)
        self.roster["members"][1]["status"] = "active"
        self.hooks.write_text(old.replace("/usr/bin/plutil", "/different/program"))
        self.call("apply", "--migrate-legacy", success=False)
        self.hooks.write_text(old)
        result = self.call("apply", "--migrate-legacy")
        self.assertTrue(result["review_hook"])
        self.assertTrue(self.hint(QA))
        self.call("restore", "--backup", result["backup"])
        self.assertEqual(self.hooks.read_text(), old)


if __name__ == "__main__":
    unittest.main()
