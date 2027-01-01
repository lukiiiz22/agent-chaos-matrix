"""Record the actual experiments backing the static workbench."""

import argparse
import sys
from pathlib import Path

from verify_history import verified_rollback

from agent_chaos_matrix import Suite, evaluate
from agent_chaos_matrix.cli import SAMPLE
from agent_chaos_matrix.output import render
from agent_chaos_matrix.recovery import Case, check
from agent_chaos_matrix.recovery.cli import SAMPLES as RECOVERY

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def release_suite() -> dict:
    suite = Suite.load(SAMPLE / "suite.json")
    report = evaluate(suite, SAMPLE / "candidate.py", baseline=SAMPLE / "baseline.py", jobs=3)
    assert report.ok and len(report.trials) == 37, report.summary()
    assert sum(t.change == "fixed" for t in report.trials) == 9
    assert sum(t.change == "partial" for t in report.trials) == 12
    print("Release check: 37 paired trials")
    return report.as_dict()


def reduce_incident() -> dict:
    path = EXAMPLES / "dispatch"
    suite = Suite.load(path / "suite.json")
    ids = tuple(f.id for f in suite.scenarios[0].faults)
    report = evaluate(
        suite,
        path / "candidate.py",
        baseline=path / "baseline.py",
        scenario="appointment",
        faults=ids,
        reduce=True,
    )
    assert report.ok, report.summary()
    proof = report.reduction
    assert proof and proof["proof"] == "all-subsets"
    assert proof["reduced"] == ["old-policy", "lost-reply"] and proof["code"] == "extra-write"
    print(f"Reduction: {proof['checks']} sets checked")
    return report.as_dict()


def integration(python: str) -> dict:
    path = EXAMPLES / "mcp"
    report = evaluate(
        Suite.load(path / "suite.json"),
        path / "candidate.py",
        baseline=path / "baseline.py",
        candidate_python=python,
        baseline_python=python,
        jobs=2,
        timeout=60,
    )
    assert report.ok and [t.change for t in report.trials] == [
        "unchanged",
        "fixed",
        "unchanged",
        "fixed",
    ], report.summary()
    print("MCP: 4 paired trials")
    return report.as_dict()


def recovery(fixed: bool) -> dict:
    folder = RECOVERY / "retry"
    report = check(
        folder / "before.py",
        folder / ("fixed.py" if fixed else "after.py"),
        Case.load(folder / "case.json"),
        depth=2,
        jobs=4,
        timeout=60,
    )
    assert len(report.trials) == 13 and report.exit_code == int(not fixed), report.summary()
    assert [t.schedule for t in report.trials if t.status == "regression"] == (
        [] if fixed else [("commit:reserve#1", "commit:publish#1")]
    )
    print("Recovery: 13 schedules", "fixed" if fixed else "original change")
    return report.as_dict(values=True) | {
        "label": "Retry after a crash · " + ("Fixed" if fixed else "Changed")
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mcp-python", default=sys.executable)
    options = parser.parse_args()
    reports = [
        release_suite(),
        reduce_incident(),
        integration(options.mcp_python),
        recovery(False),
        recovery(True),
        verified_rollback().as_dict(values=True)
        | {
            "example": "langgraph-rollback",
            "label": "LangGraph rollback · 1.2.16 to 1.2.15",
        },
    ]
    meta = """<meta property="og:title" content="Agent Chaos Matrix">
<meta property="og:description" content="Reproduce the smallest fault combination that breaks an AI agent. Explore four workflows and real checkpoint recovery.">
<meta property="og:type" content="website">
<meta property="og:url" content="https://lukiiiz22.github.io/agent-chaos-matrix/">
<meta property="og:image" content="https://lukiiiz22.github.io/agent-chaos-matrix/matrix.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image:alt" content="A matrix isolates the two faults causing an agent to ship twice.">
"""
    (ROOT / "docs" / "index.html").write_text(
        render(reports, mode="demo").replace("</head>", meta + "</head>"), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
