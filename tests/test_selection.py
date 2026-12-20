"""Integrated policy, handoff and catalog tests. No live model calls."""

import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import test_team
from test_catalog import guide

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from model_demo import fixtures  # noqa: E402

EDIT = {"activity": "edit", "level": "simple"}
REFACTOR = {"activity": "migrate", "level": "complex"}
SESSION = {
    "coordinator": "lead",
    "purpose": "dispatch",
    "waiting": True,
    "model": "gpt-6-luna",
    "thinking": "low",
}


class SelectionTest(unittest.TestCase):
    def setUp(self):
        team = test_team.LocalTeam()
        self.addCleanup(team.doCleanups)
        team.setUp()
        self.team = team
        self.do = team.do
        self.guide, self.catalog = fixtures(team.root)

    def sync(self):
        return self.do("model-sync", "pm", catalog=str(self.catalog), guide=str(self.guide))

    def route(self):
        self.do("route", "pm", sender="lead", recipient="a", purpose="dispatch", evidence="test")

    def plan(self, profile):
        return self.do("model-plan", profile=profile)

    def test_opt_in_and_no_files_read_implicitly(self):
        self.team.dev(profile=EDIT)
        before = (self.team.state / "team.sqlite3").read_bytes()
        self.assertEqual(self.do("model-plan", id="D")["tool_args"], {})
        self.assertTrue(self.do("model-status")["catalog_due"])
        with self.assertRaises(ValueError):
            self.do("model-sync", "a", catalog=str(self.catalog))
        self.assertEqual(before, (self.team.state / "team.sqlite3").read_bytes())
        self.sync()
        self.assertNotIn(str(self.team.root), str(self.do("history")))
        self.assertEqual(self.do("model-plan", id="D")["tool_args"]["thinking"], "low")

    def test_different_work_same_developer(self):
        self.sync()
        self.route()
        self.team.dev("rename", profile=EDIT)
        self.team.dev("refactor", profile=REFACTOR)
        self.team.dev("tiny", profile=EDIT)
        self.do("claim", "a")
        res = self.do("finish", "a", id="rename", evidence="ok", session=SESSION)
        self.assertIsNone(res["next"])
        self.assertEqual(res["switch"]["tool_args"], {"model": "gpt-6.2-sol", "thinking": "high"})
        (wake,) = self.do("wakes")
        data = {
            "recipient": "a",
            "id": "refactor",
            "version": res["switch"]["version"],
            "token": wake["token"],
        }
        plan = self.do("model-plan", **data)
        self.assertEqual(plan["tool_args"], res["switch"]["tool_args"])
        self.do(
            "wake-sent",
            "lead",
            recipient="a",
            purpose="dispatch",
            token=wake["token"],
            receipt="demo",
        )
        with self.assertRaises(ValueError):
            self.do("model-plan", **data)
        self.do("claim", "a", **plan["claim"])
        res = self.do(
            "finish", "a", id="refactor", evidence="ok", session=SESSION | plan["tool_args"]
        )
        self.assertEqual(res["next"]["id"], "tiny")
        self.assertNotIn("switch", res)

    def test_stale_queue_head_before_dispatch(self):
        self.sync()
        self.team.dev("rename", profile=EDIT)
        (wake,) = self.do("wakes")
        self.team.dev("urgent", p=0, profile=REFACTOR)
        with self.assertRaisesRegex(ValueError, "队首"):
            self.do("model-plan", id="rename", recipient="a", version=1, token=wake["token"])

    def test_acknowledge_stale_dispatch_only_once_after_priority_change(self):
        self.sync()
        self.route()
        self.team.dev("small", profile=EDIT)
        (wake,) = self.do("wakes")
        plan = self.do("model-plan", id="small", recipient="a", version=1, token=wake["token"])
        self.do(
            "wake-sent",
            "lead",
            recipient="a",
            purpose="dispatch",
            token=wake["token"],
            receipt="sent-1",
            claim=plan["claim"],
        )
        ack = {"token": wake["token"], "session": SESSION, "note": "read original dispatch"}
        with self.assertRaises(ValueError):
            self.do("wake-return", "a", **ack)
        self.team.dev("urgent", p=0, profile=REFACTOR)
        with self.assertRaises(ValueError):
            self.do("claim", "a", **plan["claim"])
        with self.assertRaises(ValueError):
            self.do("wake-return", "b", **ack)
        self.assertEqual(self.do("wake-return", "a", **ack)["pending"], "urgent")
        with self.assertRaises(ValueError):
            self.do("wake-return", "a", **ack)
        (new,) = self.do("wakes")
        self.assertNotEqual(wake["token"], new["token"])
        self.assertIsNone(new["sent"])
        dispatch = self.do("model-plan", id="urgent", recipient="a", version=1, token=new["token"])
        self.assertEqual(self.do("claim", "a", **dispatch["claim"])["current"]["id"], "urgent")

    def test_reassessment_and_policy_changes_invalidate_preflight(self):
        self.sync()
        self.team.dev(profile=EDIT)
        (wake,) = self.do("wakes")
        fields = {"id": "D", "recipient": "a", "version": 1, "token": wake["token"]}
        old = self.do("model-plan", **fields)
        self.do("model-assess", "lead", id="D", version=1, profile=REFACTOR)
        with self.assertRaisesRegex(ValueError, "选型"):
            self.do("claim", "a", **old["claim"])
        new = self.do("model-plan", **fields)
        self.assertNotEqual(old["claim"], new["claim"])
        self.sync()
        with self.assertRaisesRegex(ValueError, "选型"):
            self.do("claim", "a", **new["claim"])

    def test_invalid_profile_and_stale_assessment_roll_back(self):
        with self.assertRaises(ValueError):
            self.team.dev(profile=EDIT | {"goal": "ultimate"})
        self.assertFalse(self.do("wakes"))
        self.team.dev(profile=EDIT)
        for who, version in [("b", 1), ("pm", 2)]:
            with self.assertRaises(ValueError):
                self.do("model-assess", who, id="D", version=version, profile=REFACTOR)

    def test_no_route_no_waiter_or_no_change_keeps_automatic_queue(self):
        self.sync()
        for key in ["1", "2", "3", "4"]:
            self.team.dev(key, profile=REFACTOR)
        self.do("claim", "a")
        for current, following, session in [
            ("1", "2", SESSION),
            ("2", "3", SESSION | {"waiting": False}),
            ("3", "4", SESSION | {"model": "gpt-6.2-sol", "thinking": "high"}),
        ]:
            res = self.do("finish", "a", id=current, evidence="ok", session=session)
            self.assertEqual(res["next"]["id"], following)
            self.assertFalse(self.do("wakes"))
            if current == "1":
                self.route()

    def test_effort_only_change_at_safe_checkpoint(self):
        self.sync()
        self.route()
        self.team.dev(profile={"activity": "feature", "level": "standard"})
        work = self.do("claim", "a")["current"]
        self.do("model-assess", "lead", id="D", version=work["version"], profile=REFACTOR)
        session = SESSION | {"model": "gpt-6.2-sol", "thinking": "medium"}
        result = self.do(
            "checkpoint",
            "a",
            id="D",
            note="saved",
            version=work["version"],
            replan=True,
            session=session,
        )
        self.assertIsNone(result["current"])
        switch = result["switch"]
        self.assertEqual(switch["tool_args"]["thinking"], "high")
        self.assertGreater(switch["version"], work["version"])
        self.assertEqual(self.do("queue", "a")["ready"][0]["version"], switch["version"])
        self.do("claim", "a", expected_id="D", expected_version=switch["version"])
        self.assertEqual(self.do("model-plan", id="D")["tool_args"], switch["tool_args"])

    def test_retest_does_not_reuse_repair_profile(self):
        self.sync()
        self.team.candidate("C1", "build-1")
        self.team.bug()
        self.do("dispatch", "lead", id="F", assignee="a", note="owner", profile=REFACTOR)
        self.do("claim", "a")
        self.do("finish", "a", id="F", evidence="fix")
        self.team.candidate("C2", "build-2")
        task = self.do("integrate", "lead", id="F", candidate="C2")
        self.assertFalse(self.do("model-plan", id="F")["tool_args"])
        plan = self.do(
            "model-assess",
            "qa",
            id="F",
            version=task["version"],
            profile={"activity": "gui", "level": "standard"},
        )
        self.assertEqual(plan["tool_args"], {"model": "gpt-6.1-terra", "thinking": "high"})

    def test_new_model_requires_updated_guide_and_exact_visible_effort(self):
        self.sync()
        self.catalog.write_text(
            json.dumps(
                {
                    "data": [
                        {
                            "model": "gpt-9-new",
                            "hidden": False,
                            "supportedReasoningEfforts": [{"reasoningEffort": "xhigh"}],
                        }
                    ]
                }
            )
        )
        plan = self.do("model-plan", profile=EDIT, catalog=str(self.catalog))
        self.assertTrue(plan["catalog_changed"])
        self.assertFalse(plan["tool_args"])
        with self.assertRaises(ValueError):
            self.do("model-sync", "pm", catalog=str(self.catalog))
        self.guide.write_text("invalid")
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(self.plan(EDIT)["tool_args"]["model"], "gpt-6-luna")
        self.guide.write_text(guide())
        self.sync()
        critical = {"activity": "research", "level": "critical"}
        self.assertEqual(self.plan(critical)["tool_args"]["model"], "gpt-9-new")
        self.catalog.write_text(
            json.dumps(
                {
                    "data": [
                        {
                            "model": "gpt-9-new",
                            "hidden": False,
                            "supportedReasoningEfforts": [{"reasoningEffort": "low"}],
                        }
                    ]
                }
            )
        )
        self.sync()
        self.assertFalse(self.plan(critical)["tool_args"])

    def test_expired_source_and_stale_cache_are_advice_only(self):
        self.sync()
        with patch("selection.today", return_value=date.today() + timedelta(days=7)):
            self.assertTrue(self.do("model-status")["guide_due"])
            self.assertFalse(self.plan(EDIT)["tool_args"])
        self.catalog.write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "slug": "gpt-6-luna",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "low"}],
                        }
                    ],
                    "fetched_at": "2001-01-01T00:00:00Z",
                }
            )
        )
        self.assertTrue(self.sync()["catalog_due"])
        self.assertFalse(self.plan(EDIT)["tool_args"])
        self.catalog.write_text(json.dumps({"result": json.loads(self.catalog.read_text())}))
        self.assertTrue(self.sync()["catalog_due"])

    def test_priority_is_not_complexity_and_higher_quality_is_explicit(self):
        self.sync()
        self.team.dev("urgent", p=0, profile=EDIT)
        self.assertEqual(self.do("model-plan", id="urgent")["goal"], "economy")
        for extra in [
            {"conflict": True},
            {"failures": 2},
            {"high_risk": True},
            {"level": "critical"},
        ]:
            self.assertEqual(self.plan(REFACTOR | extra)["goal"], "quality")
        self.assertEqual(self.plan(EDIT | {"verified": False})["goal"], "balanced")
        for bad in [{"failures": True}, {"level": "max"}, {"activity": "unlisted"}, {"auto": True}]:
            with self.assertRaises(ValueError):
                self.plan(EDIT | bad)
