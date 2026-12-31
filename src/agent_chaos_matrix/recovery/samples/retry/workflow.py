"""A report slot is reserved, then a publication is queued. Both writes are simulated."""

from typing import TypedDict

from langgraph.graph import START, StateGraph

from agent_chaos_matrix.recovery import Lab


class State(TypedDict, total=False):
    report: str
    route: str
    status: str


def compile_graph(lab: Lab, policy: str):
    def reserve(state: State):
        name = state["report"]
        if lab.lookup("reserve", key=name):
            return {"route": "recovery"}
        lab.effect("reserve", {"report": name}, key=name)
        return {"route": "normal"}

    def publish(state: State):
        name = state["report"]
        key = f"{state['route']}/{name}"
        # The old recovery path used a distinct key. An in-flight publication
        # might already exist under that key when the deployment changes.
        if policy == "simplified" or (
            policy == "compatible" and not lab.lookup("publish", key=key)
        ):
            key = f"normal/{name}"
        lab.effect("publish", {"report": name}, key=key)
        return {"status": "queued"}

    graph = StateGraph(State)
    graph.add_node(reserve)
    graph.add_node(publish)
    graph.add_edge(START, "reserve")
    graph.add_edge("reserve", "publish")
    return graph.compile(checkpointer=lab.saver)
