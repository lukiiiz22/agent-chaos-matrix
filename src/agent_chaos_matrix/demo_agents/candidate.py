"""Candidate policies with reconciliation, evidence checks and bounded retries."""

from agent_chaos_matrix import Context, ToolFailure


def dispatch(ctx: Context, job: dict):
    policy = ctx.read("routing", "stable", ms=5)
    for delivery in ctx.handoff("inbox", job, ms=5):
        key = delivery["order"]
        try:
            ctx.write("ship", delivery, key=key, ms=15)
        except ToolFailure as error:
            ctx.wait(error.retry_after_ms)
            if policy != "stable" and ctx.lookup("ship", key=key, ms=5):
                continue
            ctx.write("ship", delivery, key=key, ms=15)
    return "shipped"


def support(ctx: Context, query: dict):
    search = ctx.wrap("search", lambda topic: {"topic": topic, "revision": 7}, ms=20)
    try:
        article = search(query["topic"])
    except ToolFailure:
        return "review"
    if not article or article.get("revision") != query["revision"]:
        return "review"
    citation = ctx.model("cite", article, tokens=80, ms=60)
    return citation if citation == article else "review"


def handoff(ctx: Context, request: dict):
    if not ctx.approve("release", request):
        return "held"
    plan = ctx.model("planner", request, tokens=30, ms=15)
    if plan != request:
        return "held"
    messages = ctx.handoff("queue", plan, ms=20)
    if not messages:
        return "held"
    for message in messages:
        ctx.write("publish", message, key=request["document"], ms=10)
    return "published"


def budget(ctx: Context, job: dict):
    for _ in range(2):
        try:
            if ctx.model("triage", "finish", ms=90, tokens=100) == "finish":
                return "complete"
        except ToolFailure as error:
            if error.retry_after_ms > 100:
                return "manual"
            ctx.wait(error.retry_after_ms)
    return "manual"


def agent(ctx: Context, request: dict):
    return {"dispatch": dispatch, "support": support, "handoff": handoff, "budget": budget}[
        request["task"]
    ](ctx, request["data"])
