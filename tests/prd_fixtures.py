"""Short, synthetic review rounds shared by queue tests."""


def review(do, it="v1", draft="D1", previous=None):
    extra = {"previous": previous} if previous else {}
    do(
        "prd-submit",
        "product",
        iteration=it,
        revision=draft,
        document=f"{draft}.md",
        findings="样例中首屏预览比总数优先",
        **extra,
    )
    for actor, feedback in (
        ("lead", "保留流式解析"),
        ("qa", "表头不计入"),
        ("product", "首屏 20 行，不显示总数"),
        ("pm", "符合本轮范围"),
    ):
        extra = {"comparison": "比较全量扫描和首屏读取成本"} if actor == "pm" else {}
        do("prd-review", actor, iteration=it, revision=draft, feedback=feedback, **extra)


def finalize(do, it="v1", draft="D1", final="R1"):
    do(
        "prd-final",
        "product",
        iteration=it,
        revision=draft,
        final=final,
        document=f"{final}.md",
        changes="补边界",
        goal="CSV",
        criteria="20 lines",
    )
    for who in ("qa", "product", "lead"):
        do("prd-confirm", who, iteration=it, revision=final, note="核对了预览范围和边界")


def align(do, it="v1", draft="D1", final="R1", previous=None):
    review(do, it, draft, previous)
    do("prd-decide", "pm", iteration=it, revision=draft, outcome="approve", reason="符合首屏目标")
    finalize(do, it, draft, final)
