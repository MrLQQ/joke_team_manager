"""Only in-memory records, with no release or Codex side effects."""

import json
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
                ('pm','pm','active'), ('product','product','active'), ('rel','release','active');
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

    def prd_candidate(self):
        self.call("candidate", "lead", "C2", **(self.spec | {"prd_revision": "PRD-1"}))
        self.check(candidate="C2")
        self.check(candidate="C2", case="limit")

    def product_check(self, actor="product", **changes):
        data = {"prd_revision": "PRD-1", "decision": "accept", "evidence": "PRD-1 / preview"}
        return self.call("product-check", actor, "C2", **(data | changes))

    def test_prd_candidate_separates_quality_product_and_pm(self):
        self.prd_candidate()
        approval = {"decision": "accept", "evidence": "review"}
        with self.assertRaises(ValueError):
            self.product_check()
        self.call("signoff", candidate="C2")
        with self.assertRaises(ValueError):
            self.call("accept", "pm", "C2", **approval)
        self.call("accept", "pm", "C2", decision="reject", evidence="waiting for product")
        for changes in (
            {"actor": "pm"},
            {"prd_revision": "PRD-2"},
            {"evidence": ""},
            {"decision": "pass"},
            {"prd_revision": None},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.product_check(**changes)
        self.product_check(decision="reject")
        with self.assertRaises(ValueError):
            self.call("accept", "pm", "C2", **approval)
        self.product_check()
        self.call("accept", "pm", "C2", **approval)
        state = self.call(candidate="C2")
        self.assertEqual(state["prd_revision"], "PRD-1")
        self.assertEqual(state["product_check"]["actor"], "product")
        self.assertEqual(state["acceptance"]["actor"], "pm")
        self.call("release", "rel", "C2", **self.release)

    def test_prd_evidence_changes_invalidate_prior_decisions(self):
        self.prd_candidate()
        self.call("signoff", candidate="C2")
        self.product_check()
        self.call("accept", "pm", "C2", decision="accept", evidence="ok")
        self.product_check(decision="reject", evidence="scope mismatch")
        self.assertIsNone(self.call(candidate="C2")["acceptance"])
        with self.assertRaises(ValueError):
            self.call("release", "rel", "C2", **self.release)
        self.product_check()
        self.call("accept", "pm", "C2", decision="accept", evidence="ok")
        self.call("signoff", candidate="C2")
        self.assertIsNone(self.call(candidate="C2")["product_check"])
        self.product_check()
        self.call("accept", "pm", "C2", decision="accept", evidence="ok")
        previous = self.call(candidate="C2")["checks"]["preview"]["id"]
        self.check(candidate="C2", supersedes=previous)
        state = self.call(candidate="C2")
        self.assertIsNone(state["signoff"])
        self.assertIsNone(state["product_check"])
        self.assertIsNone(state["acceptance"])

    def test_prd_rejects_role_and_status_changes(self):
        self.prd_candidate()
        self.call("signoff", candidate="C2")
        self.db.execute("UPDATE members SET role='product' WHERE id IN ('lead','dev','qa')")
        self.db.execute("UPDATE members SET status='draining' WHERE id='product'")
        self.db.commit()
        for actor in ("lead", "dev", "qa", "product"):
            with self.subTest(actor=actor), self.assertRaises(ValueError):
                self.product_check(actor)
        self.db.execute("UPDATE members SET status='active' WHERE id='product'")
        self.product_check()
        self.db.execute("UPDATE members SET role='pm' WHERE id='product'")
        with self.assertRaises(ValueError):
            self.call("accept", "product", "C2", decision="accept", evidence="review")

    def test_legacy_records_without_prd_remain_compatible(self):
        self.call("candidate", "lead", **self.spec)
        legacy = dict(self.spec, actor="lead")
        self.db.execute(
            "UPDATE quality_candidates SET details=? WHERE id='C1'", (json.dumps(legacy),)
        )
        self.call("candidate", "lead", **(self.spec | {"prd_revision": None}))
        self.approve()
        state = self.call()
        self.assertIsNone(state["prd_revision"])
        self.assertIsNone(state["product_check"])
        self.assertEqual(state["acceptance"]["decision"], "accept")
        with self.assertRaises(ValueError):
            self.call("candidate", "lead", **(self.spec | {"prd_revision": "PRD-1"}))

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
