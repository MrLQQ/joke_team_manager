"""Parse Codex model availability and the official selection guide as data only."""

import re

# Capabilities only. The selection policy handles the cost and team checks.
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
_GUIDE_EFFORTS = {
    "低": "low",
    "中": "medium",
    "高": "high",
    "极高": "xhigh",
    "Low": "low",
    "Medium": "medium",
    "High": "high",
    "Extra high": "xhigh",
    "Max": "max",
    "Ultra": "ultra",
}
_HEADERS = (
    ("您正在处理哪类任务？", "获得更多使用次数", "兼顾用量和质量", "更高的输出质量"),
    ("Task", "Get more usage", "Balanced", "Higher quality outputs"),
)
_TASKS = {
    "edit": ("对现有文件做小幅修改", "Make small edits to existing files"),
    "bug": ("修复范围明确的缺陷", "Fix a well-scoped bug"),
    "debug": ("更新或调试现有软件", "Update or debug existing software"),
    "feature": ("开发应用功能", "Build application features"),
    "migrate": ("迁移应用或服务", "Migrate an app or service"),
    "ui": ("设计页面或界面", "Design a page or interface"),
    "draft": ("改编现有内容", "Adapt existing content"),
    "deliver": ("将原始材料整理成最终成果", "Turn source material into a final output"),
    "complex": ("制作高质量的复杂交付成果", "Create a high-quality, complex deliverable"),
    "organize": ("整理信息并确定工作优先级", "Organize information and prioritize work"),
    "research": ("为决策做调研并核实事实", "Research decisions and verify facts"),
    "controls": ("查找应用界面上的可见控件", "Find visible controls in an app"),
    "gui": ("测试应用或网站", "Test an app or website"),
}


ACTIVITIES = frozenset(_TASKS)


def load_models(raw):
    """Accept an aggregated model/list result or a local Codex model cache."""
    if not isinstance(raw, dict) or raw.get("error") is not None:
        raise ValueError("模型目录无效")
    data = raw.get("result", raw)
    if not isinstance(data, dict) or ("models" in data) == ("data" in data):
        raise ValueError("无法识别模型目录格式")
    cache = "models" in data
    if not cache and data.get("nextCursor") is not None:
        raise ValueError("模型目录仍有下一页，请先合并所有分页")
    entries = data["models" if cache else "data"]
    if not isinstance(entries, list):
        raise ValueError("需要完整模型列表")
    models = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        if cache:
            if item.get("visibility") != "list" or item.get("hidden", False) is not False:
                continue
            name = item.get("slug")
            levels = item.get("supported_reasoning_levels")
            key = "effort"
        else:
            if item.get("hidden") is not False:
                continue
            name = item.get("model", item.get("id"))
            levels = item.get("supportedReasoningEfforts")
            key = "reasoningEffort"
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", name):
            continue
        if not isinstance(levels, list):
            continue
        efforts = {x[key] for x in levels if isinstance(x, dict) and x.get(key) in EFFORTS}
        if name in models and models[name] != efforts:
            raise ValueError("模型目录存在互相冲突的推理档位")
        if efforts:
            models[name] = efforts
    if not models:
        raise ValueError("未找到可见且支持已识别推理档位的模型")
    return models


def _choice(cell):
    # Only normalize structured display names. A recommendation still requires
    # an exact model and effort match in the current Codex catalog.
    model, _, label = cell.partition(" · ")
    if not re.fullmatch(r"GPT-[0-9]+(?:\.[0-9]+)*(?: [A-Za-z][A-Za-z0-9-]*)*", model):
        raise ValueError("选型指南中的型号格式已变化")
    if label not in _GUIDE_EFFORTS:
        raise ValueError("选型指南中的推理档位无法识别")
    return model.lower().replace(" ", "-"), _GUIDE_EFFORTS[label]


def load_guide(markdown):
    """Read all supported rows, ordered by usage, balance, and output quality."""
    if not isinstance(markdown, str):
        raise ValueError("需要官方模型选型指南 Markdown")
    guide = {}
    labels = {}
    divider = False
    fence = None
    for line in markdown.splitlines():
        line = line.strip()
        if fence:
            if line == fence:
                fence = None
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
        if not line.startswith("|") or not line.endswith("|"):
            labels = {}
            continue
        cells = tuple(value.strip() for value in line[1:-1].split("|"))
        if cells in _HEADERS:
            language = _HEADERS.index(cells)
            labels = {names[language]: key for key, names in _TASKS.items()}
            divider = True
            continue
        if not labels:
            continue
        if len(cells) != 4:
            raise ValueError("选型指南必须包含任务及三个选型栏目")
        if divider:
            if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                raise ValueError("选型指南表头分隔行异常")
            divider = False
            continue
        key = labels.get(cells[0])
        if key:
            if key in guide:
                raise ValueError(f"选型指南重复任务行 {key}")
            guide[key] = [_choice(value) for value in cells[1:]]
    if guide.keys() != _TASKS.keys():
        raise ValueError("选型指南缺少任务或栏目已变化，请核对官方文档")
    return guide
