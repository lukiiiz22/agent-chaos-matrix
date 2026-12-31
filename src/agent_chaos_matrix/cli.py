"""CLI for the matrix, the local workbench and checkpoint recovery."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from . import InvalidCase, Suite, evaluate
from ._console import _Progress, _save
from .output import archive, history, junit, render
from .recovery.cli import main as recovery

SAMPLE = Path(__file__).with_name("demo_agents")


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="agent-chaos-matrix",
        description="Find the smallest fault combinations that break your agent's contract.",
    )
    cli.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    commands = cli.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Run four paired examples locally without API keys.")
    demo.add_argument(
        "--original",
        action="store_true",
        help="Test the vulnerable original alone. Expected exit code 1.",
    )
    init = commands.add_parser("init", help="Copy an editable suite and adapters to a new folder.")
    init.add_argument("directory", type=Path)
    run = commands.add_parser("run", help="Run a JSON suite against a trusted Python adapter.")
    serve = commands.add_parser(
        "serve", help="Open the local workbench for a suite or the built-in examples."
    )
    serve.add_argument("--port", type=int, default=0)
    browse = commands.add_parser(
        "history", help="Combine locally archived JSON runs into one self-contained report."
    )
    browse.add_argument("directory", type=Path)
    browse.add_argument("--html", type=Path, required=True)
    browse.add_argument("--force", action="store_true")
    commands.add_parser(
        "recovery", help="Test real LangGraph process crashes and upgrade recovery."
    )
    for app in (run, serve):
        app.add_argument("suite", type=Path, nargs="?" if app is serve else None)
        app.add_argument("candidate", type=Path, nargs="?" if app is serve else None)
        app.add_argument(
            "--baseline", type=Path, help="Compare the same faults with this other trusted adapter."
        )
        app.add_argument("--baseline-python", default=sys.executable)
        app.add_argument("--candidate-python", default=sys.executable)
    for app in (demo, run, serve):
        app.add_argument("--jobs", type=int, default=2, help="Concurrent trials, from 1 to 16.")
        app.add_argument(
            "--budget",
            type=int,
            default=128,
            help="Trial budget including repeats, excluding controls.",
        )
        app.add_argument(
            "--timeout", type=float, default=20, help="Deadline per worker in seconds."
        )
        app.add_argument(
            "--store",
            type=Path,
            default=Path(".matrix") if app is serve else None,
            help="Local JSON history directory.",
        )
    for app in (demo, run):
        app.add_argument("--depth", type=int, choices=[1, 2, 3], default=2)
        app.add_argument("--case", dest="scenario")
        app.add_argument(
            "--reduce",
            action="store_true",
            help="Shrink a failing --faults set with delta debugging. Requires --case.",
        )
        app.add_argument(
            "--faults",
            metavar="ID,ID",
            help="Replay up to three named faults plus their subsets. Requires --case.",
        )
        app.add_argument(
            "--strict-coverage",
            action="store_true",
            help="Make every partially exercised plan inconclusive for the suite.",
        )
        app.add_argument("--repeat", type=int, default=1)
        app.add_argument("--json", metavar="FILE", help="Use - for JSON on stdout.")
        app.add_argument("--html", type=Path)
        app.add_argument("--junit", type=Path)
        app.add_argument("--force", action="store_true", help="Overwrite existing report files.")
        app.add_argument("--progress", choices=["auto", "always", "never"], default="auto")
    return cli


def _execute(args: argparse.Namespace) -> int:
    if args.command == "init":
        args.directory.mkdir(parents=True)
        for f in SAMPLE.iterdir():
            if f.suffix in (".json", ".py") and f.is_file():
                shutil.copyfile(f, args.directory / f.name)
        print("Created suite.json and two editable adapters. From that folder, run")
        print(
            "  agent-chaos-matrix run suite.json candidate.py --baseline baseline.py --html report.html"
        )
        return 0
    if args.command == "history":
        records = history(args.directory)
        if not records:
            raise InvalidCase("No matrix reports found in the history directory")
        _save(args.html, render(records), args.force)
        return 0
    if args.command == "demo" or (
        args.command == "serve" and not (args.suite or args.candidate or args.baseline)
    ):
        args.suite = SAMPLE / "suite.json"
        args.candidate = SAMPLE / "candidate.py"
        args.baseline = SAMPLE / "baseline.py"
        if getattr(args, "original", False):
            args.candidate = args.baseline
            args.baseline = None
        args.candidate_python = args.baseline_python = sys.executable
    if not args.suite or not args.candidate:
        raise InvalidCase("Specify both a suite and an agent file, or neither for the demo")
    suite = Suite.load(args.suite)
    options = dict(
        baseline=args.baseline,
        baseline_python=args.baseline_python,
        candidate_python=args.candidate_python,
        timeout=args.timeout,
        budget=args.budget,
        jobs=args.jobs,
    )
    if args.command == "serve":
        from .workbench import serve

        serve(suite, args.candidate, args.store, options, args.port)
        return 0
    outputs = [
        p
        for p in (
            args.html,
            args.junit,
            Path(args.json) if args.json and args.json != "-" else None,
        )
        if p
    ]
    inputs = {p.resolve() for p in (args.suite, args.baseline, args.candidate) if p}
    targets = {p.resolve() for p in outputs}
    if len(targets) != len(outputs) or targets & inputs:
        raise InvalidCase("Choose separate output files, distinct from the inputs")
    if any(p.exists() for p in outputs) and not args.force:
        raise InvalidCase("Output file exists. Choose a new path or use --force.")
    progress = _Progress(args.progress)

    def update(state: dict[str, Any]) -> None:
        progress(
            f"{state['stage']} | {state['completed']}/{state['total']} trials | {state['violations']} violations"
        )

    try:
        report = evaluate(
            suite,
            args.candidate,
            scenario=args.scenario,
            depth=args.depth,
            faults=tuple(args.faults.split(",")) if args.faults is not None else (),
            repeat=args.repeat,
            reduce=args.reduce,
            strict_coverage=args.strict_coverage,
            progress=update,
            **options,
        )
    finally:
        progress.clear()
    if args.store:
        archive(args.store, report)
    if args.html:
        _save(args.html, report.html(), args.force)
    if args.junit:
        _save(args.junit, junit(report), args.force)
    if args.json:
        text = json.dumps(report.as_dict(), indent=2) + "\n"
        if args.json == "-":
            sys.stdout.write(text)
        else:
            _save(Path(args.json), text, args.force)
    if args.json != "-":
        print(report.summary())
    return report.exit_code


def main(argv: list[str] | None = None) -> int:
    flags = sys.argv[1:] if argv is None else argv
    if flags and flags[0] == "recovery":
        return recovery(flags[1:])
    try:
        return _execute(parser().parse_args(flags))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"agent-chaos-matrix: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
