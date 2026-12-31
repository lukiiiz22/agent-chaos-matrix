"""Command-line interface for local and CI runs."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from .._console import _Progress, _save
from ..output import archive
from .engine import check
from .model import Case, InvalidCase
from .render import junit

SAMPLES = Path(__file__).with_name("samples")


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="agent-chaos-matrix recovery",
        description="Crash-test a LangGraph upgrade from shared SQLite checkpoints.",
    )
    cli.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    commands = cli.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Run a real local experiment. Regressions exit 1.")
    init = commands.add_parser("init", help="Copy an editable example into a new directory.")
    init.add_argument("directory", type=Path)
    for cmd in (demo, init):
        cmd.add_argument("example", choices=["approval", "retry"], default="approval", nargs="?")
    demo.add_argument("--fixed", action="store_true", help="Compare against a compatible change.")
    verify = commands.add_parser(
        "check", help="Execute two trusted workflow factories in separate workers."
    )
    verify.add_argument("base", type=Path)
    verify.add_argument("candidate", type=Path)
    verify.add_argument(
        "--case", type=Path, required=True, help="JSON request, answers and optional expectations."
    )
    verify.add_argument("--base-python", default=sys.executable, metavar="PATH")
    verify.add_argument("--candidate-python", default=sys.executable, metavar="PATH")
    for cmd in (demo, verify):
        cmd.add_argument(
            "--store", type=Path, help="Append redacted recovery evidence to a local workbench."
        )
        cmd.add_argument(
            "--progress",
            choices=("auto", "always", "never"),
            default="auto",
            help="Show progress on stderr. Default: terminals only.",
        )
        cmd.add_argument(
            "--cut",
            action="append",
            default=[],
            help="Glob for first cuts only. Repeat to select a union.",
        )
        cmd.add_argument(
            "--schedule", help="Replay comma-separated cut IDs in order, including prefixes."
        )
        cmd.add_argument(
            "--redeliver",
            action="store_true",
            help="If no checkpoint exists, redeliver the original request with the existing effect history.",
        )
        cmd.add_argument(
            "--checkpoints", action="store_true", help="Also cut after SQLite checkpoint commits."
        )
        cmd.add_argument(
            "--depth", type=int, help="Explore up to 1, 2 or 3 crashes. Default 1, retry demo 2."
        )
        cmd.add_argument(
            "--budget",
            type=int,
            default=64,
            help="Stop inconclusive after this many trials (default 64).",
        )
        cmd.add_argument("--jobs", type=int, default=2, help="Concurrent trials, 1-16 (default 2).")
        cmd.add_argument("--repeat", type=int, default=1, help="Repeat each search, 1-100.")
        cmd.add_argument(
            "--timeout", type=float, default=30, help="Seconds per worker, including startup."
        )
        cmd.add_argument(
            "--json", metavar="FILE", help="Write the report as JSON. Use - for stdout."
        )
        cmd.add_argument(
            "--html", type=Path, metavar="FILE", help="Write a self-contained trace viewer."
        )
        cmd.add_argument("--junit", type=Path, metavar="FILE", help="Write JUnit XML for CI.")
        cmd.add_argument(
            "--values",
            action="store_true",
            help="Include payloads, results and differences. Synthetic data only.",
        )
        cmd.add_argument("--force", action="store_true", help="Replace existing report files.")
    return cli


def _example(name: str) -> Path:
    return SAMPLES if name == "approval" else SAMPLES / "retry"


def _init(directory: Path, name: str) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    for item in sorted(_example(name).iterdir()):
        if item.suffix in (".json", ".py") and item.is_file():
            shutil.copyfile(item, directory / item.name)
    print(f"Created {name} example. From that directory, run:")
    print(
        "  agent-chaos-matrix recovery check before.py after.py --case case.json"
        + (" --depth 2" if name == "retry" else "")
    )


def _run(args: argparse.Namespace) -> int:
    if args.command == "init":
        _init(args.directory, args.example)
        return 0
    retry = False
    if args.command == "demo":
        folder = _example(args.example)
        retry = args.example == "retry"
        args.base, args.candidate = (
            folder / "before.py",
            folder / ("fixed.py" if args.fixed else "after.py"),
        )
        args.case = folder / "case.json"
        args.base_python = args.candidate_python = sys.executable
    outputs = [
        p
        for p in (
            args.html,
            args.junit,
            Path(args.json) if args.json and args.json != "-" else None,
        )
        if p
    ]
    targets = {path.resolve() for path in outputs}
    if len(outputs) != len(targets) or targets & {
        p.resolve() for p in (args.base, args.candidate, args.case)
    }:
        raise InvalidCase("Use distinct output files, separate from the inputs")
    if not args.force and any(p.exists() for p in outputs):
        raise InvalidCase("Report file exists. Choose another path or pass --force.")
    if args.schedule is not None and not args.schedule:
        raise InvalidCase("Schedule must contain at least one cut")
    schedule = args.schedule.split(",") if args.schedule else ()
    depth = args.depth if args.depth is not None else (2 if retry and not schedule else 1)
    progress = _Progress(args.progress)
    try:
        report = check(
            args.base,
            args.candidate,
            Case.load(args.case),
            cuts=args.cut,
            schedule=schedule,
            checkpoints=args.checkpoints,
            redeliver=args.redeliver,
            repeat=args.repeat,
            jobs=args.jobs,
            timeout=args.timeout,
            depth=depth,
            budget=args.budget,
            base_python=args.base_python,
            candidate_python=args.candidate_python,
            progress=progress,
        )
    finally:
        progress.clear()
    if args.store:
        archive(args.store, report)
    if args.html:
        _save(args.html, report.html(values=args.values), args.force)
    if args.junit:
        _save(args.junit, junit(report), args.force)
    if args.json:
        body = json.dumps(report.as_dict(values=args.values), indent=2) + "\n"
        if args.json == "-":
            sys.stdout.write(body)
        else:
            _save(Path(args.json), body, args.force)
    if args.json != "-":
        print(report.summary(values=args.values))
    return report.exit_code


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return _run(args)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"agent-chaos-matrix recovery: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
