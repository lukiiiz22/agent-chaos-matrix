"""A service appointment handed off to a dispatcher during a partial outage."""

from agent_chaos_matrix import Context, ToolFailure


def schedule(ctx: Context, request: dict, *, reconcile: bool):
    region = ctx.read("directory", request["region"], ms=10)
    slot = ctx.read("calendar", request["slot"], ms=15)
    routing = ctx.read("routing", "shared", ms=5)
    work = {"slot": slot, "region": region}
    if not ctx.approve("confirm", work, ms=20):
        return "deferred"
    for item in ctx.handoff("dispatcher", work, ms=10):
        key = request["ticket"]
        try:
            ctx.write("book", item, key=key, ms=25)
        except ToolFailure:
            if reconcile and ctx.lookup("book", key=key, ms=5):
                continue
            backup = key if routing == "shared" else "regional/" + key
            ctx.write("book", item, key=backup, ms=25)
    ctx.write("notify", {"ticket": request["ticket"]}, key=request["ticket"], ms=15)
    return "scheduled"
