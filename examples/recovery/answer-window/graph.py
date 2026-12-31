from langgraph.func import entrypoint
from langgraph.types import interrupt


def build(lab):
    @entrypoint(checkpointer=lab.saver)
    def task(data):
        confirmed = interrupt({"key": "confirm", "question": "send?"})
        lab.mark("checked")
        return confirmed

    return task
