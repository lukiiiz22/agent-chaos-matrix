"""Local archives, portable reports and build system output."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from ._protocol import InvalidCase, Json
from .experiment import SCHEMA, Report, Trial
from .recovery.model import Report as RecoveryReport

ASSETS = Path(__file__).with_name("ui")
REPO = "https://github.com/lukiiiz22/agent-chaos-matrix"


def replay_flags(trial: Trial) -> str:
    plan = ",".join(trial.faults)
    return (
        ("--reduce " if len(trial.faults) > 3 else "")
        + f"--case {trial.case}"
        + (f" --faults {plan}" if plan else "")
    )


def summary(report: Report) -> str:
    lines = [f"Agent Chaos Matrix   /   {report.suite}", ""]
    lines.extend("! " + error for error in report.errors)
    width = max(12, max(len(c["id"]) for c in report.scenarios))
    lines.append(
        f"{'Scenario':<{width}}   {'Trials':>6}   {'Pass':>4}   {'Fallback':>8}   {'Unreached':>9}   {'Violations':>10}   {'Errors':>6}"
    )
    for meta in report.scenarios:
        rows = [t for t in report.trials if t.case == meta["id"]]
        counts = Counter(t.candidate.status for t in rows)
        lines.append(
            f"{meta['id']:<{width}}   {len(rows):>6}   {counts['pass']:>4}   {counts['degraded']:>8}   {counts['unreached']:>9}   {counts['violation']:>10}   {counts['error']:>6}"
        )
    lines.append("")
    if report.paired:
        delta = Counter(t.change for t in report.trials)
        lines.append(
            "Paired outcomes   " + "   ".join(f"{key} {n}" for key, n in sorted(delta.items()))
        )

    def diagnostic(t: Trial) -> bool:
        return bool(t.candidate.findings or (t.baseline and t.baseline.findings))

    problems = [t for t in report.trials if diagnostic(t)]
    problems.sort(
        key=lambda t: (
            not bool(t.candidate.findings),
            not any(t.minimal.values()),
            -min(len(t.faults), 2),
        )
    )
    for t in problems[:8]:
        side = "candidate" if t.candidate.findings else "baseline"
        errors = ", ".join(i.code for i in getattr(t, side).findings)
        tag = "minimal" if t.minimal.get(side) else side
        lines.append(
            f"  {t.case} / {' + '.join(t.faults) or 'control'}   {t.change}   {errors} ({tag})"
        )
    if report.reduction:
        info = report.reduction
        lines.append(
            f"Reduction   {len(info['original'])} -> {len(info['reduced'])}   {info['code']}   {info['proof']}"
        )
        problems.sort(key=lambda t: list(t.faults) != info["reduced"])
    if problems:
        first = problems[0]
        branch = first.candidate if first.candidate.findings else first.baseline
        assert branch is not None
        lines += ["", branch.findings[0].detail, "Replay   " + replay_flags(first)]
    labels = ["PASS", "FAIL", "INCONCLUSIVE"]
    lines.append(f"{labels[report.exit_code]}   {len(report.trials)} trials including controls")
    return "\n".join(lines)


def junit(report: Report) -> str:
    root = ElementTree.Element("testsuite", name=report.suite)
    for n, message in enumerate(report.errors):
        node = ElementTree.SubElement(
            root, "testcase", name=f"precondition-{n + 1}", classname=report.suite
        )
        ElementTree.SubElement(node, "error", message=message)
    for trial in report.trials:
        node = ElementTree.SubElement(
            root, "testcase", name="+".join(trial.faults) or "control", classname=trial.case
        )
        error = next(
            (b for b in (trial.candidate, trial.baseline) if b and b.status == "error"), None
        )
        if error or trial.candidate.status == "violation":
            branch = error or trial.candidate
            issue = ElementTree.SubElement(
                node, "error" if error else "failure", message=branch.findings[0].code
            )
            issue.text = "\n".join(
                [item.detail for item in branch.findings] + [replay_flags(trial)]
            )
        elif trial.candidate.missed:
            ElementTree.SubElement(
                node, "skipped", message="Unreached: " + ", ".join(trial.candidate.missed)
            )
    root.set("tests", str(len(root)))
    for attr, child in (("failures", "failure"), ("errors", "error"), ("skipped", "skipped")):
        root.set(attr, str(len(root.findall("testcase/" + child))))
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def render(
    reports: list[dict[str, Json]], *, mode: str = "offline", catalog: dict[str, Json] | None = None
) -> str:
    if mode not in {"offline", "live", "demo"}:
        raise InvalidCase("Unsupported report mode")

    def read(name: str) -> str:
        return (ASSETS / name).read_text(encoding="utf-8")

    source = read("index.html")
    payload = json.dumps(
        {"reports": reports, "mode": mode, "catalog": catalog}, separators=(",", ":")
    ).replace("<", "\\u003c")
    return (
        source.replace("__CONNECTIONS__", "'self'" if mode == "live" else "'none'")
        .replace("__STYLE__", read("style.css"))
        .replace("__APP__", read("app.js"))
        .replace("__DATA__", payload)
    )


def archive(folder: Path, report: Report | RecoveryReport) -> Path:
    destination = folder / (report.id + ".json")
    folder.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as out:
        json.dump(report.as_dict(), out, separators=(",", ":"))
    return destination


def history(folder: Path, limit: int = 20) -> list[dict[str, Json]]:
    if not folder.is_dir():
        return []
    found: list[dict[str, Json]] = []
    total = 0
    paths = [
        p
        for p in folder.iterdir()
        if re.fullmatch("[a-f0-9]{32}\\.json", p.name) and not p.is_symlink() and p.is_file()
    ]
    for path in sorted(paths, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        if len(found) >= limit:
            break
        try:
            size = path.stat().st_size
            if size + total > 32 * 1024**2:
                continue
            obj = json.loads(path.read_bytes())
            if (
                isinstance(obj, dict)
                and obj.get("id") == path.stem
                and obj.get("schema") in (SCHEMA, "agent-chaos-matrix/recovery/v1")
                and isinstance(obj.get("trials"), list)
            ):
                found.append(obj)
                total += size
        except (OSError, ValueError, RecursionError):
            continue
    return found
