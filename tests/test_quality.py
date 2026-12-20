"""Only in-memory records, with no release or Codex side effects."""

import sqlite3
import unittest

from joke_team_manager.scripts import quality


class QualityTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(
            """
            PRAGMA foreign_keys=ON;
            CREATE TABLE members(id TEXT PRIMARY KEY,role TEXT,status TEXT);
            CREATE TABLE tasks(id TEXT PRIMARY KEY,iteration TEXT,kind TEXT,status TEXT);
            INSERT INTO members VALUES
                ('lead','dev_lead','active'), ('dev','dev','active'), ('qa','qa','active'),
                ('pm','pm','active'), ('rel','release','active');
        """
            + quality.SCHEMA
        )
        self.spec = {
            "iteration": "v1",
            "revision": "build-101",
            "location": "dist/app",
            "authors": ["dev"],
            "cases": ["preview", "limit"],
        }
        self.observation = {
            "case": "preview",
            "environment": "test",
            "steps": "load fixture",
            "expected": "20",
            "actual": "20",
            "evidence": "test-report",
            "result": "pass",
        }
        self.release = {
            "operation": "push",
            "repo": "demo",
            "target": "trial",
            "revision": "build-101",
            "observed": "build-101",
            "authorization": "explicit instruction #1",
            "result": "verified",
            "evidence": "remote receipt",
        }
        self.call("candidate", "lead", **self.spec)

    def call(self, action="quality", actor="qa", candidate="C1", **data):
        with self.db:
            return quality.run(self.db, action, dict(data, actor=actor, candidate=candidate))

    def check(self, actor="qa", **changes):
        return self.call("check", actor, **(self.observation | changes))

    def approve(self):
        self.check()
        self.check(case="limit")
        self.call("signoff")
        self.call("accept", "pm", decision="accept", evidence="review")

    def test_version_is_immutable_and_new_candidates_are_isolated_by_iteration(self):
        self.approve()
        self.call("candidate", "lead", **self.spec)
        self.assertEqual(self.call()["acceptance"]["decision"], "accept")
        with self.assertRaises(ValueError):
            self.call("candidate", "lead", **(self.spec | {"revision": "build-102"}))
        self.call("candidate", "lead", "C3", **(self.spec | {"iteration": "v2"}))
        self.assertTrue(self.call()["current"])
        self.call("candidate", "lead", "C2", **(self.spec | {"revision": "build-102"}))
        self.assertIsNone(self.call(candidate="C2")["acceptance"])
        self.assertFalse(self.call()["current"])
        with self.assertRaises(ValueError):
            self.check(case="limit", result="fail")
        with self.assertRaises(ValueError):
            self.call("release", "rel", **self.release)

    def test_bad_evidence_and_role_changes(self):
        for changes in [
            {"case": "unknown"},
            {"evidence": ""},
            {"result": "skip"},
            {"steps": None},
            {"method": "review"},
            {"method": "self_test"},
            {"method": "untested"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(**changes)
        with self.assertRaises(ValueError):
            self.check(actor="dev")
        self.db.execute("UPDATE members SET role='qa' WHERE id IN ('dev','lead')")
        for author in ["dev", "lead"]:
            with self.assertRaises(ValueError):
                self.check(actor=author)
        self.assertFalse(self.call()["checks"])

    def test_failed_required_item_overrides_missing_and_needs_new_candidate(self):
        self.assertEqual(self.call("signoff")["result"], "blocked")
        failed = self.check(actual="19", result="fail")
        self.assertEqual(self.call("signoff")["result"], "fail")
        with self.assertRaises(ValueError):
            self.check(supersedes=failed["id"])
        with self.assertRaises(ValueError):
            self.call("accept", "pm", decision="accept", evidence="review")

    def test_multiple_qa_require_a_lead_with_personal_evidence(self):
        self.db.execute("INSERT INTO members VALUES ('chief','qa_lead','active')")
        self.check()
        observed = self.check(case="limit")
        with self.assertRaises(ValueError):
            self.call("signoff")
        with self.assertRaises(ValueError):
            self.call("signoff", "chief")
        self.check(actor="chief", case="limit", supersedes=observed["id"])
        self.assertEqual(self.call("signoff", "chief")["result"], "pass")

    def test_replaced_check_invalidates_old_decisions(self):
        self.approve()
        previous = self.call()["checks"]["preview"]["id"]
        blocked = self.check(result="blocked", supersedes=previous)
        self.assertIsNone(self.call()["signoff"])
        self.assertIsNone(self.call()["acceptance"])
        with self.assertRaises(ValueError):
            self.check(supersedes=previous)
        self.check(supersedes=blocked["id"])
        with self.assertRaises(ValueError):
            self.call("accept", "pm", decision="accept", evidence="review")

    def test_unresolved_bugs_block_approval_and_release(self):
        self.db.execute("INSERT INTO tasks VALUES ('B1','v1','bug','retest')")
        self.db.execute("INSERT INTO tasks VALUES ('B2','v2','bug','running')")
        self.check()
        self.check(case="limit")
        self.assertEqual(self.call()["open_bugs"], ["B1"])
        with self.assertRaises(ValueError):
            self.call("signoff")
        self.db.execute("UPDATE tasks SET status='done' WHERE id='B1'")
        self.call("signoff")
        self.call("accept", "pm", decision="accept", evidence="review")
        self.db.execute("UPDATE tasks SET status='running' WHERE id='B1'")
        with self.assertRaises(ValueError):
            self.call("release", "rel", **self.release)

    def test_approval_evidence_and_remote_scope(self):
        with self.assertRaises(ValueError):
            self.call("release", "rel", **self.release)
        self.approve()
        for changes in (
            {"revision": "build-201"},
            {"observed": "wrong"},
            {"authorization": ""},
            {"operation": "force-push"},
            {"target": ""},
            {"result": "pending"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.call("release", "rel", **(self.release | changes))
        self.call("release", "rel", **self.release)
        with self.assertRaises(ValueError):
            self.call("release", "rel", **self.release)
        self.assertEqual(len(self.call()["releases"]), 1)
        self.call("accept", "pm", decision="reject", evidence="Regression")
        with self.assertRaises(ValueError):
            self.call("release", "rel", **(self.release | {"operation": "merge"}))

    def test_stop_without_permission_is_not_success(self):
        stopped = {
            "operation": "push",
            "repo": "demo",
            "target": "trial",
            "revision": "build-101",
            "result": "stopped",
            "evidence": "review",
        }
        with self.assertRaises(ValueError):
            self.call("release", "rel", **stopped)
        self.call("release", "rel", **stopped, reason="no permission")
        self.assertEqual(self.call()["releases"][0]["result"], "stopped")
        self.assertIsNone(self.call()["acceptance"])
