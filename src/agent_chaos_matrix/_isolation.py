"""Transport, cancellation, deadlines and isolated interpreters shared by all runners."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from collections.abc import Iterator
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ._protocol import MAX_BYTES, InvalidCase, Issue, Json, encode


class WorkerState(Protocol):
    error: Issue | None
    completed: bool


class Handler(Protocol):
    stopped: bool

    @property
    def run(self) -> WorkerState: ...
    def handle(self, message: dict[str, Json]) -> Json: ...


@dataclass(frozen=True)
class Program:
    path: Path
    python: str
    digest: bytes

    def unchanged(self) -> bool:
        try:
            with self.path.open("rb") as source:
                return hashlib.file_digest(source, "sha256").digest() == self.digest
        except OSError:
            return False


def _environment() -> dict[str, str]:
    # Workflow code is trusted. Avoid forwarding ambient service credentials or
    # tracing settings merely because the test is launched inside a developer shell.
    keys = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "WINDIR")
    return {k: os.environ[k] for k in keys if k in os.environ} | {
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
        "LANGGRAPH_STRICT_MSGPACK": "true",
    }


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt" and proc.stdin:
        # A virtual environment launcher may own a second interpreter process.
        # The interpreter itself reads this frame, even during a sleeping node.
        try:
            proc.stdin.write(b"!exit\n")
            proc.stdin.flush()
            proc.wait(timeout=1.0)
            return
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()


class Workers:
    """Track only direct children belonging to this search, including concurrent trials."""

    def __init__(self, cache: Path) -> None:
        self.cache = cache
        self._running: set[subprocess.Popen[bytes]] = set()
        self._lock = threading.Lock()
        self.cancelled = threading.Event()

    def stop(self) -> None:
        self.cancelled.set()
        with self._lock:
            active = list(self._running)
        for proc in active:
            _stop(proc)

    @contextmanager
    def track(self, proc: subprocess.Popen[bytes]) -> Iterator[None]:
        with self._lock:
            self._running.add(proc)
        try:
            if self.cancelled.is_set():
                raise CancelledError
            yield
        finally:
            with self._lock:
                self._running.discard(proc)
            if proc.poll() is None:
                _stop(proc)


def _serve(proc: subprocess.Popen[bytes], session: Handler) -> None:
    assert proc.stdout and proc.stdin
    run = session.run
    while raw := proc.stdout.readline(MAX_BYTES + 2):
        if len(raw) > MAX_BYTES + 1 or not raw.endswith(b"\n"):
            raise InvalidCase("Malformed worker frame")
        reply = session.handle(json.loads(raw))
        if session.stopped or run.error:
            # The worker cannot advance past this RPC until the parent replies.
            # In particular a committed effect exists outside the killed worker.
            _stop(proc)
            return
        proc.stdin.write(encode(reply) + b"\n")
        proc.stdin.flush()
        if run.completed:
            return


def launch(
    entry: Path,
    mode: str,
    program: Program,
    folder: Path,
    session: Handler,
    timeout: float,
    workers: Workers,
) -> None:
    """Run one worker. A wall-clock deadline also covers import time and shutdown."""
    if workers.cancelled.is_set():
        raise CancelledError
    folder.mkdir(exist_ok=True)
    run = session.run
    if not program.unchanged():
        run.error = Issue("source-changed", "Adapter changed during the search")
        return
    expired = threading.Event()
    try:
        with (
            subprocess.Popen(
                # -B only disables writes. A same-second, same-length edit can
                # otherwise execute a stale timestamp-based pyc and falsely pass.
                [
                    program.python,
                    "-I",
                    "-X",
                    f"pycache_prefix={workers.cache}",
                    "-u",
                    str(entry),
                    str(program.path),
                    mode,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=folder,
                env=_environment(),
            ) as proc,
            workers.track(proc),
        ):

            def expire() -> None:
                if proc.poll() is None:
                    expired.set()
                    _stop(proc)

            watchdog = threading.Timer(timeout, expire)
            watchdog.daemon = True
            watchdog.start()
            try:
                try:
                    _serve(proc, session)
                except (KeyError, ValueError, TypeError, OSError, RecursionError):
                    run.error = Issue("protocol", "Invalid or interrupted worker exchange")
                    _stop(proc)
                code = proc.wait()
            finally:
                watchdog.cancel()
                watchdog.join()
            if workers.cancelled.is_set():
                raise CancelledError
            if expired.is_set():
                session.stopped = False
                run.error = Issue("timeout", f"Worker exceeded {timeout:g}s")
            elif session.stopped and code != (86 if os.name == "nt" else -9):
                session.stopped = False
                run.error = Issue("worker-failure", f"Unexpected crash exit code {code}")
            elif not session.stopped and not run.error and (code or not run.completed):
                run.error = Issue("worker-failure", f"Worker exited with code {code}")
    except OSError:
        run.error = Issue("worker-failure", "Unable to launch worker")


def program_for(path: str | Path, python: str | Path) -> Program:
    file = Path(path).resolve()
    if not file.is_file() or file.suffix != ".py":
        raise InvalidCase("Expected a Python workflow file")
    # Realpath would resolve a virtual environment's interpreter symlink and lose its packages.
    exe = os.path.abspath(python)
    if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
        raise InvalidCase("Provide the file path of an executable Python interpreter")
    with file.open("rb") as source:
        return Program(file, exe, hashlib.file_digest(source, "sha256").digest())
