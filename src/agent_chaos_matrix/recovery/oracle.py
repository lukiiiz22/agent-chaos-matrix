"""Compare business consequences separately from the transport-level trace."""

from __future__ import annotations

from typing import Any

from .model import Branch, Case, Issue, Json, Run

_ABSENT = object()


def _pointer(key: str) -> str:
    return "/" + key.replace("~", "~0").replace("/", "~1")


def _different(expected: Json, actual: Json, path: str) -> tuple[str, Any, Any] | None:
    if type(expected) is not type(actual):
        return path, expected, actual
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if diff := _different(
                expected.get(key, _ABSENT), actual.get(key, _ABSENT), path + _pointer(key)
            ):
                return diff
    elif isinstance(expected, list):
        for index, (left, right) in enumerate(zip(expected, actual, strict=False)):
            if diff := _different(left, right, f"{path}/{index}"):
                return diff
        if len(expected) != len(actual):
            pos = min(len(expected), len(actual))
            return (
                f"{path}/{pos}",
                expected[pos] if pos < len(expected) else _ABSENT,
                actual[pos] if pos < len(actual) else _ABSENT,
            )
    elif expected != actual:
        return path, expected, actual
    return None


def mismatch(code: str, field: str, expected: Json, actual: Json) -> Issue | None:
    diff = _different(expected, actual, "/" + field)
    if not diff:
        return None
    path, left, right = diff
    detail = "unexpected" if left is _ABSENT else "missing" if right is _ABSENT else "changed"
    return Issue(
        code, detail, path, None if left is _ABSENT else left, None if right is _ABSENT else right
    )


def journal(run: Run) -> list[str]:
    """Compare ordering of questions, first decision use and visible writes.

    Replaying a node can consume a cached decision again without asking again.
    Keep only the first consumption per decision label in this comparison.
    """
    seen: set[str] = set()
    events = []
    for event in run.events:
        if event.kind == "bind":
            if event.name in seen:
                continue
            seen.add(event.name)
        elif event.kind not in ("ask", "commit"):
            continue
        events.append(f"{event.kind}:{event.name}")
    return events


def check_run(run: Run, expected: dict[str, Json]) -> list[Issue]:
    issues: list[Issue] = []
    for event in run.events:
        if event.kind == "bind" and event.source != event.name:
            issues.append(Issue("answer-rebound", f"{event.source} -> {event.name}"))
            break
    if run.error:
        issues.append(run.error)
    elif not run.completed:
        issues.append(Issue("incomplete"))
    if "prompts" in expected and (
        problem := mismatch("prompt-drift", "prompts", expected["prompts"], run.prompts)
    ):
        issues.append(problem)
    if "effects" in expected:
        writes = expected["effects"]
        code = (
            "extra-write"
            if len(run.effects) > len(writes)
            else "missing-write"
            if len(run.effects) < len(writes)
            else "write-drift"
        )
        if problem := mismatch(code, "effects", writes, run.effects):
            issues.append(problem)
    if (
        not issues
        and "journal" in expected
        and (problem := mismatch("interaction-order", "journal", expected["journal"], journal(run)))
    ):
        issues.append(problem)
    if (
        run.completed
        and "result" in expected
        and (problem := mismatch("result-drift", "result", expected["result"], run.result))
    ):
        issues.append(problem)
    return issues


def evidence(run: Run) -> dict[str, Json]:
    return {
        "result": run.result,
        "effects": run.effects,
        "prompts": run.prompts,
        "journal": journal(run),
    }


def judge(control: Run, baseline: Run, candidate: Run) -> tuple[str, Branch, Branch]:
    expected = evidence(control)
    old = Branch(baseline, check_run(baseline, expected))
    new = Branch(candidate, check_run(candidate, expected))
    if any(
        problem.code
        in {
            "worker-failure",
            "timeout",
            "protocol",
            "bad-fixture",
            "incomplete",
            "limit",
            "source-changed",
        }
        for b in (old, new)
        for problem in b.issues
    ):
        status = "inconclusive"
    elif old.issues:
        status = "both-fail" if new.issues else "repaired"
    else:
        status = "regression" if new.issues else "match"
    return status, old, new


def control_issues(run: Run, case: Case) -> list[Issue]:
    return check_run(run, case.expect)
