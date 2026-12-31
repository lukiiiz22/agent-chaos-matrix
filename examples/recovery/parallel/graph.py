"""A pair of concurrent editorial decisions, answered one at a time."""

from typing import TypedDict

from langgraph.graph import START, StateGraph

from agent_chaos_matrix.recovery import Lab


class Release(TypedDict, total=False):
    draft: str
    editorial: bool
    legal: bool


async def build(lab: Lab):
    async def legal(state: Release):
        choice = lab.ask("legal")
        lab.effect("voted", {"team": "legal", "approved": choice}, key=state["draft"] + "/legal")
        return {"legal": choice}

    async def editorial(state: Release):
        choice = lab.ask("editorial")
        lab.effect(
            "voted", {"team": "editorial", "approved": choice}, key=state["draft"] + "/editorial"
        )
        return {"editorial": choice}

    graph = StateGraph(Release)
    graph.add_node(legal)
    graph.add_node(editorial)
    graph.add_edge(START, "legal")
    graph.add_edge(START, "editorial")
    return graph.compile(checkpointer=lab.saver)
