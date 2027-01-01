"""Check a fixed upstream regression using two temporary Python environments.

Run from the repository root with: uv run --locked python scripts/verify_history.py
Downloads public wheels via uv. No servers, live requests by fixtures or model calls.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_chaos_matrix.recovery import Case, Report, check

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "recovery" / "subgraph"


def environment(folder: Path, langgraph: str) -> tuple[Path, set[str]]:
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run(["uv", "venv", "--quiet", "--python", sys.executable, folder], check=True)
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--quiet",
            "--python",
            python,
            "--only-binary",
            ":all:",
            f"langgraph=={langgraph}",
            "langgraph-checkpoint-sqlite==3.1.0",
        ],
        check=True,
    )
    frozen = subprocess.check_output(
        ["uv", "pip", "freeze", "--quiet", "--python", python], text=True
    )
    return python, set(frozen.splitlines())


def verified_rollback() -> Report:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source, base = environment(root / "source", "1.2.16")
        rollback, old = environment(root / "rollback", "1.2.15")
        difference = base ^ old
        if difference != {"langgraph==1.2.16", "langgraph==1.2.15"}:
            raise RuntimeError("The two environments differ beyond LangGraph")
        report = check(
            EXAMPLE / "graph.py",
            EXAMPLE / "graph.py",
            Case.load(EXAMPLE / "case.json"),
            base_python=source,
            candidate_python=rollback,
            cuts=["ask:release#1"],
            repeat=3,
        )

        if report.exit_code != 1 or len(report.trials) != 3:
            raise RuntimeError("Historical behavior changed or the run was inconclusive")
        if len({t.snapshot for t in report.trials if t.snapshot}) != 3:
            raise RuntimeError("Expected an independent snapshot for each attempt")
        for index, trial in enumerate(report.trials, start=1):
            if not trial.baseline or not trial.candidate:
                raise RuntimeError("Missing recovery evidence")
            if (
                trial.attempt != index
                or trial.schedule != ("ask:release#1",)
                or trial.baseline.run.versions.get("langgraph") != "1.2.16"
                or trial.candidate.run.versions.get("langgraph") != "1.2.15"
                or [x.code for x in trial.candidate.issues] != ["extra-write"]
                or trial.baseline.issues
                or trial.baseline.run.result != trial.candidate.run.result
                or trial.candidate.run.effects != trial.baseline.run.effects * 2
            ):
                raise RuntimeError("Unexpected outcome for the nested approval")
        return report


def main() -> None:
    report = verified_rollback()
    print(report.summary())
    destination = ROOT / "reports" / "rollback"
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "index.html").write_text(report.html(values=True), encoding="utf-8")
    (destination / "result.json").write_text(
        json.dumps(report.as_dict(values=True), indent=2) + "\n", encoding="utf-8"
    )
    print("Confirmed three paired rollbacks. See reports/rollback/index.html.")


if __name__ == "__main__":
    main()
