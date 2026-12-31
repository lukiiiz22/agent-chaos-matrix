from workflow import compile_graph


def build(lab):
    return compile_graph(lab, "legacy")


def observe(result):
    return result["status"]
