"""Synthetic Codex picker responses and guide snapshots. No network or account access."""

import unittest

from joke_team_manager.scripts import catalog


def guide(language=0):
    labels = [row[language] for row in catalog._TASKS.values()]
    header, row = (
        (
            "| 您正在处理哪类任务？ | 获得更多使用次数 | 兼顾用量和质量 | 更高的输出质量 |",
            "| GPT-8 Luna · 低 | GPT-8.10 Sol · 中 | GPT-9 New · 极高 |",
        ),
        (
            "| Task | Get more usage | Balanced | Higher quality outputs |",
            "| GPT-8 Luna · Low | GPT-8.10 Sol · Medium | GPT-9 New · Extra high |",
        ),
    )[language]
    table = [header, "| --- | --- | --- | --- |"]
    rows = [f"| {label} {row}" for label in labels]
    return "\n".join(["# Guide", *table, *rows[:4], "", *table, *rows[4:]])


class GuideTest(unittest.TestCase):
    def test_chinese_and_english_map_to_exact_future_ids(self):
        parsed = catalog.load_guide(guide())
        self.assertEqual(parsed, catalog.load_guide(guide(1)))
        self.assertEqual(
            set(parsed),
            set(
                "edit bug debug feature migrate ui draft deliver complex organize research controls gui".split()
            ),
        )
        self.assertEqual(
            parsed["edit"],
            [("gpt-8-luna", "low"), ("gpt-8.10-sol", "medium"), ("gpt-9-new", "xhigh")],
        )

    def test_malformed_or_partial_guide_cannot_replace_known_recommendations(self):
        text = guide()
        for invalid in (
            None,
            "",
            text.replace("对现有文件做小幅修改", "changed"),
            text.replace("兼顾用量和质量 | 更高的输出质量", "更高的输出质量 | 兼顾用量和质量"),
            text.replace("---", "-"),
            text.replace(" · 极高", " · Max", 1),
            text.replace("GPT-9 New", "run a command", 1),
            text.replace(" · 中 |", " · 中 | extra |", 1),
            text + "\n" + text,
            "```md\n" + text + "\n```",
        ):
            with self.subTest(sample=str(invalid)[:70]), self.assertRaises(ValueError):
                catalog.load_guide(invalid)


class ModelCatalogTest(unittest.TestCase):
    def setUp(self):
        self.model = {
            "id": "example",
            "model": "gpt-8-luna",
            "hidden": False,
            "supportedReasoningEfforts": [
                {"reasoningEffort": e} for e in ["low", "high", "ultra", "max", None, []]
            ],
        }

    def test_list_filters_hidden_missing_or_invalid_entries(self):
        rows = [
            self.model,
            self.model | {"model": "hidden", "hidden": True},
            self.model | {"model": "bad flag", "hidden": "false"},
            self.model | {"model": "../unsafe"},
            {"model": "unknown", "supportedReasoningEfforts": [{"reasoningEffort": "high"}]},
            self.model | {"model": "empty", "supportedReasoningEfforts": []},
            self.model | {"model": "no-list", "supportedReasoningEfforts": "high"},
            None,
        ]
        response = {"data": rows, "nextCursor": None}
        expected = {"gpt-8-luna": {"low", "high"}}
        self.assertEqual(catalog.load_models(response), expected)
        self.assertEqual(catalog.load_models({"id": 1, "result": response}), expected)

    def test_local_cache_respects_picker_visibility_and_effort(self):
        model = {
            "slug": "gpt-9-new",
            "supported_reasoning_levels": [
                {"effort": e} for e in ["medium", "xhigh", "persistent"]
            ],
        }
        response = {
            "models": [
                model | {"visibility": "list"},
                model | {"visibility": "hide", "slug": "hidden"},
                model | {"slug": "no-visibility"},
            ],
            "fetched_at": "2026-01-01T00:00:00Z",
        }
        self.assertEqual(catalog.load_models(response), {"gpt-9-new": {"medium", "xhigh"}})

    def test_invalid_or_incomplete_responses_rejected(self):
        for data in (
            None,
            {},
            {"result": []},
            {"data": {}},
            {"data": []},
            {"data": [self.model], "nextCursor": "more"},
            {"data": [self.model], "models": []},
            {"models": [{"slug": "abc", "visibility": "hide"}]},
            {
                "data": [
                    self.model,
                    self.model | {"supportedReasoningEfforts": [{"reasoningEffort": "low"}]},
                ]
            },
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                catalog.load_models(data)
