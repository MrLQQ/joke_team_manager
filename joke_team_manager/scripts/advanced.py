"""Evaluate exceptional reasoning modes against estimated cost and live team coverage."""

import json
from pathlib import PurePosixPath

from store import DEV, QA, field, need, row

MODES = ("max", "ultra")
FIELDS = {"costs", "max_reason", "xhigh_failures", "parallel"}
COST_ITEMS = {"execution", "retries", "rework", "verification", "coordination", "switching"}
MAX_REASONS = {
    "hard": "极难的单一问题",
    "decision": "可能造成大面积返工的重大决策",
    "constraints": "复杂约束下的方案冲突",
    "irreversible": "难以恢复的数据变更或兼容性判断",
}


def validate(profile):
    """Estimates use one relative scale, not invented model prices or token multipliers."""
    costs = profile.get("costs", {})
    need(isinstance(costs, dict) and costs.keys() <= {"base", *MODES}, "无法识别的成本选项")
    need(not costs or "base" in costs, "请提供常规方案的整单成本 base")
    for name, items in costs.items():
        need(isinstance(items, dict) and items.keys() == COST_ITEMS, f"{name} 需要六项成本估计")
        need(
            all(type(n) is int and n >= 0 for n in items.values()) and items["execution"] > 0,
            "成本应用同一尺度的非负整数，执行成本必须为正",
        )
    if "max_reason" in profile:
        need(field(profile, "max_reason") in MAX_REASONS, "未知的单点深度推理原因")
    attempts = profile.get("xhigh_failures", [])
    need(
        isinstance(attempts, list) and all(isinstance(s, str) and s.strip() for s in attempts),
        "XHigh 有效失败需分别提供证据索引",
    )
    if "parallel" in profile:
        spec = profile["parallel"]
        need(
            isinstance(spec, dict)
            and spec.keys()
            <= {"depth", "independent", "conflict_free", "team_review", "benefit", "parts"},
            "请核对并行评估字段",
        )
        parts = spec.get("parts", [])
        need(isinstance(parts, list), "parts 需为子任务数组")
        for part in parts:
            need(
                isinstance(part, dict) and part.keys() <= {"scope", "mode", "paths", "resource"},
                "请核对子任务字段",
            )
            field(part, "scope")
            need(
                part.get("mode") in ("read", "test", "write"),
                "临时工作仅限读取、测试或限定范围写入",
            )
            if "resource" in part:
                field(part, "resource")
            paths(part)


def paths(item):
    result = []
    raw = item.get("paths", [])
    need(isinstance(raw, list), "paths 需为项目相对路径数组")
    for name in raw:
        need(
            isinstance(name, str) and name.strip() and "\\" not in name, "文件边界需为项目相对路径"
        )
        path = PurePosixPath(name.strip().casefold())
        need(
            path.parts
            and not path.is_absolute()
            and not path.parts[0].endswith(":")
            and not path.parts[0].startswith("~")
            and ".." not in path.parts
            and not any(c in name for c in "*?[]"),
            "禁止含混或越界路径",
        )
        result.append(path)
    return result


def overlaps(left, right):
    return any(a == b or a in b.parents or b in a.parents for a in left for b in right)


def normalize(value):
    return " ".join(value.casefold().split())


