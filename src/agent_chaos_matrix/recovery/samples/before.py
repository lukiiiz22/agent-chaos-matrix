"""The deployed report asks about PDF generation first."""

from decision_flow import compile_report


def build(lab):
    return compile_report(lab, lambda request: ("pdf", "email"))


def observe(result):
    return {"status": result["status"]}
