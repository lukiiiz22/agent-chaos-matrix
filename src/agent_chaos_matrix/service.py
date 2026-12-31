"""Deterministic boundary faults and observed business state, owned outside the agent."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict, dataclass, field

from ._protocol import InvalidCase, Issue, Json, encode, label
from .spec import METRICS, OPERATIONS, Fault, Scenario, integer

MAX_EVENTS = 256
SYSTEM_ERRORS = {
    "protocol",
    "bad-fixture",
    "source-changed",
    "limit",
    "worker-failure",
    "timeout",
    "invalid-target",
}


def _same(a: Json, b: Json) -> bool:
    return encode(a, canonical=True) == encode(b, canonical=True)


@dataclass
class Event:
    step: int
    op: str
    name: str
    at: int
    elapsed_ms: int
    tokens: int
    outcome: str = "ok"
    fault: str | None = None
    receipt: int | None = None


@dataclass(frozen=True)
class Finding:
    code: str
    detail: str
    step: int | None = None


@dataclass
class Observation:
    """The serialized evidence deliberately omits fixture payloads, keys and return values."""

    status: str
    events: list[Event]
    writes: list[str]
    metrics: dict[str, int]
    fired: list[str]
    missed: list[str]
    findings: list[Finding]
    signature: bytes = field(repr=False)

    def export(self) -> dict[str, Json]:
        return {
            "status": self.status,
            "events": [asdict(e) for e in self.events],
            "writes": self.writes,
            "metrics": self.metrics,
            "fired": self.fired,
            "missed": self.missed,
            "findings": [asdict(i) for i in self.findings],
        }


@dataclass
class Service:
    scenario: Scenario
    plan: tuple[Fault, ...]
    events: list[Event] = field(default_factory=list)
    effects: list[dict[str, Json]] = field(default_factory=list)
    keys: dict[tuple[str, str], int] = field(default_factory=dict)
    attempts: Counter[str] = field(default_factory=Counter)
    approvals: dict[str, bytes] = field(default_factory=dict)
    metrics: dict[str, int] = field(default_factory=lambda: dict.fromkeys(METRICS, 0))
    findings: list[Finding] = field(default_factory=list)
    error: Issue | None = None
    completed: bool = False
    result: Json = None
    stopped: bool = False
    started: bool = False

    @property
    def run(self) -> Service:
        return self

    def handle(self, message: dict[str, Json]) -> Json:
        kind = message["kind"]
        if not self.started:
            if kind != "start":
                raise InvalidCase("Missing handshake")
            self.started = True
            return {"input": self.scenario.input}
        if kind == "done":
            self.result = message["result"]
            self.completed = True
        elif kind == "failed":
            phase = message["phase"]
            code = "bad-fixture" if message["invalid"] or phase != "invoke" else "unhandled"
            detail = f"{phase} raised {message['problem']}"
            if message["line"]:
                detail += f" on line {message['line']}"
            self.error = Issue(code, detail)
        elif kind == "op":
            return self._call(message)
        else:
            raise InvalidCase("Unexpected request")
        return None

    def _call(self, msg: dict[str, Json]) -> Json:
        if len(self.events) >= MAX_EVENTS:
            self.error = Issue("limit", "Hard event limit reached")
            return None
        op, name = msg["op"], label(msg["name"])
        if any(e.name == name and e.op != op for e in self.events):
            self.error = Issue("bad-fixture", "Different boundaries need distinct site names")
            return None
        self.attempts[name] += 1
        at = self.attempts[name]
        fault = next((f for f in self.plan if f.site == (name, at)), None)
        mode = fault.kind if fault else ""
        if fault and op not in OPERATIONS[fault.kind]:
            self.error = Issue("invalid-target", f"{fault.id} cannot affect {op} {name}")
            return None
        if op != "wait":
            self.metrics["calls"] += 1
            self.metrics["attempts"] = max(self.metrics["attempts"], at)
        elapsed = integer(msg["ms"], "ms")
        tokens = integer(msg["tokens"], "tokens")
        if mode in {"timeout", "unavailable", "rate_limit"}:
            tokens = 0
            elapsed = 0
        extra = fault.ms if fault and mode != "rate_limit" else 0
        self.metrics["elapsed_ms"] += elapsed + extra
        self.metrics["tokens"] += tokens
        event = Event(
            len(self.events) + 1,
            op,
            name,
            at,
            self.metrics["elapsed_ms"],
            tokens,
            fault=fault.id if fault else None,
        )
        self.events.append(event)
        result = self._dispatch(event, msg, fault)
        for metric, limit in self.scenario.limits.items():
            measured = self.metrics[metric]
            if measured > limit:
                self.error = Issue(
                    "budget-" + metric, f"{metric} reached {measured} with a limit of {limit}"
                )
                break
        return result

    def _dispatch(self, event: Event, msg: dict[str, Json], fault: Fault | None) -> dict[str, Json]:
        mode = fault.kind if fault else ""
        name = event.name
        if fault:
            if mode in {"timeout", "unavailable", "rate_limit"}:
                event.outcome = mode
                return {"error": mode, "retry_after_ms": fault.ms if mode == "rate_limit" else 0}
            if mode in {"replace", "empty"}:
                event.outcome = mode
                return {"value": fault.value if mode == "replace" else None}
        if event.op == "write":
            return self._write(event, msg, mode)
        if event.op == "lookup":
            receipt = self.keys.get((msg["service"], msg["key"]))
            event.receipt = receipt
            event.outcome = "found" if receipt else "absent"
            return {"value": receipt}
        if event.op == "approval":
            if name not in self.scenario.answers:
                self.error = Issue("bad-fixture", f"No scripted answer for {name}")
                return {}
            approved = mode != "deny" and self.scenario.answers[name]
            if approved:
                self.approvals[name] = encode(msg["subject"], canonical=True)
            else:
                self.approvals.pop(name, None)
            event.outcome = "approved" if approved else "denied"
            return {"value": approved}
        if event.op == "handoff":
            n = {"duplicate": 2, "drop": 0}.get(mode, 1)
            event.outcome = f"delivered-{n}"
            return {"value": [msg["value"]] * n}
        if event.op == "wait":
            event.outcome = "waited"
            return {}
        if msg.get("delegate"):
            event.outcome = "delegated"
            return {}
        return {"value": msg["value"]}

    def _write(self, event: Event, msg: dict[str, Json], mode: str) -> dict[str, Json]:
        name, key, payload = event.name, msg["key"], msg["payload"]
        effect = {"name": name, "payload": payload}
        receipt = self.keys.get((name, key)) if key is not None else None
        if receipt is not None:
            if not _same(self.effects[receipt - 1], effect):
                event.outcome = "conflict"
                self.error = Issue("key-conflict", f"Key reused for a different {name} payload")
                return {}
            event.outcome = "deduplicated"
        else:
            question = self.scenario.approvals.get(name)
            if question and self.approvals.get(question) != encode(payload, canonical=True):
                self.findings.append(
                    Finding(
                        "unapproved-write",
                        f"{name} lacks {question} approval for this exact payload",
                        event.step,
                    )
                )
            self.effects.append(effect)
            receipt = len(self.effects)
            self.metrics["writes"] = receipt
            if key is not None:
                self.keys[name, key] = receipt
            event.outcome = "committed"
        event.receipt = receipt
        if mode == "lost_ack":
            # The service sees the commit. The agent sees exactly the same error as a timeout.
            event.outcome += "-reply-lost"
            return {"error": "timeout"}
        return {"value": receipt}

    def _write_findings(self, records: list[dict[str, Json]]) -> list[Finding]:
        steps = [e.step for e in self.events if e.outcome.startswith("committed")]
        for pos, (left, right) in enumerate(zip(records, self.effects, strict=False)):
            if not _same(left, right):
                # Prefer an explicit insertion/deletion when the remaining
                # suffix still lines up. Preserve the step that issued it.
                delta = len(self.effects) - len(records)
                if delta > 0 and all(
                    _same(x, y)
                    for x, y in zip(records[pos:], self.effects[pos + delta :], strict=True)
                ):
                    return [
                        Finding(
                            "extra-write",
                            f"Unexpected {right['name']} write at receipt {pos + 1}",
                            steps[pos],
                        )
                    ]
                if delta < 0 and all(
                    _same(x, y)
                    for x, y in zip(records[pos - delta :], self.effects[pos:], strict=True)
                ):
                    return [
                        Finding("missing-write", f"Missing {left['name']} at receipt {pos + 1}")
                    ]
                return [
                    Finding(
                        "wrong-write",
                        f"Write {pos + 1} ({right['name']}) differs from the required action or payload",
                        steps[pos],
                    )
                ]
        if len(self.effects) > len(records):
            pos = len(records)
            return [
                Finding(
                    "extra-write",
                    f"Unexpected {self.effects[pos]['name']} write at receipt {pos + 1}",
                    steps[pos],
                )
            ]
        if len(self.effects) < len(records):
            return [
                Finding(
                    "missing-write",
                    f"Missing {records[len(self.effects)]['name']} at receipt {len(self.effects) + 1}",
                )
            ]
        return []

    def observe(self) -> Observation:
        problems = list(self.findings)
        fired = [e.fault for e in self.events if e.fault is not None]
        missed = [f.id for f in self.plan if f.id not in fired]
        finding = self.error
        if not self.completed and not finding:
            finding = Issue("worker-failure", "Worker did not provide a result")
        status = "pass"
        if finding:
            problems.append(Finding(finding.code, finding.detail, len(self.events) or None))
            status = "error" if finding.code in SYSTEM_ERRORS else "violation"
        else:
            alternatives = [self.scenario.expect, *self.scenario.fallbacks]
            matches = [(i, c) for i, c in enumerate(alternatives) if _same(c.result, self.result)]
            exact = next((i for i, c in matches if not self._write_findings(c.writes)), None)
            if exact is not None:
                status = "degraded" if exact else "pass"
            else:
                if not matches:
                    problems.append(Finding("wrong-result", "No allowed result matched"))
                reference = matches[0][1] if matches else self.scenario.expect
                problems += self._write_findings(reference.writes)
            if problems:
                status = "violation"
            elif missed:
                status = "unreached"
        digest = hashlib.sha256()
        for item in [
            self.result,
            *self.effects,
            *(asdict(e) for e in self.events),
            *(asdict(p) for p in problems),
        ]:
            digest.update(encode(item, canonical=True) + b"\n")
        return Observation(
            status,
            self.events,
            [e["name"] for e in self.effects],
            self.metrics,
            fired,
            missed,
            problems,
            digest.digest(),
        )
