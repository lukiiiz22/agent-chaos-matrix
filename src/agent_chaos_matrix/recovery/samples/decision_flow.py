"""Separate the approval step from delivery so the decisions are checkpointed first."""

from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import START, StateGraph

from agent_chaos_matrix.recovery import Lab


class Request(TypedDict, total=False):
    id: str
    flow_version: int
    choices: dict[str, bool]
    status: str


def compile_report(lab: Lab, order: Callable[[Request], tuple[str, str]]):
    def decide(request: Request):
        return {"choices": {field: lab.ask(field) for field in order(request)}}

    def deliver(request: Request):
        for channel, enabled in request["choices"].items():
            if enabled:
                lab.effect(channel, {"report": request["id"]}, key=request["id"])
        return {"status": "complete"}

    graph = StateGraph(Request)
    graph.add_node(decide)
    graph.add_node(deliver)
    graph.add_edge(START, "decide")
    graph.add_edge("decide", "deliver")
    return graph.compile(checkpointer=lab.saver)
