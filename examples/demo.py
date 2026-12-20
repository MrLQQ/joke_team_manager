"""Run a complete local team exercise with no live conversations or external calls."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "joke_team_manager" / "scripts"


def cli(root, script, *args):
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / script), *args],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode:
        raise SystemExit(result.stderr.strip())
    return json.loads(result.stdout)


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

    def claim(actor, expected):
        current = team("claim", actor=actor)["current"]
        if not current or current["id"] != expected:
            raise RuntimeError(f"{actor} 未按预期领取 {expected}")

    def check(candidate, rows, limit):
        # Simulated preview. C1 mistakenly counts the header towards its limit.
        visible = list(range(1, rows + 1))[:limit]
        expected = min(rows, 20)
        return team(
            "check",
            candidate=candidate,
            actor="qa",
            case=f"rows-{rows}",
            environment="离线样例",
            steps=f"预览带表头的 {rows} 行数据",
            expected=f"{expected} 行",
            actual=f"{len(visible)} 行",
            result="pass" if len(visible) == expected else "fail",
            evidence=f"模拟输出行号 {visible}",
        )

    goal = "CSV 预览器只显示前 20 行数据，表头不计入行数。"
    criteria = "输入 19、20、21 行时应分别显示 19、20、20 行。"
    cases = ["rows-19", "rows-20", "rows-21"]
    roles = {
        "pm": "pm",
        "lead": "dev_lead",
        "A": "dev",
        "B": "dev",
        "qa": "qa",
        "publisher": "release",
    }
    for i, (actor, role) in enumerate(roles.items(), start=1):
        thread = f"00000000-0000-4000-8000-{i:012d}"
        if role == "pm":
            team("init", project="csv-demo", id=actor, thread=thread)
        else:
            team("member", actor="pm", id=actor, role=role, thread=thread)
    cli(
        root,
        "landing.py",
        "--path",
        str(root / "LANDING.md"),
        "init",
        "--project",
        "CSV 预览器",
        "--goal",
        goal + criteria,
        "--empty",
    )
    print("① 临时项目已登记 PM、开发组长、开发 A 和 B、独立 QA、发布负责人，并建立 Landing。")

    team("iteration", actor="pm", id="V1", goal=goal, criteria=criteria)
    team(
        "task",
        actor="lead",
        iteration="V1",
        id="DEV-11",
        kind="dev",
        scope="读取 CSV",
        assignee="A",
        backup="B",
        priority=2,
        criteria=criteria,
    )
    claim("A", "DEV-11")
    team("finish", actor="A", id="DEV-11", evidence="开发自测已能读取 10 行样例")
    team(
        "candidate",
        actor="lead",
        candidate="C1",
        iteration="V1",
        authors=["A"],
        cases=cases,
        revision="demo-build-1",
        location="离线模拟样例 C1",
    )
    team(
        "task",
        actor="lead",
        iteration="V1",
        id="DEV-12",
        kind="dev",
        scope="防止覆盖源文件",
        assignee="A",
        priority=0,
        criteria="预览前后源文件保持一致",
    )
    claim("A", "DEV-12")
    print("② DEV-11 由 A 主责、B 备份。候选 C1 提测后，A 正在处理 P0 工作 DEV-12。")

    result = check("C1", 21, 19)
    defect = team(
        "bug",
        actor="qa",
        id="BUG-17",
        iteration="V1",
        source="DEV-11",
        target="DEV-11",
        found_in="C1",
        scope="预览少一行",
        criteria=criteria,
        fingerprint="preview-header-count",
        priority=1,
        severity="影响本轮验收",
        observed=result["actual"],
        steps=result["steps"],
        evidence=result["evidence"],
    )
    if result["result"] != "fail" or defect["assignee"] != "B":
        raise RuntimeError("缺陷未按本轮主备和优先级分配给 B")
    print("③ QA 发现 C1 只显示 19 行。P1 缺陷 BUG-17 直接分给备开发 B。")

    claim("B", "BUG-17")
    team("finish", actor="B", id="BUG-17", evidence="修正表头计数并自测")
    team("finish", actor="A", id="DEV-12", evidence="模拟检查通过，未写入源文件")
    team(
        "candidate",
        actor="lead",
        candidate="C2",
        iteration="V1",
        authors=["A", "B"],
        cases=cases,
        revision="demo-build-2",
        location="离线模拟样例 C2",
    )
    team("integrate", actor="lead", id="BUG-17", candidate="C2")
    claim("qa", "BUG-17")
    for rows in (19, 20, 21):
        if check("C2", rows, 20)["result"] != "pass":
            raise RuntimeError("新候选复测失败")
    team("retest", actor="qa", id="BUG-17", candidate="C2", result="pass", evidence=criteria)
    team("signoff", actor="qa", candidate="C2")
    print("④ B 修复，组长集成 C2，原 QA 验证 19、20、21 行样例，关闭缺陷并签署通过。")

    team(
        "accept",
        actor="pm",
        candidate="C2",
        decision="accept",
        evidence="范围和三项边界用例符合需求",
    )
    team(
        "release",
        actor="publisher",
        candidate="C2",
        operation="push",
        repo="csv-demo",
        target="candidate",
        revision="demo-build-2",
        result="stopped",
        reason="没有推送授权",
        evidence="仅本地预检，无远端操作",
    )
    status = team("quality", candidate="C2")
    if (
        status["signoff"]["result"] != "pass"
        or status["open_bugs"]
        or status["acceptance"]["decision"] != "accept"
        or status["releases"][-1]["result"] != "stopped"
    ):
        raise RuntimeError("交付状态与演示预期不一致")
    print("⑤ PM 产品验收通过。发布负责人停在待授权，未推送、未合并、未部署。")


if __name__ == "__main__":
    print("草台班子管理 · 离线演示（全部会话和交付证据均为模拟数据）")
    with tempfile.TemporaryDirectory(prefix="jtm-demo-") as temp:
        demo(Path(temp).resolve())
    print("演示完成。临时数据已清理，未连接 Codex 会话或修改 Hook。")
