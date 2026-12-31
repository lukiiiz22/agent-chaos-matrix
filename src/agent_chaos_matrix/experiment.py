"""Paired, bounded exploration of combinations and their counterfactual subsets."""

from __future__ import annotations

import itertools
import math
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ._isolation import Program, Workers, launch, program_for
from ._protocol import InvalidCase, Json
from .reduction import minimize
from .service import Finding, Observation, Service
from .spec import Fault, Scenario, Suite, integer

ENTRY = Path(__file__).with_name("_worker.py")
SCHEMA = "agent-chaos-matrix/v1"
Progress = Callable[[dict[str, Json]], None]


class Cancellation:
    """A single-use cancellation handle for a UI or programmatic caller."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cancelled = False
        self.workers: Workers | None = None

    def cancel(self) -> None:
        with self.lock:
            self.cancelled = True
            current = self.workers
        if current is not None:
            current.stop()

    def attach(self, workers: Workers) -> None:
        with self.lock:
            if self.cancelled:
                raise CancelledError
            if self.workers:
                raise InvalidCase("Use a separate cancellation handle per experiment")
            self.workers = workers


@dataclass
class Trial:
    case: str
    faults: tuple[str, ...]
    candidate: Observation
    baseline: Observation | None
    attempts: int
    minimal: dict[str, bool] = field(default_factory=dict)

    @property
    def change(self) -> str:
        if not self.baseline:
            return "single"
        a, b = self.baseline, self.candidate
        if "error" in (a.status, b.status):
            return "inconclusive"
        if a.missed or b.missed:
            return "partial"
        if a.status == "violation":
            return "persistent" if b.status == "violation" else "fixed"
        if b.status == "violation":
            return "regressed"
        if a.status != b.status:
            return "degraded" if b.status == "degraded" else "restored"
        return "unchanged"

    def export(self) -> dict[str, Json]:
        return {
            "case": self.case,
            "faults": list(self.faults),
            "candidate": self.candidate.export(),
            "baseline": self.baseline.export() if self.baseline else None,
            "change": self.change,
            "attempts": self.attempts,
            "minimal": self.minimal,
        }


@dataclass
class Report:
    suite: str
    scenarios: list[dict[str, Json]]
    depth: int
    repeat: int
    paired: bool
    trials: list[Trial] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reduction: dict[str, Json] | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    @property
    def exit_code(self) -> int:
        if (
            self.errors
            or not self.trials
            or any(
                "error" in {t.candidate.status, t.baseline and t.baseline.status}
                for t in self.trials
            )
        ):
            return 2
        return int(any(t.candidate.status == "violation" for t in self.trials))

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def as_dict(self) -> dict[str, Json]:
        return dict(
            schema=SCHEMA,
            id=self.id,
            created=self.created,
            suite=self.suite,
            scenarios=self.scenarios,
            depth=self.depth,
            repeat=self.repeat,
            paired=self.paired,
            errors=self.errors,
            reduction=self.reduction,
            exit_code=self.exit_code,
            trials=[t.export() for t in self.trials],
        )

    def summary(self) -> str:
        from .output import summary

        return summary(self)

    def html(self) -> str:
        from .output import render

        return render([self.as_dict()])


@dataclass(frozen=True)
class _Plan:
    scenario: Scenario
    faults: tuple[Fault, ...]

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(f.id for f in self.faults)


def _subsets(items: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    for size in range(len(items)):
        yield from itertools.combinations(items, size)


def _attribute(report: Report) -> None:
    """Mark a witness only if every proper subset was actually exercised and safe."""
    table = {(t.case, t.faults): t for t in report.trials}
    for row in report.trials:
        for side in ("baseline", "candidate"):
            obs: Observation | None = getattr(row, side)
            if not obs:
                continue
            if 2 ** len(row.faults) > len(table):
                row.minimal[side] = False
                continue
            smaller = [table.get((row.case, subset)) for subset in _subsets(row.faults)]
            row.minimal[side] = bool(
                row.faults
                and obs.status == "violation"
                and not obs.missed
                and all(
                    sub
                    and (other := getattr(sub, side))
                    and other.status in ("pass", "degraded")
                    and not other.missed
                    for sub in smaller
                )
            )


def _plan(
    suite: Suite,
    scenario: str | None,
    faults: tuple[str, ...],
    depth: int,
    repeat: int,
    budget: int,
    paired: bool,
    reduce: bool = False,
) -> tuple[Report, list[_Plan], list[_Plan]]:
    if reduce and (not scenario or not faults):
        raise InvalidCase("Reduction requires one scenario and an explicit fault list")
    if not reduce and faults and (not scenario or len(faults) > 3):
        raise InvalidCase("Select one scenario and at most three distinct fault ids for replay")
    scenarios = [s for s in suite.scenarios if not scenario or s.id == scenario]
    if not scenarios:
        raise InvalidCase("Unknown scenario")
    report = Report(suite.name, [], len(faults) or depth, repeat, paired)
    controls = []
    queue: list[_Plan] = []
    for s in scenarios:
        controls.append(_Plan(s, ()))
        configured = [f for f in s.faults if not faults or f.id in faults]
        report.scenarios.append(
            {
                "id": s.id,
                "faults": [f.public() for f in configured],
                "limits": s.limits,
                "approvals": s.approvals,
                "writes": [x["name"] for x in s.expect.writes],
                "fallbacks": len(s.fallbacks),
            }
        )
    if reduce:
        case = scenarios[0]
        # Validate duplicate IDs and conflicting sites without enumerating 2^N plans.
        next(case.plans(1, faults))
        chosen = tuple(f for f in case.faults if f.id in faults)
        if repeat > budget:
            raise InvalidCase("Budget must allow at least one complete trial")
        return report, controls, [_Plan(case, chosen)]
    # Breadth-first across cases. Truncation is explicit and can never go green.
    queues = [s.plans(depth, faults) for s in scenarios]
    pending = [next(seq, None) for seq in queues]
    for level in range(1, report.depth + 1):
        for i, s in enumerate(scenarios):
            while (entry := pending[i]) is not None and len(entry) == level:
                if (len(queue) + 1) * repeat > budget:
                    report.errors.append(
                        "Trial budget exhausted. Narrow the selection or increase --budget."
                    )
                    return report, controls, queue
                queue.append(_Plan(s, entry))
                pending[i] = next(queues[i], None)
    return report, controls, queue


def _finalize(report: Report, requested: tuple[str, ...]) -> None:
    _attribute(report)
    for meta in report.scenarios:
        name = meta["id"]
        rows = [t for t in report.trials if t.case == name and t.faults]
        for side in ("baseline", "candidate") if report.paired else ("candidate",):
            hit = {key for t in rows for key in getattr(t, side).fired}
            missing = [f["id"] for f in meta["faults"] if f["id"] not in hit]
            meta[side + "_unreached"] = missing
            if missing:
                report.errors.append(f"{name} {side} never exercised: {', '.join(missing)}")
            if requested and not any(
                set(t.faults) == set(requested) and not getattr(t, side).missed for t in rows
            ):
                report.errors.append(f"{name} {side} did not exercise the full requested schedule")


class _BudgetReached(Exception):
    pass


def _symptoms(obs: Observation) -> list[tuple[str, str | None]]:
    return [(f.code, obs.events[f.step - 1].name if f.step else None) for f in obs.findings]


def _reduce(
    report: Report,
    seed: _Plan,
    runner: Callable[[tuple[int, _Plan]], Trial],
    budget: int,
    notify: Callable[[str], None],
) -> None:
    first = report.trials[-1]
    side = "candidate" if first.candidate.status == "violation" else "baseline"
    original: Observation | None = getattr(first, side)
    if not original or original.status != "violation" or original.missed:
        report.errors.append("Reduction needs a fully exercised violation in at least one revision")
        return
    code, site = _symptoms(original)[0]
    memo = {t.faults: t for t in report.trials}
    best = seed.ids

    def reproduce(ids: tuple[str, ...]) -> bool | None:
        nonlocal best
        if ids not in memo:
            if (len(memo) - 1) * report.repeat >= budget:
                raise _BudgetReached
            plan = _Plan(seed.scenario, tuple(f for f in seed.faults if f.id in ids))
            trial = runner((len(memo), plan))
            memo[ids] = trial
            report.trials.append(trial)
            notify("reducing")
        obs: Observation = getattr(memo[ids], side)
        if obs.status == "error" or obs.missed:
            return None
        matches = (code, site) in _symptoms(obs)
        if matches and len(ids) < len(best):
            best = ids
        return matches

    try:
        best, proof = minimize(seed.ids, reproduce)
        if proof == "unresolved":
            report.errors.append(
                "Reduction encountered unexercised subsets. Minimality is unresolved."
            )
    except _BudgetReached:
        proof = "budget"
        report.errors.append("Reduction exceeded its trial budget")
    report.reduction = dict(
        original=list(seed.ids),
        reduced=list(best),
        checks=len(memo),
        side=side,
        code=code,
        site=site,
        proof=proof,
    )


def evaluate(
    suite: Suite,
    candidate: str | Path,
    *,
    baseline: str | Path | None = None,
    scenario: str | None = None,
    faults: tuple[str, ...] = (),
    depth: int = 2,
    repeat: int = 1,
    reduce: bool = False,
    strict_coverage: bool = False,
    budget: int = 128,
    jobs: int = 2,
    timeout: float = 20,
    progress: Progress | None = None,
    cancel: Cancellation | None = None,
    baseline_python: str | Path = sys.executable,
    candidate_python: str | Path = sys.executable,
) -> Report:
    """Run two clean controls per side, paired fault sets and minimality checks."""
    for key, n, limit in (
        ("depth", depth, 3),
        ("repeat", repeat, 20),
        ("budget", budget, 1024),
        ("jobs", jobs, 16),
    ):
        integer(n, key, 1, limit)
    if not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise InvalidCase("Timeout must be in (0,3600] seconds")
    if not isinstance(faults, (list, tuple)) or not all(isinstance(f, str) for f in faults):
        raise InvalidCase("Pass fault ids as a list or tuple")
    if scenario is not None and (not isinstance(scenario, str) or not scenario):
        raise InvalidCase("Invalid scenario selector")
    old = program_for(baseline, baseline_python) if baseline else None
    new = program_for(candidate, candidate_python)
    report, controls, plans = _plan(
        suite, scenario, tuple(faults), depth, repeat, budget, bool(old), reduce
    )
    with tempfile.TemporaryDirectory(prefix="agent-chaos-") as tmp:
        root = Path(tmp)
        workers = Workers(root / "bytecode")
        if cancel:
            cancel.attach(workers)
        total = len(controls) + (budget // repeat if reduce else len(plans))

        def notify(stage: str) -> None:
            if progress:
                progress(
                    dict(
                        stage=stage,
                        total=total,
                        completed=len(report.trials),
                        violations=sum(t.candidate.status == "violation" for t in report.trials),
                    )
                )
            if workers.cancelled.is_set():
                raise CancelledError

        def run_pair(item: tuple[int, _Plan]) -> Trial:
            index, plan = item
            count = repeat if plan.faults else 2

            def run_side(program: Program, side: str) -> Observation:
                first = None
                for n in range(count):
                    service = Service(plan.scenario, plan.faults)
                    launch(
                        ENTRY,
                        "matrix",
                        program,
                        root / f"{index}-{side}-{n}",
                        service,
                        timeout,
                        workers,
                    )
                    observation = service.observe()
                    if not first:
                        first = observation
                    elif observation.signature != first.signature:
                        first.status = "error"
                        first.findings.append(Finding("unstable", "Repeated trials disagreed"))
                    if observation.status == "error":
                        return observation
                assert first is not None
                return first

            base = run_side(old, "baseline") if old else None
            current = run_side(new, "candidate")
            return Trial(plan.scenario.id, plan.ids, current, base, count)

        pool = ThreadPoolExecutor(max_workers=jobs)
        try:
            initial_errors = len(report.errors)
            notify("controls")
            for trial in pool.map(run_pair, enumerate(controls)):
                report.trials.append(trial)
                for side in ("baseline", "candidate"):
                    result = getattr(trial, side)
                    if result and result.status != "pass":
                        report.errors.append(f"{trial.case} {side} failed its clean control")
                notify("controls")
            if len(report.errors) == initial_errors:
                notify("faults")
                for trial in pool.map(run_pair, enumerate(plans, len(controls))):
                    report.trials.append(trial)
                    notify("faults")
                if reduce:
                    _reduce(report, plans[0], run_pair, budget, notify)
                    total = len(report.trials)
                _finalize(report, tuple(faults))
                if strict_coverage:
                    partial = sum(
                        bool(t.candidate.missed or (t.baseline and t.baseline.missed))
                        for t in report.trials
                    )
                    if partial:
                        report.errors.append(
                            f"Strict coverage failed. {partial} trials missed at least one configured fault."
                        )
            if not new.unchanged() or (old and not old.unchanged()):
                report.errors.append("An adapter changed during the experiment")
            notify("complete")
        except BaseException:
            workers.stop()
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    return report
