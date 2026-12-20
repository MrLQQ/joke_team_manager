"""Premium effort is an assessed, recoverable task choice, never a team default."""

import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch
from uuid import UUID

import test_selection
from advanced_demo import cost

BASE = cost(20, 20, 35, 15, 10, 0)
DEEP = cost(40, 3, 5, 12, 5, 5)
PARALLEL = cost(30, 5, 10, 15, 15, 5)
MAX = {
    "activity": "research",
    "level": "critical",
    "max_reason": "decision",
    "costs": {"base": BASE, "max": DEEP},
}
PARTS = [{"mode": "read", "scope": "audit inputs"}, {"mode": "read", "scope": "audit outputs"}]
SPLIT = {
    "depth": 0,
    "independent": True,
    "conflict_free": True,
    "team_review": "No other formal owner",
    "benefit": "Independent verification",
    "parts": PARTS,
}
ULTRA = {
    "activity": "research",
    "level": "complex",
    "parallel": SPLIT,
    "costs": {"base": BASE, "ultra": PARALLEL},
}


class AdvancedTest(unittest.TestCase):
    def setUp(self):
        self.case = test_selection.SelectionTest()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.do = self.case.do
        self.picker = json.loads(self.case.catalog.read_text())
        self.set_modes("max", "ultra")

    def set_modes(self, *efforts):
        data = json.loads(json.dumps(self.picker))
        for item in data["data"]:
            if item["model"] == "gpt-6.3-astra":
                item["supportedReasoningEfforts"].extend({"reasoningEffort": k} for k in efforts)
        self.case.catalog.write_text(json.dumps(data))
        self.case.sync()

    def task(self, key="P", profile=ULTRA, scope="Research", **extra):
        return self.do(
            "task",
            "pm",
            kind="product",
            assignee="product",
            iteration="v1",
            id=key,
            scope=scope,
            criteria="verify",
            profile=profile,
            **extra,
        )

    def effort(self, profile=None, **data):
        if profile is not None:
            data["profile"] = profile
        return self.do("model-plan", **data)["tool_args"].get("thinking")

    def test_max_is_based_on_completion_not_the_first_attempt(self):
        plan = self.case.plan(MAX)
        self.assertEqual(plan["tool_args"], {"model": "gpt-6.3-astra", "thinking": "max"})
        self.assertEqual(plan["estimated_costs"], {"base": 100, "max": 70})
        for extra in [0, 1]:
            cheaper_attempt = cost(10, 0, 0, 50, 20, 20 + extra)
            self.assertEqual(
                self.effort(MAX | {"costs": {"base": BASE, "max": cheaper_attempt}}), "xhigh"
            )
        for reason in ("decision", "hard", "irreversible", "constraints"):
            self.assertEqual(self.effort(MAX | {"max_reason": reason}), "max")
        self.assertEqual(self.effort(MAX | {"level": "simple"}), "medium")
        self.assertEqual(self.effort(MAX | {"costs": {}}), "xhigh")

    def test_only_distinct_xhigh_attempts_count(self):
        candidate = {k: v for k, v in MAX.items() if k != "max_reason"}
        for extra in ({"failures": 3}, {"conflict": True}, {"xhigh_failures": ["r1", " R1 "]}):
            self.assertEqual(self.effort(candidate | extra), "xhigh")
        self.assertEqual(self.effort(candidate | {"xhigh_failures": ["r1", "r2"]}), "max")

    def test_missing_support_expired_catalog_and_future_guide_do_not_force_upgrades(self):
        self.task()
        self.set_modes("max")
        self.assertEqual(self.effort(id="P"), "high")
        self.set_modes("ultra")
        self.assertEqual(self.effort(MAX), "xhigh")
        self.assertEqual(self.effort(id="P"), "ultra")
        with patch("selection.today", return_value=date.today() + timedelta(days=8)):
            self.assertIsNone(self.effort(id="P"))
            self.assertIsNone(self.effort(MAX))
        original = self.case.guide.read_text()
        for premium in ("Max", "Ultra"):
            self.case.guide.write_text(original.replace("Extra high", premium))
            self.set_modes("max", "ultra")
            self.assertIsNone(self.effort({"activity": "research", "level": "critical"}))

    def test_invalid_cost_does_not_create_a_task(self):
        for item in (
            {},
            DEEP | {"retries": -1},
            DEEP | {"rework": True},
            DEEP | {"coordination": 3.5},
        ):
            with self.assertRaises(ValueError):
                self.task(profile=MAX | {"costs": {"base": BASE, "max": item}})
        self.assertEqual(self.do("queue", "product")["ready"], [])

    def test_choose_best_eligible_option_and_prefer_solo_on_ties(self):
        self.task()
        for option, want in [(DEEP, "max"), (PARALLEL, "max"), (BASE, "ultra")]:
            profile = ULTRA | {"max_reason": "hard", "costs": ULTRA["costs"] | {"max": option}}
            self.assertEqual(self.effort(profile, id="P"), want)
        self.assertEqual(
            self.effort(ULTRA | {"costs": {"base": BASE, "ultra": BASE}}, id="P"), "high"
        )

    def test_parallel_requires_parent_and_concrete_independent_work(self):
        self.assertEqual(self.effort(ULTRA), "high")
        self.task()
        self.assertEqual(self.effort(id="P"), "ultra")
        for invalid in [
            {"depth": 1},
            {"depth": False},
            {"independent": False},
            {"conflict_free": False},
            {"parts": PARTS[:1]},
            {"parts": [PARTS[0], {"scope": "AUDIT  inputs", "mode": "test"}]},
            {"benefit": ""},
            {"team_review": ""},
            {"parts": [p | {"resource": "exclusive simulator"} for p in PARTS]},
        ]:
            self.assertEqual(self.effort(ULTRA | {"parallel": SPLIT | invalid}, id="P"), "high")

    def test_parallel_writes_require_disjoint_boundaries(self):
        self.task()

        def preview(left, right):
            parts = [
                PARTS[0] | {"mode": "write", "paths": left},
                PARTS[1] | {"mode": "write", "paths": right},
            ]
            return self.effort(ULTRA | {"parallel": SPLIT | {"parts": parts}}, id="P")

        for bad in ["../outside", "/root", "*", "src/../code", "C:/outside", "~/outside"]:
            with self.assertRaises(ValueError):
                preview([bad], ["other"])
        self.assertEqual(preview([], ["other"]), "high")
        self.assertEqual(preview(["src"], ["SRC/inner/file.py"]), "high")
        self.assertEqual(preview(["src"], ["src2"]), "ultra")
        self.case.team.dev(paths=["src/check.py"])
        self.assertEqual(preview(["src"], ["src2"]), "high")

    def test_parent_scope_and_shared_resources_are_respected(self):
        self.task(paths=["src"], resource="screen")

        def check(left, right=PARTS[1], activity="research"):
            profile = ULTRA | {"activity": activity, "parallel": SPLIT | {"parts": [left, right]}}
            return self.effort(profile, id="P")

        write = PARTS[0] | {"mode": "write", "paths": ["src/lib"]}
        self.assertEqual(check(write), "ultra")
        self.assertEqual(check(write | {"paths": ["outside"]}), "high")
        self.assertEqual(check(write, activity="migrate"), "high")
        with self.assertRaises(ValueError):
            check(write | {"mode": " write "})
        tests = [part | {"mode": "test"} for part in PARTS]
        self.assertEqual(check(*tests), "high")
        self.assertEqual(check(tests[0] | {"resource": "isolated"}, tests[1]), "ultra")
        self.case.team.dev(resource="SCREEN")
        self.assertEqual(self.effort(id="P"), "high")
        self.do("cancel", "pm", id="D", note="no longer using screen")
        self.case.team.dev("other", paths=["src/lib"])
        self.assertEqual(self.effort(id="P"), "high")

    def test_completed_formal_work_in_same_iteration_can_be_reused(self):
        self.task("child", test_selection.EDIT, scope="audit inputs", parent="P")
        self.task()
        self.do("claim", "product")
        self.do("finish", "product", id="child", evidence="report")
        plan = self.do("model-plan", id="P")
        self.assertEqual(plan["tool_args"]["thinking"], "high")
        self.assertIn("复用", str(plan["reasons"]))
        self.do("finish", "product", id="P", evidence="report reused")
        self.do("iteration", "pm", id="v2", goal="new input", criteria="new report")
        self.do(
            "task",
            "pm",
            kind="product",
            assignee="product",
            iteration="v2",
            id="fresh",
            scope="new research",
            criteria="verify",
            profile=ULTRA,
        )
        self.assertEqual(self.effort(id="fresh"), "ultra")

    def test_new_formal_work_stops_ultra_at_safe_checkpoint(self):
        self.task()
        self.do("claim", "product")
        session = {"model": "gpt-6.3-astra", "thinking": "ultra"}
        self.assertEqual(
            self.do("checkpoint", "product", note="ok", session=session)["current"]["id"], "P"
        )
        self.task("P2", test_selection.EDIT, scope="audit inputs")
        out = self.do("checkpoint", "product", note="safe", session=session)
        self.assertIsNone(out["current"])
        self.assertTrue(out["switch"]["deferred"])
        self.assertIn("P2", str(out["switch"]["reasons"]))
        self.assertEqual(self.do("queue", "product")["ready"][0]["id"], "P")

    def test_premium_checkpoint_returns_the_actual_head_when_paused(self):
        self.task(priority=3)
        self.do("claim", "product")
        self.task("P2", test_selection.EDIT, scope="audit inputs", priority=2)
        out = self.do(
            "checkpoint",
            "product",
            note="safe",
            session={"model": "gpt-6.3-astra", "thinking": "ultra"},
        )
        self.assertEqual(out["switch"]["id"], "P2")
        self.assertEqual(self.do("queue", "product")["ready"][0]["id"], "P2")

    def test_idle_formal_peer_takes_precedence(self):
        self.task()
        self.assertEqual(self.effort(id="P"), "ultra")
        self.do("member", "pm", id="peer", thread=str(UUID(int=99)), role="product")
        self.assertEqual(self.effort(id="P"), "high")
        self.do(
            "task",
            "pm",
            id="other",
            iteration="v1",
            scope="different",
            kind="product",
            criteria="a",
            assignee="peer",
        )
        self.do("claim", "peer")
        self.assertEqual(self.effort(id="P"), "ultra")
        self.do("finish", "peer", id="other", evidence="done")
        self.assertEqual(self.effort(id="P"), "high")

    def test_legacy_claim_remains_valid_only_for_ordinary_dispatch(self):
        self.task(profile=test_selection.EDIT)
        (wake,) = self.do("wakes")
        args = {"id": "P", "recipient": "product", "version": 1, "token": wake["token"]}
        ordinary = self.do("model-plan", **args)["claim"]
        self.assertNotIn("expected_thinking", ordinary)
        self.do("claim", "product", **ordinary)
        self.do("finish", "product", id="P", evidence="ready")
        self.task("P2", scope="new")
        (wake,) = self.do("wakes")
        claim = self.do("model-plan", **(args | {"id": "P2", "token": wake["token"]}))["claim"]
        for key in ("expected_plan", "expected_thinking"):
            with self.assertRaisesRegex(ValueError, "选型"):
                self.do("claim", "product", **{k: v for k, v in claim.items() if k != key})
        self.do("claim", "product", **claim)

    def test_outdated_or_changed_catalog_cannot_issue_premium_claim(self):
        self.task()
        (wake,) = self.do("wakes")
        args = {"id": "P", "recipient": "product", "version": 1, "token": wake["token"]}
        with patch("selection.today", return_value=date.today() + timedelta(days=8)):
            self.assertNotIn("claim", self.do("model-plan", **args))
        self.case.catalog.write_text(json.dumps(self.picker))
        changed = self.do("model-plan", **args, catalog=str(self.case.catalog))
        self.assertTrue(changed["catalog_changed"])
        self.assertNotIn("claim", changed)
        self.assertFalse(changed["tool_args"])

    def test_release_allows_independent_checks_but_no_temporary_writes(self):
        self.do(
            "task",
            "pm",
            kind="release",
            id="R",
            assignee="rel",
            iteration="v1",
            scope="review",
            criteria="signed evidence",
            profile=ULTRA,
        )
        self.assertEqual(self.effort(id="R"), "ultra")
        parts = [PARTS[0] | {"mode": "write", "paths": ["changelog"]}, PARTS[1]]
        self.assertEqual(
            self.effort(ULTRA | {"parallel": SPLIT | {"parts": parts}}, id="R"), "high"
        )

    def test_new_assignment_invalidates_ultra_between_preflight_and_claim(self):
        self.task()
        self.do(
            "route", "pm", sender="pm", recipient="product", purpose="dispatch", evidence="demo"
        )
        (wake,) = self.do("wakes")
        args = {"id": "P", "recipient": "product", "version": 1, "token": wake["token"]}
        old = self.do("model-plan", **args)
        self.assertEqual(old["claim"]["expected_thinking"], "ultra")
        self.do(
            "wake-sent",
            "pm",
            recipient="product",
            purpose="dispatch",
            token=wake["token"],
            receipt="delivered",
            claim=old["claim"],
        )
        self.do(
            "task",
            "qa",
            kind="qa",
            id="Q",
            scope="audit inputs",
            assignee="qa",
            criteria="check",
            iteration="v1",
        )
        with self.assertRaisesRegex(ValueError, "选型"):
            self.do("claim", "product", **old["claim"])
        self.assertFalse(self.do("queue", "product")["running"])
        session = {**old["tool_args"], "coordinator": "pm", "purpose": "dispatch", "waiting": True}
        self.do(
            "wake-return", "product", token=wake["token"], note="coverage changed", session=session
        )
        wake = next(w for w in self.do("wakes") if w["member"] == "product")
        current = self.do("model-plan", **(args | {"token": wake["token"]}))
        self.assertEqual(current["tool_args"]["thinking"], "high")
        self.do("claim", "product", **current["claim"])

    def test_safe_upgrade_and_downgrade_including_tiny_next_item(self):
        self.do(
            "route", "pm", sender="pm", recipient="product", purpose="dispatch", evidence="demo"
        )
        self.task(profile=test_selection.EDIT)
        self.task("P2", test_selection.EDIT, scope="spellcheck")
        current = self.do("claim", "product")["current"]
        self.do("model-assess", "product", id="P", version=current["version"], profile=MAX)
        session = dict(test_selection.SESSION, coordinator="pm")
        out = self.do(
            "checkpoint",
            "product",
            id="P",
            version=current["version"],
            replan=True,
            note="research decision",
            session=session,
        )
        self.assertEqual(out["switch"]["tool_args"]["thinking"], "max")
        self.do("claim", "product")
        out = self.do(
            "finish",
            "product",
            id="P",
            evidence="done",
            session=session | out["switch"]["tool_args"],
        )
        self.assertIsNone(out["next"])
        self.assertEqual(out["switch"]["tool_args"]["thinking"], "low")

    def test_premium_never_auto_claims_a_simple_job_without_a_return_route(self):
        self.task()
        self.task("P2", test_selection.EDIT, scope="typo")
        self.do("claim", "product")
        out = self.do(
            "finish",
            "product",
            id="P",
            evidence="done",
            session={"model": "gpt-6.3-astra", "thinking": "ultra"},
        )
        self.assertTrue(out["switch"]["deferred"])
        self.assertIsNone(out["next"])
        self.assertEqual(self.do("queue", "product")["ready"][0]["id"], "P2")
