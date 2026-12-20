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

    proposal = "让用户快速检查本地 CSV 文件，确认预览行数和表头规则。"
    goal = "CSV 预览器只读显示前 20 行数据，表头不计入行数。"
    criteria = "输入 19、20、21 行时应分别显示 19、20、20 行。预览不得改写源文件。"
    cases = ["rows-19", "rows-20", "rows-21"]
    roles = {
        "pm": "pm",
        "product": "product",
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
    landing = cli(
        root,
        "landing.py",
        "--path",
        str(root / "LANDING.md"),
        "init",
        "--project",
        "CSV 预览器",
        "--goal",
        proposal,
        "--empty",
    )
    print("① 临时项目已登记 PM、产品、开发组长、开发 A 和 B、独立 QA、发布负责人。")

    team("iteration", actor="pm", id="V1", goal=proposal, criteria="待四方评审后确认。")
    team(
        "task",
        actor="pm",
        iteration="V1",
        id="REQ-1",
        kind="product",
        scope="搜集预览需求，澄清表头和总行数的用途",
        assignee="product",
        criteria="区分首屏核对需要与可延后功能，提交 PRD 草案。",
    )
    claim("product", "REQ-1")
    findings = "模拟访谈中，用户首要任务是核对列名与前 20 条数据，另有人希望看到总行数。"
    comparison = "PM 独立测算百行样例，含表头只需读取 21 行即可预览，精确计数需读取 101 行。"
    draft = root / "DRAFT-1.md"
    draft.write_text(
        f"# V1 预览草案 DRAFT-1\n\n{findings}\n\n建议展示前 20 行，并显示文件总行数。\n",
        encoding="utf-8",
    )
    team(
        "prd-submit",
        actor="product",
        iteration="V1",
        revision="DRAFT-1",
        document=str(draft),
        findings=findings,
    )
    team("finish", actor="product", id="REQ-1", evidence=str(draft))
    print("② 产品提交 DRAFT-1。PM 独立比较首屏预览与精确计数的读取成本。")

    for reviewer, feedback in (
        ("lead", "精确统计会增加大文件首屏等待，建议只读预览并延后总数。"),
        ("qa", "需明确表头是否计数、行数不足时的预期，以及源文件是否保持不变。"),
        ("product", "保留列名和完整的 20 条数据，接受暂缓总数，补充边界示例。"),
        ("pm", "优先让用户快速核对首屏，首版不承担完整文件扫描成本。"),
    ):
        team(
            "prd-review",
            actor=reviewer,
            iteration="V1",
            revision="DRAFT-1",
            feedback=feedback,
            **({"comparison": comparison} if reviewer == "pm" else {}),
        )
    decision = "首屏核对价值最高，批准只读预览，暂缓总行数统计。"
    team(
        "prd-decide",
        actor="pm",
        iteration="V1",
        revision="DRAFT-1",
        outcome="approve",
        reason=decision,
    )
    final = root / "PRD-1.md"
    final.write_text(
        f"# V1 预览 PRD-1\n\n{goal}\n\n## 本轮取舍\n\n{decision}\n\n## 验收条件\n\n{criteria}\n",
        encoding="utf-8",
    )
    team(
        "prd-final",
        actor="product",
        iteration="V1",
        revision="DRAFT-1",
        final="PRD-1",
        document=str(final),
        changes="移除精确总行数，补齐表头、行数边界和只读约束。",
        goal=goal,
        criteria=criteria,
    )
    for reviewer, note in (
        ("product", "完整展示前 20 条数据，不展示总行数。"),
        ("lead", "单独读取表头，限制数据行数，不写源文件。"),
        ("qa", "验证 19、20、21 行边界和预览前后文件一致性。"),
    ):
        team("prd-confirm", actor=reviewer, iteration="V1", revision="PRD-1", note=note)
    cli(
        root,
        "landing.py",
        "--path",
        str(root / "LANDING.md"),
        "update",
        "goal",
        "--expected",
        landing["revision"],
        "--text",
        f"{goal}{criteria} 详见 [PRD-1](PRD-1.md)。",
    )
    print("③ 四方评审后，PM 决定暂缓总行数。产品回写 PRD-1，产研测确认同一版后开始拆单。")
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
    team(
        "prd-clarify",
        actor="product",
        iteration="V1",
        revision="PRD-1",
        section="验收条件",
        question="文件包含表头和 20 条数据时，最后一条是否显示？",
        answer="显示。表头单列，不占用 20 条数据的预览额度。",
    )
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
    print(
        "④ 产品向开发澄清表头不计数。DEV-11 由 A 主责、B 备份。C1 提测后，A 在处理 P0 工作 DEV-12。"
    )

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
    print("⑤ QA 发现 C1 只显示 19 行。P1 缺陷 BUG-17 直接分给备开发 B。")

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
    print("⑥ B 修复，组长集成 C2，原 QA 验证 19、20、21 行样例，关闭缺陷并签署通过。")

    team(
        "product-check",
        actor="product",
        candidate="C2",
        prd_revision="PRD-1",
        decision="accept",
        evidence="产品对照 PRD-1 核对首屏、表头、只读与行数边界，未引入总行数统计。",
    )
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
    print("⑦ 产品核对 PRD-1 通过，PM 最终验收。发布停在待授权，未推送、未合并、未部署。")


if __name__ == "__main__":
    print("草台班子管理 · 离线演示（全部会话和交付证据均为模拟数据）")
    with tempfile.TemporaryDirectory(prefix="jtm-demo-") as temp:
        demo(Path(temp).resolve())
    print("演示完成。临时数据已清理，未连接 Codex 会话或修改 Hook。")
