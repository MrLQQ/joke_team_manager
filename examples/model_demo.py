"""Simulate three turns for one product agent, without a live account or network."""

import json
import sys
import tempfile
from pathlib import Path

from demo import SCRIPTS, cli

sys.path.insert(0, str(SCRIPTS))
import catalog  # noqa: E402


def fixtures(root):
    """Generate a simulated fresh guide and catalog from the packaged example data."""
    snapshot = SCRIPTS.parent / "assets" / "model-guide.json"
    tasks = json.loads(snapshot.read_text(encoding="utf-8"))["tasks"]
    efforts = {value: key for key, value in catalog._GUIDE_EFFORTS.items() if key.isascii()}
    available = {}
    lines = ["| " + " | ".join(catalog._HEADERS[1]) + " |", "| --- | --- | --- | --- |"]
    for task, choices in tasks.items():
        cells = [catalog._TASKS[task][1]]
        for model, effort in choices:
            available.setdefault(model, set()).add(effort)
            _, version, family = model.split("-", 2)
            cells.append(f"GPT-{version} {family.title()} · {efforts[effort]}")
        lines.append("| " + " | ".join(cells) + " |")
    models = [
        {
            "model": model,
            "hidden": False,
            "supportedReasoningEfforts": [{"reasoningEffort": e} for e in sorted(levels)],
        }
        for model, levels in available.items()
    ]
    guide = root / "mock-guide.md"
    listing = root / "mock-catalog.json"
    guide.write_text("\n".join(lines), encoding="utf-8")
    listing.write_text(json.dumps({"data": models, "nextCursor": None}), encoding="utf-8")
    return guide, listing


def demo(root):
    def team(action, **data):
        return cli(
            root,
            "team.py",
            "--state",
            str(root / "state"),
            action,
            json.dumps(data, ensure_ascii=False),
        )

    team("init", project="model-demo", id="pm", thread="00000000-0000-4000-8000-000000000001")
    team(
        "member",
        actor="pm",
        id="product",
        role="product",
        thread="00000000-0000-4000-8000-000000000002",
    )
    team("iteration", actor="pm", id="v1", goal="澄清 CSV 预览需求", criteria="提交调研材料")
    team(
        "route",
        actor="pm",
        sender="pm",
        recipient="product",
        purpose="dispatch",
        evidence="离线模拟的派单授权",
    )
    guide, listing = fixtures(root)
    team("model-sync", actor="pm", catalog=str(listing), guide=str(guide))
    small = {"activity": "edit", "level": "simple"}
    jobs = [
        ("P1", "修正调研提纲中的错字", small),
        ("P2", "统一样例中的字段名", small),
        ("P3", "调研互相冲突的总行数统计诉求", {"activity": "research", "level": "critical"}),
        ("P4", "批量更新资料中的已确认术语", {**small, "batch": True}),
    ]
    for key, scope, profile in jobs:
        team(
            "task",
            actor="pm",
            kind="product",
            assignee="product",
            iteration="v1",
            id=key,
            scope=scope,
            criteria="交付可审阅的材料",
            profile=profile,
        )

    previous = None
    result = {}
    for key, scope, profile in jobs:
        args = team("model-plan", id=key)["tool_args"]
        if key == "P2":
            if args != previous or not result.get("next") or result["next"]["id"] != key:
                raise RuntimeError("同档任务应直接续单")
            transition = "同档续单"
        else:
            switch = result.get("switch", {})
            if previous and (args == previous or result["next"] or switch.get("id") != key):
                raise RuntimeError("应保留队首工单供下一轮领取")
            head = team("queue", actor="product")["ready"][0]
            if head["id"] != key or (previous and switch["version"] != head["version"]):
                raise RuntimeError("队首或版本已变化")
            (wake,) = team("wakes")
            plan = team(
                "model-plan",
                id=key,
                recipient="product",
                version=head["version"],
                token=wake["token"],
                catalog=str(listing),
            )
            if args != plan["tool_args"]:
                raise RuntimeError("发单前可用组合有变")
            team(
                "wake-sent",
                actor="pm",
                recipient="product",
                purpose="dispatch",
                token=wake["token"],
                claim=plan["claim"],
                requested=args,
                receipt=f"simulated-{key}",
            )
            team("claim", actor="product", **plan["claim"])
            transition = "首轮接单" if not previous else "新一轮换档"
        if profile["level"] == "simple" and args["thinking"] != "low":
            raise RuntimeError("简单编辑应使用低推理强度")
        print(f"{key}  {transition}  {args['model']} · {args['thinking']}  {scope}")
        result = team(
            "finish",
            actor="product",
            id=key,
            evidence=f"模拟结果 {key}",
            session={**args, "coordinator": "pm", "purpose": "dispatch", "waiting": True},
        )
        previous = args
    if result["next"] or result.get("switch") or team("wakes"):
        raise RuntimeError("演练结束后仍存在待处理事项")


if __name__ == "__main__":
    print("草台班子管理 · 模型选型演练（全部模型目录、指南、会话和回执均为模拟数据）")
    with tempfile.TemporaryDirectory(prefix="jtm-model-") as directory:
        demo(Path(directory).resolve())
    print("四张工单已处理，临时数据已清理。未发信、调用模型或改动 Codex 配置。")
