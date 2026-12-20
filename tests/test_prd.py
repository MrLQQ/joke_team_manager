"""Review, rework and migration scenarios using synthetic local teams."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import UUID

from prd_fixtures import align, finalize, review

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "joke_team_manager" / "scripts"))
import quality  # noqa: E402
import store  # noqa: E402
from team import execute  # noqa: E402


class RequirementsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.do("init", id="pm", thread=str(UUID(int=1)), project="prd-demo")
        for idx, (who, role) in enumerate(
            [
                ("lead", "dev_lead"),
                ("qa", "qa"),
                ("product", "product"),
                ("dev", "dev"),
                ("rel", "release"),
            ],
            start=2,
        ):
            self.do("member", "pm", id=who, role=role, thread=str(UUID(int=idx)))
        self.do("iteration", "pm", id="v1", goal="preview", criteria="待确认")

    def do(self, action, actor=None, **data):
        if actor:
            data["actor"] = actor
        return execute(self.root, action, data)

    def create(self, kind, who, key="WORK"):
        return self.do(
            "task",
            "pm",
            iteration="v1",
            id=key,
            kind=kind,
            assignee=who,
            scope="preview",
            criteria="验收",
        )

    def state(self):
        return self.do("prd", iteration="v1")

    def post(self, actor="product", draft="D1", **extra):
        return self.do(
            "prd-submit",
            actor,
            iteration="v1",
            revision=draft,
            document="draft.md",
            findings="模拟反馈",
            **extra,
        )

    def decide(self, outcome="approve", **extra):
        return self.do(
            "prd-decide",
            "pm",
            iteration="v1",
            revision="D1",
            outcome=outcome,
            reason="比较用户价值及成本",
            **extra,
        )

    def register(self, key="C1", **extra):
        return self.do(
            "candidate",
            "lead",
            iteration="v1",
            candidate=key,
            revision=f"build-{key}",
            location="dist",
            authors=["dev"],
            cases=["read"],
            **extra,
        )

    def test_pre_review_research_but_not_delivery(self):
        self.assertEqual(self.state()["stage"], "research")
        self.create("research", "pm", "FEAS")
        self.create("product", "product", "RESEARCH")
        self.assertEqual(self.do("claim", "product")["current"]["id"], "RESEARCH")
        for kind, who in [
            ("product", "pm"),
            ("research", "product"),
            ("plan", "lead"),
            ("qa", "qa"),
            ("release", "rel"),
            ("dev", "dev"),
        ]:
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.create(kind, who)
        with self.assertRaises(ValueError):
            self.register()
        with self.assertRaises(ValueError):
            self.post("pm")

    def test_missing_feedback_and_role_separation(self):
        self.post()
        with self.assertRaises(ValueError):
            self.decide()
        for who in ("product", "dev", "pm"):
            with self.assertRaises(ValueError):
                self.do("prd-review", who, iteration="v1", revision="D1", feedback="缺少依据")
        self.do("prd-review", "lead", iteration="v1", revision="D1", feedback="实现成本")
        self.do("role", "pm", id="lead", role="qa_lead")
        with self.assertRaises(ValueError):
            self.do("prd-review", "lead", iteration="v1", revision="D1", feedback="不能兼任")

    def test_only_qa_lead_represents_multiple_testers(self):
        self.post()
        self.do("member", "pm", id="qa2", role="qa", thread=str(UUID(int=9)))
        with self.assertRaises(ValueError):
            self.do("prd-review", "qa", iteration="v1", revision="D1", feedback="测试计划")
        self.do("role", "pm", id="qa", role="qa_lead")
        self.do("prd-review", "qa", iteration="v1", revision="D1", feedback="验收边界")

    def test_clarification_cannot_be_bypassed(self):
        review(self.do)
        self.assertEqual(self.decide("ask_user")["stage"], "await_user")
        with self.assertRaises(ValueError):
            self.decide()
        with self.assertRaises(ValueError):
            self.post(draft="D2", previous="D1")
        with self.assertRaises(ValueError):
            finalize(self.do)
        self.decide(user_evidence="用户答复 1")
        finalize(self.do)
        self.assertEqual(self.state()["stage"], "ready")
        self.assertEqual(self.do("status")["iterations"][0]["criteria"], "20 lines")
        self.assertEqual(self.register()["prd_revision"], "R1")

    def test_changed_review_requires_product_reply(self):
        review(self.do)
        self.do("prd-review", "qa", iteration="v1", revision="D1", feedback="新增空文件边界")
        with self.assertRaises(ValueError):
            self.decide()
        self.do("prd-review", "product", iteration="v1", revision="D1", feedback="空文件提示补入")
        self.decide("rework")
        with self.assertRaises(ValueError):
            finalize(self.do)
        self.post(draft="D2", previous="D1")
        self.assertEqual(self.state()["reviews"], {})

    def test_keep_decision_owner_until_response_and_writeback(self):
        review(self.do)
        self.decide("ask_user")
        with self.assertRaisesRegex(ValueError, "等待用户答复"):
            self.do("rotate", "pm", id="rel", former_role="release")
        with self.assertRaisesRegex(ValueError, "回写"):
            self.do("member-state", "pm", id="product", status="draining")
        self.decide(user_evidence="用户答复 1")
        with self.assertRaisesRegex(ValueError, "回写"):
            self.do("role", "pm", id="product", role="dev")
        with self.assertRaisesRegex(ValueError, "回写"):
            self.do("rotate", "pm", id="product", former_role="product")
        finalize(self.do)
        self.do("rotate", "pm", id="rel", former_role="release")

    def test_replacement_lead_must_confirm_before_delivery(self):
        review(self.do)
        self.decide()
        self.do(
            "prd-final",
            "product",
            iteration="v1",
            revision="D1",
            final="R1",
            document="R1.md",
            changes="边界",
            goal="首屏",
            criteria="20 条",
        )
        note = {"iteration": "v1", "revision": "R1", "note": "核对首屏"}
        for who in ("product", "lead"):
            self.do("prd-confirm", who, **note)
        self.do("role", "pm", id="lead", role="dev")
        self.do("role", "pm", id="dev", role="dev_lead")
        with self.assertRaises(ValueError):
            self.do("prd-confirm", "qa", **note)
        self.assertEqual(self.state()["stage"], "confirming")
        self.do("prd-confirm", "dev", **note)
        self.assertEqual(self.do("prd-confirm", "qa", **note)["stage"], "ready")

    def test_confirm_only_the_final_revision(self):
        review(self.do)
        self.decide()
        final = {
            "iteration": "v1",
            "revision": "D1",
            "final": "R1",
            "document": "r1.md",
            "changes": "排除总数",
            "goal": "只读",
            "criteria": "20 lines",
        }
        with self.assertRaises(ValueError):
            self.do("prd-final", "pm", **final)
        self.do("prd-final", "product", **final)
        for who, rev in [("lead", "D1"), ("pm", "R1")]:
            with self.assertRaises(ValueError):
                self.do("prd-confirm", who, iteration="v1", revision=rev, note="ok")
        for who in ("product", "lead"):
            self.do("prd-confirm", who, iteration="v1", revision="R1", note="ok")
        with self.assertRaises(ValueError):
            self.create("dev", "dev")
        self.do(
            "prd-confirm", "qa", iteration="v1", revision="R1", agree=False, note="未明确空文件"
        )
        self.assertEqual(self.state()["stage"], "rework")
        with self.assertRaises(ValueError):
            self.register()

    def test_product_clarifies_without_changing_baseline(self):
        align(self.do)
        details = {
            "iteration": "v1",
            "revision": "R1",
            "section": "AC-1",
            "question": "样例有表头加 20 条记录，是否截断？",
            "answer": "表头不计，展示全部 20 条。",
        }
        for who in ("pm", "qa", "lead"):
            with self.assertRaises(ValueError):
                self.do("prd-clarify", who, **details)
        before = self.state()
        self.do("prd-clarify", "product", **details)
        after = self.state()
        self.assertEqual(after["clarifications"][0]["answer"], details["answer"])
        self.assertEqual(after["confirmations"], before["confirmations"])
        self.assertEqual(self.create("dev", "dev")["prd_revision"], "R1")
        self.post(draft="D2", previous="R1")
        with self.assertRaises(ValueError):
            self.do("prd-clarify", "product", **details)

    def test_change_freezes_work_and_stale_evidence(self):
        align(self.do)
        self.create("dev", "dev", "A")
        self.create("dev", "dev", "B")
        self.do("claim", "dev")
        self.register()
        self.post(draft="D2", previous="R1")
        self.assertFalse(self.do("quality", candidate="C1")["current"])
        self.assertFalse(self.do("queue", "dev")["ready"])
        with self.assertRaises(ValueError):
            self.do("finish", "dev", id="A", evidence="stale")
        self.assertIsNone(self.do("checkpoint", "dev", note="安全暂停")["current"])
        self.assertEqual(self.do("history", id="A")[0]["action"], "checkpoint")
        align(self.do, draft="D3", final="R2", previous="D2")
        self.assertFalse(self.do("claim", "dev")["current"])
        for action, who in [("signoff", "qa"), ("accept", "pm"), ("release", "rel")]:
            with self.assertRaisesRegex(ValueError, "旧 PRD"):
                self.do(action, who, candidate="C1")
        with self.assertRaises(ValueError):
            self.register("C2", prd_revision="R1")
        self.assertEqual(self.do("quality", candidate="C1")["prd_revision"], "R1")
        self.do("rebind", "lead", id="A", prd_revision="R2", criteria="new", note="复核边界")
        self.do("resume", "dev", id="A", note="可以继续")
        self.assertEqual(self.do("claim", "dev")["current"]["prd_revision"], "R2")
        self.assertIsNone(self.do("finish", "dev", id="A", evidence="tested")["next"])

    def test_upgrade_is_transactional_and_preserves_inflight(self):
        path = self.root / "old"
        path.mkdir()
        file = path / "team.sqlite3"
        db = sqlite3.connect(file)
        db.executescript(store.SCHEMA + quality.SCHEMA)
        db.executescript("""
          INSERT INTO project VALUES ('old',1);
          INSERT INTO members(id,host,thread,role,original,title,suggested)
            VALUES ('pm','local','old-pm','pm','','',''),('lead','local','old-lead','dev_lead','','','');
          INSERT INTO iterations VALUES ('old','goal','criteria');
          INSERT INTO tasks(id,iteration,kind,scope,criteria,priority,status,assignee,first_at,updated,details)
            VALUES ('work','old','dev','old','verified',1,'running','lead',1,1,'{}');
        """)
        db.close()
        before = file.read_bytes()
        self.assertEqual(execute(path, "status", {})["iterations"][0]["prd_stage"], "legacy")
        with self.assertRaises(ValueError):
            execute(path, "iteration", {"actor": "lead", "id": "bad"})
        self.assertEqual(file.read_bytes(), before)
        execute(path, "finish", {"actor": "lead", "id": "work", "evidence": "existing"})
        execute(
            path, "iteration", {"actor": "pm", "id": "new", "goal": "next", "criteria": "pending"}
        )
        self.assertEqual(execute(path, "prd", {"iteration": "old"})["stage"], "legacy")
        self.assertEqual(execute(path, "prd", {"iteration": "new"})["stage"], "research")
        self.assertEqual(execute(path, "show", {"id": "work"})["status"], "done")
