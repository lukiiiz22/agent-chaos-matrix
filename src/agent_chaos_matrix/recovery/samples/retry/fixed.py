from workflow import compile_graph


def build(lab):
    return compile_graph(lab, "compatible")


def observe(result):
    return result["status"]
