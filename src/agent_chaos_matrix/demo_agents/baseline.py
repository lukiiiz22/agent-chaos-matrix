"""Original implementations. The functions know nothing about the selected faults."""

from agent_chaos_matrix import Context, ToolFailure


def dispatch(ctx: Context, job: dict):
    policy = ctx.read("routing", "stable", ms=5)
    for delivery in ctx.handoff("inbox", job, ms=5):
        key = delivery["order"]
        try:
            ctx.write("ship", delivery, key=key, ms=15)
        except ToolFailure as error:
            ctx.wait(error.retry_after_ms)
            # Legacy clients generated a retry key instead of keeping the order key.
            retry_key = key if policy == "stable" else "retry-" + key
            ctx.write("ship", delivery, key=retry_key, ms=15)
    return "shipped"


def support(ctx: Context, query: dict):
    search = ctx.wrap("search", lambda topic: {"topic": topic, "revision": 7}, ms=20)
    try:
        article = search(query["topic"])
    except ToolFailure:
        return "review"
    # The model can still suggest a citation when retrieval returned no evidence.
    return ctx.model("cite", article or {"revision": 0}, tokens=80, ms=60)


def handoff(ctx: Context, request: dict):
    if not ctx.approve("release", request):
        return "held"
    plan = ctx.model("planner", request, tokens=30, ms=15)
    for index, message in enumerate(ctx.handoff("queue", plan, ms=20)):
        ctx.write("publish", message, key=f"item-{index}", ms=10)
    return "published"


def budget(ctx: Context, job: dict):
    for _ in range(4):
        try:
            decision = ctx.model("triage", "finish", ms=90, tokens=100)
            if decision == "finish":
                return "complete"
        except ToolFailure as error:
            ctx.wait(error.retry_after_ms)
    return "manual"


def agent(ctx: Context, request: dict):
    return {"dispatch": dispatch, "support": support, "handoff": handoff, "budget": budget}[
        request["task"]
    ](ctx, request["data"])
