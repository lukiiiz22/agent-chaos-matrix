"""A seemingly harmless change to the order of the questions."""

from decision_flow import compile_report


def build(lab):
    return compile_report(lab, lambda request: ("email", "pdf"))


def observe(result):
    return {"status": result["status"]}
