"""A nested review prepares a preview while a human decides whether to release it."""

from typing import TypedDict

from langgraph.graph import START, StateGraph

from agent_chaos_matrix.recovery import Lab


class Review(TypedDict, total=False):
    document: str
    preview: str
    release: bool


def build(lab: Lab):
    def preview(data: Review):
        # Count actual executions even when the returned value stays the same.
        lab.effect("preview", {"document": data["document"]})
        return {"preview": "ready"}

    def approve(data: Review):
        return {"release": lab.ask("release")}

    review = StateGraph(Review)
    for node in (preview, approve):
        review.add_node(node)
        review.add_edge(START, node.__name__)

    parent = StateGraph(Review)
    parent.add_node("review", review.compile())
    parent.add_edge(START, "review")
    return parent.compile(checkpointer=lab.saver)