def coverage(db, task, profile, assessment):
    """Return a veto reason. Missing evidence cannot authorize parallelism."""
    spec = profile.get("parallel", {})
    if (
        task is None
        or not task["assignee"]
        or task["status"] not in ("running", "queued", "retest")
    ):
        return "Ultra 需要可核对负责人和阶段的在岗工单"
    if type(spec.get("depth")) is not int or spec["depth"] != 0:
        return "仅顶层负责人可以申请 Ultra，禁止嵌套"
    parts = spec.get("parts", [])
    if (
        len(parts) < 2
        or spec.get("independent") is not True
        or spec.get("conflict_free") is not True
    ):
        return "需要至少两个独立、无冲突的工作项"
    if not all(
        isinstance(spec.get(k), str) and spec[k].strip() for k in ("team_review", "benefit")
    ):
        return "缺少正式团队覆盖核对或并行收益依据"
    parent = json.loads(task["details"])
    try:
        declared = paths(parent)
    except ValueError:
        return "需先核实本单文件边界"
    shared = parent.get("resource")
    scopes, resources, boundaries = set(), set(), []
    for part in parts:
        scope = normalize(part["scope"])
        if scope in scopes:
            return "子任务范围重复"
        scopes.add(scope)
        resource = part.get("resource")
        if part["mode"] == "test" and not resource:
            if profile["activity"].strip() == "gui" and not shared:
                return "界面测试须核实独立的运行资源"
            resource = shared
        if resource:
            if not isinstance(resource, str):
                return "需先核实本单资源"
            key = normalize(resource)
            if key in resources:
                return "多个子任务争用同一资源"
            resources.add(key)
        files = paths(part)
        write = part["mode"] == "write"
        if write and (
            not files or task["kind"] == "release" or profile["activity"].strip() == "migrate"
        ):
            return "写入必须限定独立文件范围，发布和迁移只允许辅助核查"
        if (
            write
            and declared
            and any(not any(p == root or root in p.parents for root in declared) for p in files)
        ):
            return "子任务写入超出本单文件边界"
        if any(
            (write or other_write) and overlaps(files, other) for other, other_write in boundaries
        ):
            return "子任务写入路径有交集"
        boundaries.append((files, write))

    scopes.add(normalize(task["scope"]))
    if isinstance(shared, str):
        resources.add(normalize(shared))
    all_paths = declared + [p for files, _ in boundaries for p in files]
    for other in db.execute(
        """SELECT * FROM tasks WHERE id!=? AND status!='cancelled'
                               AND (status!='done' OR iteration=?)""",
        (task["id"], task["iteration"]),
    ):
        if other["status"] == "done":
            if (
                dict(other).get("prd_revision") == dict(task).get("prd_revision")
                and normalize(other["scope"]) in scopes
            ):
                return f"先核对并复用同版工单 {other['id']} 的成果"
            continue
        details = json.loads(other["details"])
        if details.get("parent") == task["id"] or normalize(other["scope"]) in scopes:
            return f"正式工单 {other['id']} 已有相关分工"
        saved = assessment(db, other) or {}
        for item in [details, *saved.get("parallel", {}).get("parts", [])]:
            resource = item.get("resource")
            if normalize(item.get("scope", other["scope"])) in scopes or (
                isinstance(resource, str) and normalize(resource) in resources
            ):
                return f"与工单 {other['id']} 的范围或资源重复"
            if all_paths and item.get("paths"):
                try:
                    if overlaps(all_paths, paths(item)):
                        return f"与工单 {other['id']} 的文件范围重叠"
                except ValueError:
                    return f"需先核实工单 {other['id']} 的文件边界"

    owner = row(db, "SELECT role,status FROM members WHERE id=?", task["assignee"])
    if not owner or owner["status"] != "active":
        return "负责人未在岗"
    role = owner["role"]
    peers = DEV if role in DEV else QA if role in QA else {role}
    for peer in db.execute(
        """SELECT id,role FROM members m WHERE status='active' AND id!=?
                        AND NOT EXISTS(SELECT 1 FROM tasks WHERE assignee=m.id AND status IN ('running','triage'))
                        AND NOT EXISTS(SELECT 1 FROM ready WHERE assignee=m.id)
                        AND NOT EXISTS(SELECT 1 FROM transfers WHERE to_id=m.id)
                        ORDER BY id""",
        (task["assignee"],),
    ):
        if peer["role"] in peers:
            return f"先核对空闲正式成员 {peer['id']} 能否接手独立工作"
    return None


def consider(result, models, model, profile, db, task, assessment):
    """Choose the least costly eligible option. Ties favor base, then Max."""
    costs = profile.get("costs")
    reasons = result["reasons"]
    if not costs:
        if FIELDS.intersection(profile):
            reasons.append("缺少整单成本对照，保留常规选型")
        return
    totals = {name: sum(items.values()) for name, items in costs.items()}
    result["estimated_costs"] = totals
    if result["level"] not in ("complex", "critical"):
        reasons.append("常规工作不自动使用 Max 或 Ultra")
        return
    best = "base"
    for mode in MODES:
        if mode not in totals:
            continue
        if mode not in models.get(model, ()):
            reasons.append(f"{model} 当前不支持 {mode}")
            continue
        if totals[mode] >= totals[best]:
            reasons.append(f"{mode} 的整单预计成本没有优势")
            continue
        if mode == "max":
            refs = {normalize(s) for s in profile.get("xhigh_failures", [])}
            reason = MAX_REASONS.get(profile.get("max_reason", "").strip())
            if not reason and len(refs) < 2:
                reasons.append("Max 缺少高难度依据或两轮独立的 XHigh 失败证据")
                continue
            basis = reason or "已有两轮 XHigh 有效失败证据"
        else:
            veto = coverage(db, task, profile, assessment)
            if veto:
                reasons.append(veto)
                continue
            basis = "已核对并行边界与正式团队覆盖"
        best = mode
        chosen_reason = basis
    if best != "base":
        result["tool_args"] = {"model": model, "thinking": best}
        reasons.append(f"{chosen_reason}，{best} 整单估计 {totals[best]}，常规 {totals['base']}")
