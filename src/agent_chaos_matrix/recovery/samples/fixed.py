"""Respect the decision order active when the request was created."""

from decision_flow import compile_report


def build(lab):
    def order(request):
        if request.get("flow_version", 1) == 1:
            return ("pdf", "email")
        return ("email", "pdf")

    return compile_report(lab, order)


def observe(result):
    return {"status": result["status"]}
