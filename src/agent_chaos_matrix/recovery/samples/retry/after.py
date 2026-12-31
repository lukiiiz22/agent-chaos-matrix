from workflow import compile_graph


def build(lab):
    return compile_graph(lab, "simplified")


def observe(result):
    return result["status"]
