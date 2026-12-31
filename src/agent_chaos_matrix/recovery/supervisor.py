"""Own the fake external service and stop workers while they are blocked on an RPC."""

from __future__ import annotations

import copy
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .._isolation import Program as Program
from .._isolation import Workers as Workers
from .._isolation import launch
from .lab import TAG
from .model import Case, Event, InvalidCase, Issue, Json, Run, encode, label

_WORKER = Path(__file__).resolve().parents[1] / "_worker.py"
MAX_EVENTS = 512


@dataclass
class World:
    """Independent, parent-owned state. Forked along with the checkpoint at a cut."""

    run: Run = field(default_factory=Run)
    keys: dict[tuple[str, str], int] = field(default_factory=dict)
    counts: Counter[tuple[str, str]] = field(default_factory=Counter)
    pending: tuple[str, bool, str | None] | None = None
    redelivered: bool = False

    def fork(self) -> World:
        return copy.deepcopy(self)

    def gate(self, kind: str, name: str, receipt: int | None = None) -> str:
        self.counts[kind, name] += 1
        event = Event(kind, name, self.counts[kind, name], receipt=receipt)
        self.run.events.append(event)
        assert event.cut is not None
        return event.cut

    def deliver(self, case: Case) -> Json:
        assert self.pending
        name, tagged, address = self.pending
        if name not in case.answers:
            self.run.error = Issue("unanswered", name)
            return None
        answer = case.answers[name]
        self.pending = None
        if not tagged and answer is None:
            self.run.error = Issue(
                "bad-fixture", "Null raw resume value. Use lab.ask for nullable answers."
            )
        value = {TAG: name, "answer": answer} if tagged else answer
        return {address: value} if address else value

    def commit(self, name: str, payload: Json, key: str | None) -> int:
        """Commit and return a stable receipt. Retried writes do not double-count."""
        write = {"name": name, "payload": payload}
        if key is not None and (name, key) in self.keys:
            receipt = self.keys[name, key]
            if encode(self.run.effects[receipt - 1], canonical=True) != encode(
                write, canonical=True
            ):
                self.run.error = Issue("key-conflict", name)
            else:
                self.run.events.append(Event("deduplicate", name, receipt=receipt))
            return receipt
        self.run.effects.append(write)
        receipt = len(self.run.effects)
        if key is not None:
            self.keys[name, key] = receipt
        self.gate("commit", name, receipt)
        return receipt


@dataclass
class Session:
    case: Case
    world: World
    resume: bool
    checkpoints: bool
    target: str | None
    stopped: bool = False
    started: bool = False

    @property
    def run(self) -> Run:
        return self.world.run

    def _gate(self, kind: str, name: str) -> bool:
        self.stopped = self.world.gate(kind, name) == self.target
        return self.stopped

    def handle(self, message: dict[str, Json]) -> Json:
        world = self.world
        run = world.run
        kind = message["kind"]
        if not self.started:
            if kind == "error":
                reason = "Worker import failed: " + message["problem"]
                if message["problem"] in ("ModuleNotFoundError", "PackageNotFoundError"):
                    reason += ". Install the recovery extra in the worker environment."
                run.error = Issue("bad-fixture", reason)
                return None
            if kind != "start":
                raise InvalidCase("No handshake")
            self.started = True
            run.versions = message["versions"]
            return {
                "input": None if self.resume else self.case.input,
                "resume": self.resume,
                "pending": bool(world.pending),
                "checkpoints": self.checkpoints,
                "answer": world.deliver(self.case) if world.pending else None,
            }
        if len(run.events) >= MAX_EVENTS:
            run.error = Issue("limit", "Event budget exhausted")
        elif kind == "done":
            run.completed = True
            run.result = message["result"]
        elif kind == "error":
            phase = message["phase"]
            code = "bad-fixture" if message["invalid"] or phase != "invoke" else "workflow-error"
            detail = f"{phase}: {message['problem']}"
            if message["line"] is not None:
                detail += f" at line {message['line']}"
            if message.get("hint"):
                detail += ". " + message["hint"]
            run.error = Issue(code, detail)
        else:
            name = label(message["name"])
            if kind == "ask":
                world.pending = (name, message["tagged"], message.get("address"))
                if not self._gate(kind, name):
                    return world.deliver(self.case)
            elif kind == "bind":
                run.events.append(Event(kind, name, source=label(message["source"])))
            elif kind == "lookup":
                known = world.keys.get((name, message["key"]))
                run.events.append(
                    Event("hit" if known is not None else "miss", name, receipt=known)
                )
                return known
            elif kind == "effect":
                if not self._gate("before", name):
                    receipt = world.commit(name, message["payload"], message["key"])
                    self.stopped = self.target is not None and run.events[-1].cut == self.target
                    return receipt
            elif kind in ("mark", "checkpoint"):
                self._gate(kind, name)
            else:
                raise InvalidCase("Unexpected message")
        return None


def execute(
    program: Program, folder: Path, session: Session, timeout: float, workers: Workers
) -> None:
    launch(_WORKER, "recovery", program, folder, session, timeout, workers)
