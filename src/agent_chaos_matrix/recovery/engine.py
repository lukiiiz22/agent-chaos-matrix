"""Discover boundaries, kill once per boundary, run both revisions from identical bytes."""

from __future__ import annotations

import hashlib
import math
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from .._isolation import program_for as _program
from .model import Case, Event, InvalidCase, Issue, Report, Run, Trial, encode
from .oracle import check_run, control_issues, evidence, judge
from .supervisor import Program, Session, Workers, World, execute


def snapshot(source: Path, destination: Path) -> tuple[str, dict[str, int]]:
    # The killed worker may leave committed transactions in the WAL. Recover
    # exactly once, then copy the *closed backup*, never just the main file.
    if not source.is_file():
        raise InvalidCase("Workflow did not create a database")
    with closing(sqlite3.connect(source)) as db, closing(sqlite3.connect(destination)) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise InvalidCase("Failed SQLite integrity check")
        # A valid, empty database is possible before the first async saver put.
        # Preserve that distinction from a missing or corrupt SQLite image.
        tables = {
            row[0] for row in copy.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        facts = {"checkpoints": 0, "resume": 0, "interrupt": 0}
        if "checkpoints" in tables:
            facts["checkpoints"] = copy.execute(
                "SELECT count(*) FROM checkpoints WHERE thread_id=?", ("recovery",)
            ).fetchone()[0]
        if "writes" in tables:
            for channel in ("resume", "interrupt"):
                facts[channel] = copy.execute(
                    "SELECT count(*) FROM writes WHERE channel=?", ("__" + channel + "__",)
                ).fetchone()[0]
    with destination.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest(), facts


@dataclass(frozen=True)
class _Job:
    """An old-version recovery path that should reach one more cut."""

    schedule: tuple[str, ...]
    attempt: int
    expected: Run
    parent: World | None = None
    image: Path | None = None


def _consistent(run: Run, control: Run) -> bool:
    if run.events != control.events[: len(run.events)]:
        return False
    writes = control.effects[: len(run.effects)]
    return len(writes) == len(run.effects) and all(
        encode(a, canonical=True) == encode(b, canonical=True)
        for a, b in zip(run.effects, writes, strict=True)
    )


@dataclass(frozen=True)
class _Experiment:
    base: Program
    candidate: Program
    case: Case
    timeout: float
    checkpoints: bool
    redeliver: bool
    workers: Workers

    def start(self, folder: Path) -> Run:
        session = Session(self.case, World(), False, self.checkpoints, None)
        execute(self.base, folder, session, self.timeout, self.workers)
        return session.world.run

    def trial(self, root: Path, job: _Job, control: Run) -> tuple[Trial, World | None]:
        root.mkdir()
        world = job.parent.fork() if job.parent else World()
        prefix = root / "prefix"
        prefix.mkdir()
        if job.image:
            shutil.copyfile(job.image, prefix / "state.sqlite")
        resume_prefix = bool(job.image) and not world.redelivered
        start = Session(self.case, world, resume_prefix, self.checkpoints, job.schedule[-1])
        execute(self.base, prefix, start, self.timeout, self.workers)
        trial = Trial(job.schedule, job.attempt, "inconclusive", world.run.events)
        if world.run.error or not start.stopped:
            trial.error = world.run.error or Issue("cut-not-reached")
            return trial, None
        if not _consistent(world.run, job.expected):
            trial.error = Issue("unstable-prefix", "History changed before the requested cut")
            return trial, None
        image = root / "fork.sqlite"
        try:
            trial.snapshot, trial.storage = snapshot(prefix / "state.sqlite", image)
        except (OSError, sqlite3.Error, InvalidCase) as exc:
            error = getattr(exc, "sqlite_errorname", type(exc).__name__)
            trial.error = Issue("no-snapshot", f"Cannot recover SQLite image ({error})")
            return trial, None
        world.run.events.append(Event("kill", trial.cut))
        world.redelivered = trial.storage["checkpoints"] == 0
        if world.redelivered:
            if (
                not self.redeliver
                or world.pending is not None
                or (job.image is not None and job.parent and not job.parent.redelivered)
            ):
                trial.error = Issue(
                    "no-checkpoint",
                    "No committed checkpoint. Only use --redeliver with a replayable request queue.",
                )
                return trial, None
            world.run.events.append(Event("redeliver", "input"))

        def resume(branch: str, program: Program) -> Run:
            folder = root / branch
            folder.mkdir()
            shutil.copyfile(image, folder / "state.sqlite")
            state = world.fork()
            state.run.versions = {}
            execute(
                program,
                folder,
                Session(self.case, state, not world.redelivered, self.checkpoints, None),
                self.timeout,
                self.workers,
            )
            return state.run

        baseline = resume("base", self.base)
        candidate = resume("candidate", self.candidate)
        trial.status, trial.baseline, trial.candidate = judge(control, baseline, candidate)
        return trial, world


def _search(
    experiment: _Experiment,
    report: Report,
    root: Path,
    jobs: int,
    budget: int,
    schedule: Sequence[str],
    progress: Callable[[str], None] | None,
) -> None:
    """Breadth-first. Discover later targets from actual old-version recovery traces."""
    pending = [
        _Job((cut,), attempt, report.control)
        for cut in report.selected
        for attempt in range(1, report.repeat + 1)
    ]

    def run_one(task: tuple[int, _Job]) -> tuple[Trial, World | None]:
        index, job = task
        return experiment.trial(root / str(index), job, report.control)

    pool = ThreadPoolExecutor(max_workers=jobs)
    try:
        while pending:
            remaining = budget - len(report.trials)
            level = list(enumerate(pending[:remaining], len(report.trials)))
            overflow = len(pending) > remaining
            depth = len(pending[0].schedule)
            if progress and level:
                progress(f"Depth {depth} | 0/{len(level)} trials")
            pending = []
            for (index, job), (trial, world) in zip(level, pool.map(run_one, level), strict=True):
                report.trials.append(trial)
                if progress:
                    position = index - level[0][0] + 1
                    progress(f"Depth {depth} | {position}/{len(level)} trials | {trial.status}")
                if not world or not trial.baseline or len(job.schedule) == report.depth:
                    continue
                trace = trial.baseline.run
                suffix = trace.events[len(trial.prefix) :]
                children = [cut for event in suffix if (cut := event.cut)]
                if schedule:
                    target = schedule[len(job.schedule)]
                    if target not in children:
                        report.issues.append(
                            Issue("unreachable-schedule", "Required follow-up cut was absent")
                        )
                        continue
                    children = [target]
                for cut in children:
                    # Keep one overflow sentinel instead of materializing a quadratic frontier.
                    if len(pending) > budget:
                        break
                    pending.append(
                        _Job(
                            (*job.schedule, cut),
                            job.attempt,
                            trace,
                            world,
                            root / str(index) / "fork.sqlite",
                        )
                    )
            if overflow:
                report.issues.append(
                    Issue(
                        "trial-budget",
                        f"Stopped after {budget} trials. Narrow --cut or increase --budget.",
                    )
                )
                return

    except BaseException:
        experiment.workers.stop()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def check(
    base: str | Path,
    candidate: str | Path,
    case: Case,
    *,
    cuts: Sequence[str] = (),
    checkpoints: bool = False,
    redeliver: bool = False,
    repeat: int = 1,
    jobs: int = 2,
    timeout: float = 30,
    depth: int = 1,
    budget: int = 64,
    schedule: Sequence[str] = (),
    base_python: str | Path = sys.executable,
    candidate_python: str | Path = sys.executable,
    progress: Callable[[str], None] | None = None,
) -> Report:
    """Compare recovery of a trusted test fixture. No production checkpoints are read."""
    for name, value, high in (
        ("jobs", jobs, 16),
        ("repeat", repeat, 100),
        ("depth", depth, 3),
        ("budget", budget, 1024),
    ):
        if type(value) is not int or not 1 <= value <= high:
            raise InvalidCase(f"{name} must be an integer between 1 and {high}")
    if not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise InvalidCase("Timeout must be in (0, 3600] seconds")
    if isinstance(cuts, str) or isinstance(schedule, str):
        raise InvalidCase("Supply a sequence of cut identifiers, not a string")
    if schedule:
        if cuts or len(schedule) > 3 or depth != 1:
            raise InvalidCase("Use a schedule of up to three cuts without --cut or --depth")
        depth = len(schedule)
        cuts = [schedule[0]]
    old, new = _program(base, base_python), _program(candidate, candidate_python)
    with tempfile.TemporaryDirectory(prefix="acm-recovery-") as directory:
        root = Path(directory)
        experiment = _Experiment(
            old, new, case, timeout, checkpoints, redeliver, Workers(root / "bytecode")
        )
        if progress:
            progress("Control 1/2 | discovering crash sites")
        control = experiment.start(root / "control")
        report = Report(
            control,
            [],
            control_issues(control, case),
            depth=depth,
            repeat=repeat,
            checkpoints=checkpoints,
            redeliver=redeliver,
        )
        if report.issues:
            return report
        available = control.cuts
        if not available:
            report.issues.append(
                Issue("no-cuts", "Use lab.ask, lab.effect, lab.mark or --checkpoints")
            )
            return report
        if (schedule and schedule[0] not in available) or any(
            not any(fnmatchcase(item, sel) for item in available) for sel in cuts
        ):
            report.issues.append(Issue("unknown-cut", "Selector matches no observed boundary"))
            return report
        report.selected = [
            item
            for item in available
            if not cuts or any(fnmatchcase(item, pattern) for pattern in cuts)
        ]
        if progress:
            progress("Control 2/2 | checking repeatability")
        confirm = experiment.start(root / "confirm")
        if confirm.events != control.events or check_run(confirm, evidence(control)):
            report.issues.append(Issue("unstable-control", "Two uninterrupted runs disagree"))
            if confirm.error:
                report.issues.append(confirm.error)
            return report
        _search(experiment, report, root, jobs, budget, schedule, progress)
        if not (old.unchanged() and new.unchanged()):
            report.issues.append(Issue("source-changed", "Adapter changed during the search"))
        if repeat > 1:
            histories = [
                [(t.schedule, t.status) for t in report.trials if t.attempt == n]
                for n in range(1, repeat + 1)
            ]
            if any(history != histories[0] for history in histories[1:]):
                report.issues.append(
                    Issue("unstable-replay", "Repeated searches disagreed on coverage or outcome")
                )
        return report
