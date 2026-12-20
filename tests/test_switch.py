"""Exercise queue transitions independently of the model-selection policy."""

import unittest
from unittest.mock import patch

import test_team
from prd_fixtures import align

SESSION = {"model": "example", "thinking": "medium"}
SWITCH = {"model": "example", "thinking": "high"}


class TurnSwitch(unittest.TestCase):
    def setUp(self):
        self.team = test_team.LocalTeam()
        self.addCleanup(self.team.doCleanups)
        self.team.setUp()
        self.do = self.team.do
        self.dev = self.team.dev
        selector = patch("work.selection.switch", return_value=SWITCH)
        self.select = selector.start()
        self.addCleanup(selector.stop)

    def test_finish_leaves_next_ready_with_one_wake_and_guarded_claim(self):
        self.dev("first")
        task = self.dev("next", depends=["first"])
        self.do("claim", "a")
        self.select.return_value = dict(SWITCH, id="next")
        result = self.do("finish", "a", id="first", evidence="ok", session=SESSION)
        self.assertEqual(result["result"]["status"], "done")
        self.assertIsNone(result["next"])
        self.assertEqual(result["switch"], dict(SWITCH, id="next"))
        self.assertEqual(self.select.call_args.args[1:], (task, SESSION))
        self.assertEqual(self.do("show", id="next")["status"], "queued")
        (wake,) = self.do("wakes")
        self.assertEqual(wake["member"], "a")
        self.assertIsNone(wake["sent"])
        expected = {"expected_id": "next", "expected_version": task["version"]}
        self.assertTrue(self.do("claim", "a", **expected)["acquired"])
        self.assertFalse(self.do("wakes"))
        with self.assertRaises(ValueError):
            self.do("claim", "a", **expected)
        self.assertFalse(self.do("claim", "a")["acquired"])
        self.select.assert_called_once()

    def test_no_switch_keeps_auto_claim(self):
        self.select.return_value = None
        self.dev("first")
        self.dev("second")
        self.do("claim", "a")
        result = self.do("finish", "a", id="first", evidence="ok")
        self.assertNotIn("switch", result)
        self.assertEqual(result["next"]["id"], "second")
        self.assertFalse(self.do("wakes"))
        self.assertIsNone(self.select.call_args.args[2])
        self.assertIsNone(self.do("block", "a", id="second", note="wait")["next"])
        self.select.assert_called_once()

    def test_checkpoint_only_switches_for_actual_preemption(self):
        self.dev("old")
        self.dev("later")
        self.do("claim", "a")
        self.assertEqual(self.do("checkpoint", "a", note="saved")["current"]["id"], "old")
        self.select.assert_not_called()
        self.dev("urgent", p=0)
        self.select.return_value = dict(SWITCH, id="urgent")
        result = self.do("checkpoint", "a", note="saved", session=SESSION)
        self.assertEqual(result["previous"], "old")
        self.assertFalse(result["acquired"])
        self.assertIsNone(result["current"])
        self.assertEqual(result["switch"], dict(SWITCH, id="urgent"))
        self.assertEqual(self.select.call_args.args[1]["id"], "urgent")
        queue = self.do("queue", "a")
        self.assertIsNone(queue["running"])
        self.assertEqual([t["id"] for t in queue["ready"]], ["urgent", "old", "later"])
        self.assertEqual([w["member"] for w in self.do("wakes")], ["a"])

    def test_checkpoint_stale_prd_can_switch_to_other_iteration(self):
        self.dev("old")
        self.do("claim", "a")
        self.do("iteration", "pm", id="v2", goal="new", criteria="new")
        align(self.do, "v2")
        self.do(
            "task",
            "lead",
            id="new",
            iteration="v2",
            kind="dev",
            assignee="a",
            scope="new",
            criteria="new",
        )
        self.do(
            "prd-submit",
            "product",
            iteration="v1",
            revision="D2",
            previous="R1",
            document="D2.md",
            findings="changed",
        )
        self.select.return_value = dict(SWITCH, id="new")
        result = self.do("checkpoint", "a", note="old work saved", session=SESSION)
        self.assertIsNone(result["current"])
        self.assertEqual(result["switch"], dict(SWITCH, id="new"))
        self.assertEqual(self.do("show", id="old")["status"], "blocked")
        self.assertEqual(self.select.call_args.args[1]["id"], "new")

    def test_block_and_retest_consider_current_phase(self):
        self.do(
            "task",
            "qa",
            id="Q",
            iteration="v1",
            kind="qa",
            assignee="qa",
            scope="first",
            criteria="first",
        )
        self.do("claim", "qa")
        self.team.candidate("C1", "r1")
        self.team.bug()
        self.do("dispatch", "lead", id="F", assignee="a", note="fix")
        self.do("claim", "a")
        self.do("finish", "a", id="F", evidence="fixed")
        self.team.candidate("C2", "r2")
        self.do("integrate", "lead", id="F", candidate="C2")
        self.select.return_value = dict(SWITCH, id="F")
        result = self.do("block", "qa", id="Q", note="wait", session=SESSION)
        self.assertIsNone(result["next"])
        self.assertEqual(result["switch"], dict(SWITCH, id="F"))
        self.assertEqual(self.select.call_args.args[1]["status"], "retest")
        self.assertEqual(self.do("show", id="F")["status"], "retest")
        self.do("claim", "qa")
        self.do("resume", "qa", id="Q", note="ready")
        self.select.return_value = dict(SWITCH, id="Q")
        result = self.do(
            "retest",
            "qa",
            id="F",
            candidate="C2",
            result="pass",
            evidence="verified",
            session=SESSION,
        )
        self.assertIsNone(result["next"])
        self.assertEqual(result["switch"], dict(SWITCH, id="Q"))
        self.assertEqual(self.select.call_args.args[1]["id"], "Q")
        self.assertEqual(self.do("show", id="F")["status"], "done")

    def test_guarded_claim_rejects_partial_stale_reordered_or_empty_queue(self):
        self.dev("first")
        for args in (
            {"expected_id": "first"},
            {"expected_version": 1},
            {"expected_id": "first", "expected_version": True},
        ):
            with self.assertRaises(ValueError):
                self.do("claim", "a", **args)
        self.do("priority", "pm", id="first", priority=1, note="changed")
        with self.assertRaises(ValueError):
            self.do("claim", "a", expected_id="first", expected_version=1)
        self.dev("urgent", p=0)
        with self.assertRaises(ValueError):
            self.do("claim", "a", expected_id="first", expected_version=2)
        with self.assertRaises(ValueError):
            self.do("claim", "b", expected_id="first", expected_version=2)
        self.assertIsNone(self.do("queue", "a")["running"])
        self.assertEqual(self.do("claim", "a")["current"]["id"], "urgent")
        self.select.assert_not_called()


if __name__ == "__main__":
    unittest.main()
