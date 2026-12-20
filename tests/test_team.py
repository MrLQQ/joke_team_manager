"""Synthetic identities and state only. No Codex or external access."""

import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from prd_fixtures import align

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "joke_team_manager" / "scripts"))
from team import execute  # noqa: E402


class LocalTeam(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.state = self.root / "team"
        self.do("init", project="sample", id="pm", thread=str(UUID(int=1)))
        for i, (person, role) in enumerate(
            [("lead", "dev_lead"), ("a", "dev"), ("b", "dev"), ("qa", "qa"), ("rel", "release")],
            start=2,
        ):
            self.do("member", "pm", id=person, role=role, thread=str(UUID(int=i)))
        self.do("iteration", "pm", id="v1", goal="CSV", criteria="20 lines")
        self.do("member", "pm", id="product", role="product", thread=str(UUID(int=8)))
        align(self.do)

    def do(self, action, actor=None, **args):
        if actor:
            args["actor"] = actor
        return execute(self.state, action, args)

    def dev(self, key="D", owner="a", p=2, **args):
        return self.do(
            "task",
            "lead",
            id=key,
            iteration="v1",
            kind="dev",
            scope="read",
            assignee=owner,
            criteria="20 lines",
            priority=p,
            **args,
        )

    def bug(self, key="F", target=None, iteration="v1", fingerprint="preview"):
        return self.do(
            "bug",
            "qa",
            id=key,
            iteration=iteration,
            scope="preview",
            priority=1,
            target=target,
            criteria="20",
            observed="19",
            steps="open",
            severity="major",
            fingerprint=fingerprint,
            found_in="C1",
            evidence="report",
        )

    def candidate(self, candidate, rev):
        return self.do(
            "candidate",
            "lead",
            iteration="v1",
            candidate=candidate,
            revision=rev,
            location="test",
            authors=["b"],
            cases=["preview"],
        )

    def test_project_and_thread_identity(self):
        self.do("init", project="sample", id="pm", thread=str(UUID(int=1)))
        self.assertEqual(len(self.do("roster")["members"]), 7)
        with self.assertRaises(ValueError):
            self.do("init", project="other", id="pm", thread=str(UUID(int=1)))
        with self.assertRaises(ValueError):
            self.do("member", "pm", id="clash", role="qa", thread=str(UUID(int=6)))
        self.assertIn("团队名册", self.do("team"))

    def test_no_writes_on_read_or_error(self):
        missing = self.root / "uninitialised"
        with self.assertRaises(ValueError):
            execute(missing, "status", {})
        self.assertFalse(missing.exists())
        db = self.state / "team.sqlite3"
        before = db.read_bytes()
        for a in ("members", "status", "wakes", "roster", "team", "routes", "history"):
            self.do(a)
        with self.assertRaises(ValueError):
            self.dev(depends=["missing"])
        self.assertEqual(before, db.read_bytes())

    def test_dissolve_rejects_outstanding_work(self):
        self.dev()
        with self.assertRaises(ValueError):
            self.do("dissolve", "pm", confirm="sample")
        self.do("cancel", "pm", id="D", note="end trial")
        with self.assertRaises(ValueError):
            self.do("dissolve", "pm", confirm="other")
        self.do("dissolve", "pm", confirm="sample")
        self.assertTrue(all(m["status"] == "left" for m in self.do("roster")["members"]))
        self.assertEqual(self.do("show", id="D")["status"], "cancelled")

    def test_stable_titles_manual_name_and_pm(self):
        titles = [m["suggested"] for m in self.do("members") if m["role"] == "dev"]
        self.assertEqual(titles, ["开发 Agent 01", "开发 Agent 02"])
        self.do("named", "pm", id="a", title="我的会话")
        with self.assertRaises(ValueError):
            self.do("named", "pm", id="a", title=titles[0], by_skill=True)
        self.do("role", "pm", id="qa", role="qa_lead")
        self.assertEqual(self.do("role", "pm", id="qa", role="qa")["suggested"], "QA Agent 01")
        self.do("rotate", "pm", id="rel", former_role="release")
        self.assertEqual([x["id"] for x in self.do("members") if x["role"] == "pm"], ["rel"])
        with self.assertRaises(ValueError):
            self.do("role", "pm", id="a", role="product")

    def test_priority_dependencies_and_checkpoint(self):
        self.dev("first")
        self.dev("second")
        self.do("claim", "a")
        self.dev("urgent", p=0)
        self.dev("later", p=0, depends=["second"])
        self.assertEqual(self.do("checkpoint", "a", note="saved")["current"]["id"], "urgent")
        for key, expected in [("urgent", "first"), ("first", "second"), ("second", "later")]:
            self.assertEqual(
                self.do("finish", "a", id=key, evidence="report")["next"]["id"], expected
            )
        self.assertIsNone(self.do("block", "a", id="later", note="pending")["next"])
        self.do("resume", "a", id="later", note="ready")
        self.assertEqual(self.do("wakes")[0]["member"], "a")

    def test_one_wake_one_claim_and_duplicate_rollback(self):
        self.dev("1")
        self.dev("2")
        (wake,) = self.do("wakes")
        payload = {
            "recipient": "a",
            "token": wake["token"],
            "receipt": "simulated",
            "purpose": "schedule",
        }
        with self.assertRaises(ValueError):
            self.do("wake-sent", "pm", **payload)
        self.do("route", "pm", sender="pm", recipient="a", purpose="schedule", evidence="sample")
        self.do("wake-sent", "pm", **payload)
        with self.assertRaises(ValueError):
            self.do("wake-sent", "pm", **payload)
        with ThreadPoolExecutor(max_workers=5) as pool:
            claims = list(pool.map(lambda _: self.do("claim", "a")["current"]["id"], range(5)))
        self.assertEqual(set(claims), {"1"})
        self.assertFalse(self.do("wakes"))
        self.assertEqual(self.do("queue", "a")["ready"][0]["id"], "2")
        with self.assertRaises(sqlite3.IntegrityError):
            self.dev("2")

    def test_idle_race_has_owner_or_wake(self):
        self.dev("D")
        self.do("claim", "a")
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(self.do, "finish", "a", id="D", evidence="ok"),
                pool.submit(self.dev, "D2"),
            ]
            for f in futures:
                f.result()
        active = self.do("queue", "a")["running"] == "D2"
        self.assertNotEqual(active, bool(self.do("wakes")))

    def test_primary_backup_and_triage(self):
        self.dev(backup="b")
        self.assertEqual(self.bug(target="D")["assignee"], "a")
        self.assertEqual(self.bug("dup", target="D")["duplicate_of"], "F")
        self.dev("a-urgent", "a", 0)
        self.assertEqual(self.bug("F2", "D", fingerprint="second")["assignee"], "b")
        self.dev("b-urgent", "b", 0)
        self.assertEqual(self.bug("F3", "D", fingerprint="third")["status"], "triage")
        self.assertEqual(
            self.do("dispatch", "lead", id="F3", assignee="lead", note="cover")["assignee"], "lead"
        )
        self.assertEqual(self.bug("F4", fingerprint="other")["assignee"], "lead")
        with self.assertRaises(ValueError):
            self.do("dispatch", "qa", id="F4", assignee="a", note="cover")

    def test_past_iteration_or_role_cannot_claim(self):
        self.dev(backup="b")
        self.do("claim", "a")
        self.do("finish", "a", id="D", evidence="ok")
        self.do("iteration", "pm", id="v2", goal="new", criteria="preview")
        align(self.do, "v2")
        with self.assertRaises(ValueError):
            self.bug(target="D", iteration="v2")
        self.do("role", "pm", id="a", role="qa")
        self.assertEqual(self.bug(target="D")["assignee"], "b")

    def test_transfer_and_drain(self):
        self.dev(backup="b")
        self.do("claim", "a")
        self.do("member-state", "pm", id="a", status="draining")
        with self.assertRaises(ValueError):
            self.do("member-state", "pm", id="a", status="standby")
        self.do("offer", "a", id="D", to="b", note="safe checkpoint")
        with self.assertRaises(ValueError):
            self.do("receive", "lead", id="D")
        self.do("receive", "b", id="D")
        self.do("pair", "lead", id="D", primary="b")
        self.do("member-state", "pm", id="a", status="standby")
        self.assertEqual(self.do("claim", "b")["current"]["id"], "D")
        self.do("member-state", "pm", id="a", status="active")

    def test_retest_superseded_candidate_and_closure(self):
        self.candidate("C1", "r1")
        self.bug()
        self.do("dispatch", "lead", id="F", assignee="b", note="triage")
        self.do("claim", "b")
        self.do("finish", "b", id="F", evidence="fixed")
        self.candidate("fake", "r1")
        with self.assertRaises(ValueError):
            self.do("integrate", "lead", id="F", candidate="fake")
        self.candidate("C2", "r2")
        self.do("integrate", "lead", id="F", candidate="C2")
        self.do("claim", "qa")
        self.candidate("C3", "r3")
        with self.assertRaises(ValueError):
            self.do("retest", "qa", id="F", candidate="C2", result="pass", evidence="stale")
        self.do("block", "qa", id="F", note="new build")
        self.do("integrate", "lead", id="F", candidate="C3")
        self.do("claim", "qa")
        self.do("retest", "qa", id="F", candidate="C3", result="fail", evidence="report")
        self.assertEqual(self.do("show", id="F")["status"], "triage")
        self.do("dispatch", "lead", id="F", assignee="b", note="retry")
        self.do("claim", "b")
        self.do("finish", "b", id="F", evidence="fix2")
        self.candidate("C4", "r4")
        self.do("integrate", "lead", id="F", candidate="C4")
        self.do("claim", "qa")
        self.do("retest", "qa", id="F", candidate="C4", result="pass", evidence="verified")
        self.assertEqual(self.do("show", id="F")["status"], "done")
        with self.assertRaises(ValueError):
            self.bug("recurrence")

    def test_revision_change_during_retest_requires_fresh_build(self):
        self.dev()
        self.do("claim", "a")
        self.do("finish", "a", id="D", evidence="first version")
        self.candidate("C1", "build-1")
        self.bug(target="D")
        self.do("claim", "a")
        self.do("finish", "a", id="F", evidence="fix")
        self.candidate("C2", "build-2")
        self.do("integrate", "lead", id="F", candidate="C2")
        align(self.do, draft="D2", final="R2", previous="R1")
        with self.assertRaisesRegex(ValueError, "旧版开发单"):
            self.bug("F2", target="D", fingerprint="different")
        with self.assertRaisesRegex(ValueError, "旧版缺陷"):
            self.bug("duplicate", target="D")
        self.do("rebind", "lead", id="F", prd_revision="R2", criteria="read 20", note="reviewed")
        with self.assertRaisesRegex(ValueError, "先集成"):
            self.do("resume", "qa", id="F", note="C2 is stale")
        with self.assertRaisesRegex(ValueError, "当前 PRD"):
            self.do("integrate", "lead", id="F", candidate="C2")
        self.candidate("C3", "build-3")
        self.do("integrate", "lead", id="F", candidate="C3")
        self.assertEqual(self.do("claim", "qa")["current"]["candidate"], "C3")

    def test_qa_cannot_leave_before_retest_owner_changes(self):
        self.dev()
        self.bug(target="D")
        self.do("role", "pm", id="qa", role="qa_lead")
        self.do("member", "pm", id="qa2", thread=str(UUID(int=7)), role="qa")
        self.do("member-state", "pm", id="qa", status="draining")
        with self.assertRaises(ValueError):
            self.do("member-state", "pm", id="qa", status="left")
        self.do("offer", "qa", id="F", field="tester", to="qa2", note="retest required")
        self.do("receive", "qa2", id="F")
        self.do("member-state", "pm", id="qa", status="left")
        self.assertEqual(self.do("show", id="F")["tester"], "qa2")
        self.assertEqual(self.do("show", id="F")["assignee"], "a")


if __name__ == "__main__":
    unittest.main()
