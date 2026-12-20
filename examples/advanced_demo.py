"""Compare whole-task costs and avoid duplicate parallel work in a temporary team."""

import json
import tempfile
from pathlib import Path

from demo import SCRIPTS, cli
from model_demo import fixtures


def cost(execution, retries, rework, verification, coordination, switching):
    return {
        "execution": execution,
        "retries": retries,
        "rework": rework,
        "verification": verification,
        "coordination": coordination,
        "switching": switching,
    }


def demo(root):
    def team(action, **data):
        return cli(root, "team.py", "--state", str(root / "state"), action, json.dumps(data))

    def research(key, scope, **profile):
        team(
            "task",
            actor="pm",
            kind="product",
            iteration="v1",
            assignee="product",
            id=key,
            scope=scope,
            criteria="给出证据、分歧与取舍建议",
            profile={"activity": "research", "level": "critical", **profile},
        )

    def show(key, scenario, expected):
        plan = team("model-plan", id=key)
        effort = plan["tool_args"].get("thinking")
        if effort != expected:
            raise RuntimeError(f"{scenario} 预期 {expected}，实际 {plan}")
        print(f"{key}  {scenario} → {effort}")
        print("    " + "，".join(plan["reasons"]))

    team("init", project="advanced-demo", id="pm", thread="00000000-0000-4000-8000-000000000001")
    team(
        "member",
        actor="pm",
        id="product",
        role="product",
        thread="00000000-0000-4000-8000-000000000002",
    )
    team("iteration", actor="pm", id="v1", goal="评估离线编辑方案", criteria="形成决策材料")
    guide, listing = fixtures(root)
    snapshot = json.loads((SCRIPTS.parent / "assets" / "model-guide.json").read_text())
    model, regular = snapshot["tasks"]["research"][2]
    picker = json.loads(listing.read_text())
    target = next(m for m in picker["data"] if m["model"] == model)
    target["supportedReasoningEfforts"].extend({"reasoningEffort": e} for e in ("max", "ultra"))
    listing.write_text(json.dumps(picker), encoding="utf-8")
    team("model-sync", actor="pm", catalog=str(listing), guide=str(guide))

    base = cost(20, 20, 35, 15, 10, 0)
    deep = cost(40, 3, 5, 12, 5, 5)
    research(
        "P1",
        "判断是否调整核心产品定位",
        max_reason="decision",
        costs={"base": base, "max": deep},
    )
    show("P1", "深入推理可减少返工，预计总成本从 100 降至 70", "max")

    parts = ["核对访谈中的离线编辑诉求", "比对竞品的离线编辑限制"]
    research(
        "P2",
        "并行查证两组独立资料",
        parallel={
            "depth": 0,
            "independent": True,
            "conflict_free": True,
            "team_review": "组内仅有一名产品，当前没有覆盖这两项调研的正式工单",
            "benefit": "两组资料可同时独立核对，降低等待和遗漏导致的返工",
            "parts": [{"scope": scope, "mode": "read"} for scope in parts],
        },
        costs={"base": base, "ultra": cost(30, 5, 10, 15, 15, 5)},
    )
    show("P2", "暂无其他产品人手，预计并行总成本从 100 降至 80", "ultra")
    research("P3", parts[0])
    show("P2", "新增正式工单 P3 已覆盖访谈核对，重新评估原计划", regular)

    research(
        "P4",
        "权衡离线版功能组合",
        max_reason="decision",
        costs={"base": base, "max": cost(75, 5, 5, 15, 5, 5)},
    )
    show("P4", "升级后预计总成本从 100 增至 110，保留常规档", regular)


if __name__ == "__main__":
    print("草台班子管理 · Max 与 Ultra 离线演练。成本为模拟相对值，不代表真实用量。")
    with tempfile.TemporaryDirectory(prefix="jtm-advanced-") as directory:
        demo(Path(directory).resolve())
    print("临时台账已清理。未调用真实模型、发送消息或修改 Codex 配置。")
