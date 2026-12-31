"""Loopback-only workbench. All executable paths are fixed by the CLI caller."""

from __future__ import annotations

import json
import threading
from concurrent.futures import CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ._protocol import InvalidCase, Json, _unique
from .experiment import Cancellation, evaluate
from .output import archive, history, render
from .spec import Suite, integer


class Workbench:
    def __init__(self, suite: Suite, agent: Path, folder: Path, options: dict[str, Any]):
        self.suite = suite
        self.agent = agent
        self.folder = folder
        self.options = options
        self.lock = threading.Lock()
        self.task: threading.Thread | None = None
        self.cancel: Cancellation | None = None
        self.state: dict[str, Json] = {"stage": "idle", "completed": 0, "total": 0, "violations": 0}

    def catalog(self) -> dict[str, Json]:
        return {
            "name": self.suite.name,
            "scenarios": [
                {"id": s.id, "faults": [f.public() for f in s.faults]} for s in self.suite.scenarios
            ],
            "paired": bool(self.options.get("baseline")),
            "budget": self.options["budget"],
        }

    def update(self, values: dict[str, Json]) -> None:
        with self.lock:
            if self.state["stage"] != "stopping":
                self.state = values

    def status(self) -> dict[str, Json]:
        with self.lock:
            return self.state.copy()

    def start(self, request: dict[str, Json]) -> bool:
        if request.keys() - {"scenario", "depth", "repeat", "faults", "reduce"}:
            raise InvalidCase("Unexpected parameter")
        depth = integer(request.get("depth", 2), "depth", 1, 3)
        repeat = integer(request.get("repeat", 1), "repeat", 1, 20)
        scenario = request.get("scenario")
        faults = request.get("faults", [])
        reduce = request.get("reduce", False)
        if type(reduce) is not bool or (reduce and not faults):
            raise InvalidCase("Select a failing plan to reduce")
        if (
            not isinstance(faults, list)
            or len(faults) > (32 if reduce else 3)
            or not all(isinstance(s, str) for s in faults)
        ):
            raise InvalidCase("Choose up to three faults")
        match = next((s for s in self.suite.scenarios if s.id == scenario), None)
        if not match and (scenario is not None or faults):
            raise InvalidCase("Choose a configured scenario")
        if match and faults:
            next(match.plans(depth, tuple(faults)))
        cancel = Cancellation()

        def run() -> None:
            try:

                def changed(progress: dict[str, Json]) -> None:
                    self.update(progress | {"stage": "running", "phase": progress["stage"]})

                report = evaluate(
                    self.suite,
                    self.agent,
                    scenario=scenario,
                    faults=tuple(faults),
                    repeat=repeat,
                    reduce=reduce,
                    depth=depth,
                    progress=changed,
                    cancel=cancel,
                    **self.options,
                )
                with self.lock:
                    if self.state["stage"] == "stopping":
                        raise CancelledError
                    archive(self.folder, report)
                    self.state = {
                        "stage": "finished",
                        "id": report.id,
                        "exit_code": report.exit_code,
                    }
            except CancelledError:
                with self.lock:
                    self.state = {"stage": "cancelled"}
            except Exception as exc:
                with self.lock:
                    self.state = {"stage": "error", "error": type(exc).__name__}

        with self.lock:
            if self.task and self.task.is_alive():
                return False
            self.cancel = cancel
            self.state = {
                "stage": "running",
                "phase": "starting",
                "completed": 0,
                "total": 0,
                "violations": 0,
            }
            self.task = threading.Thread(target=run, name="experiment")
            self.task.start()
        return True

    def stop(self) -> bool:
        with self.lock:
            if self.state["stage"] != "running" or not self.cancel:
                return False
            cancel = self.cancel
            self.state = {"stage": "stopping"}
        cancel.cancel()
        return True

    def close(self) -> None:
        self.stop()
        if self.task:
            self.task.join()


def server_for(bench: Workbench, port: int = 0) -> ThreadingHTTPServer:
    integer(port, "port", 0, 65535)

    class Handler(BaseHTTPRequestHandler):
        server: ThreadingHTTPServer

        def setup(self) -> None:
            self.request.settimeout(10)
            super().setup()

        def log_message(self, *args: Any) -> None:
            pass

        def reply(self, body: Json, status: int = 200, html: bool = False) -> None:
            raw = body.encode("utf-8") if html else json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header(
                "Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8"
            )
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(raw)

        def local(self, mutating: bool = False) -> bool:
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host:
                return False
            origin = self.headers.get("Origin")
            if origin or mutating:
                return origin == "http://" + host
            return True

        def do_GET(self) -> None:
            if not self.local():
                self.reply({"error": "Local origin required"}, 403)
            elif self.path == "/":
                self.reply(
                    render(history(bench.folder), mode="live", catalog=bench.catalog()), html=True
                )
            elif self.path == "/api/status":
                self.reply(bench.status())
            elif self.path == "/api/history":
                self.reply(history(bench.folder))
            else:
                self.reply({"error": "Unknown route"}, 404)

        def do_POST(self) -> None:
            if not self.local(mutating=True):
                self.reply({"error": "Use the local workbench"}, 403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < length <= 4096:
                    raise InvalidCase("A small JSON request is required")
                data = json.loads(self.rfile.read(length), object_pairs_hook=_unique)
                if not isinstance(data, dict):
                    raise InvalidCase("Expected an object")
                if self.path == "/api/start":
                    ok = bench.start(data)
                elif self.path == "/api/cancel" and not data:
                    ok = bench.stop()
                else:
                    self.reply({"error": "Unknown operation"}, 404)
                    return
                self.reply(bench.status(), 202 if ok else 409)
            except (ValueError, RecursionError):
                self.reply({"error": "Invalid selection or conflicting faults"}, 400)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(suite: Suite, agent: Path, folder: Path, options: dict[str, Any], port: int) -> None:
    bench = Workbench(suite, agent, folder, options)
    with server_for(bench, port) as server:
        print(f"Agent Chaos Matrix  http://127.0.0.1:{server.server_port}/", flush=True)
        print("Only these configured adapters can run. Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            bench.close()
