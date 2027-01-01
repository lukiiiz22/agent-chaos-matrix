"""Portable result formats. No inputs, source paths, raw keys or tracebacks are exported."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from xml.etree import ElementTree

from .model import Branch, Event, Issue, Json, Report, Run, Trial


def _event(event: Event) -> dict[str, Json]:
    return {k: v for k, v in asdict(event).items() if v is not None}


def _issue(issue: Issue, values: bool) -> dict[str, Json]:
    data: dict[str, Json] = {"code": issue.code, "detail": issue.detail}
    if issue.path:
        # Dict keys in arbitrary results and payloads can themselves be sensitive.
        data["path"] = issue.path if values else "/" + issue.path.split("/")[1]
        if values:
            data.update(expected=issue.expected, actual=issue.actual)
    return data


def _run(run: Run, values: bool, prefix: int = 0) -> dict[str, Json]:
    data = {
        "versions": run.versions,
        "completed": run.completed,
        "events": [_event(e) for e in run.events[prefix:]],
        "writes": [effect["name"] for effect in run.effects],
        "prompts": run.prompts,
    }
    if values:
        data.update(result=run.result, effects=run.effects)
    return data


def _trial(trial: Trial, values: bool) -> dict[str, Json]:
    row: dict[str, Json] = {
        "schedule": list(trial.schedule),
        "attempt": trial.attempt,
        "status": trial.status,
        "snapshot": trial.snapshot,
        "storage": trial.storage,
        "prefix": [_event(e) for e in trial.prefix],
        "error": _issue(trial.error, values) if trial.error else None,
    }
    for key, branch in (("baseline", trial.baseline), ("candidate", trial.candidate)):
        if branch:
            row[key] = _run(branch.run, values, len(trial.prefix)) | {
                "issues": [_issue(e, values) for e in branch.issues],
            }
    return row


def to_dict(report: Report, *, values: bool = False) -> dict[str, Json]:
    return {
        "schema": "agent-chaos-matrix/recovery/v1",
        "id": report.id,
        "created": report.created,
        "exit_code": report.exit_code,
        "values": values,
        "control": _run(report.control, values),
        "issues": [_issue(i, values) for i in report.issues],
        "selected": report.selected,
        "checkpoints": report.checkpoints,
        "redeliver": report.redeliver,
        "depth": report.depth,
        "repeat": report.repeat,
        "trials": [_trial(t, values) for t in report.trials],
    }


def _format_issue(issue: Issue, values: bool) -> str:
    record = _issue(issue, values)
    desc = " ".join(filter(None, [issue.code, record.get("path"), issue.detail]))
    if "expected" in record:
        desc += f" ({json.dumps(issue.expected)} -> {json.dumps(issue.actual)})"
    return desc


def _names(branch: Branch) -> str:
    return ", ".join(e["name"] for e in branch.run.effects) or "(none)"


def replay_flags(trial: Trial, report: Report) -> str:
    # A replay includes every shorter prefix at every requested repetition.
    required = len(trial.schedule) * report.repeat
    return (
        ("--redeliver " if report.redeliver else "")
        + ("--checkpoints " if report.checkpoints else "")
        + (f"--repeat {report.repeat} " if report.repeat > 1 else "")
        + (f"--budget {required} " if required > 64 else "")
        + "--schedule "
        + ",".join(trial.schedule)
    )


def summary(report: Report, *, values: bool = False) -> str:
    counts = Counter(t.status for t in report.trials)
    lines = [
        "Agent Chaos Matrix  /  "
        + ("  ".join(f"{n} {k}" for k, n in counts.items()) or "no comparisons"),
    ]
    for issue in report.issues:
        lines.append("! " + _format_issue(issue, values))
    if report.issues and report.control.cuts:
        lines.append("Observed: " + ", ".join(report.control.cuts))
    for trial in report.trials:
        suffix = f" ({trial.attempt})" if report.repeat > 1 else ""
        if any(e.kind == "redeliver" for e in trial.prefix):
            suffix += " [redelivered]"
        lines.append(f"  {trial.status:<13} " + "  >  ".join(trial.schedule) + suffix)
        if trial.error:
            lines.append("    " + _format_issue(trial.error, values))
        for name, branch in (("base", trial.baseline), ("candidate", trial.candidate)):
            if branch and branch.issues:
                lines.append(
                    "    "
                    + name
                    + ": "
                    + ", ".join(_format_issue(i, values) for i in branch.issues)
                )
    witness = next((t for t in report.trials if t.status == "regression"), None)
    if not witness:
        witness = next((t for t in report.trials if t.status != "match"), None)
    if witness:
        lines.append("")
        if witness.baseline and witness.candidate:
            lines.append("Base writes       " + _names(witness.baseline))
            lines.append("Candidate writes  " + _names(witness.candidate))
        lines.append("Replay flags      " + replay_flags(witness, report))
    lines.append(["PASS", "FAIL", "INCONCLUSIVE"][report.exit_code])
    return "\n".join(lines)


def junit(report: Report) -> str:
    root = ElementTree.Element("testsuite", name="recovery")
    for n, issue in enumerate(report.issues, 1):
        node = ElementTree.SubElement(
            root, "testcase", name=f"precondition-{n}", classname="recovery"
        )
        ElementTree.SubElement(node, "error", message=issue.code).text = _format_issue(issue, False)
    for t in report.trials:
        node = ElementTree.SubElement(
            root, "testcase", name=f"{','.join(t.schedule)} [{t.attempt}]", classname="recovery"
        )
        if t.status in ("match", "repaired"):
            continue
        problems = [i for branch in (t.baseline, t.candidate) if branch for i in branch.issues]
        if t.error:
            problems.append(t.error)
        error = ElementTree.SubElement(
            node, "error" if t.status == "inconclusive" else "failure", message=t.status
        )
        error.text = "\n".join(
            [_format_issue(i, False) for i in problems] + [replay_flags(t, report)]
        )
    root.set("tests", str(len(root)))
    root.set("failures", str(len(root.findall("testcase/failure"))))
    root.set("errors", str(len(root.findall("testcase/error"))))
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def html_report(report: Report, *, values: bool = False) -> str:
    from ..output import render

    return render([to_dict(report, values=values)])
