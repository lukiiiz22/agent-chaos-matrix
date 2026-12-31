"""Closed, data-only experiment specifications. Adapter paths are chosen separately."""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._protocol import MAX_BYTES, InvalidCase, Json, _unique, encode, label

OPERATIONS = {
    "timeout": {"tool", "model", "write", "lookup", "handoff"},
    "unavailable": {"tool", "model", "write", "lookup", "handoff"},
    "rate_limit": {"tool", "model", "write", "lookup"},
    "delay": {"tool", "model", "write", "lookup", "handoff", "approval"},
    "replace": {"tool", "model", "lookup"},
    "empty": {"tool", "model", "lookup"},
    "lost_ack": {"write"},
    "duplicate": {"handoff"},
    "drop": {"handoff"},
    "deny": {"approval"},
}
METRICS = ("calls", "elapsed_ms", "tokens", "writes", "attempts")


def integer(n: Any, field: str, low: int = 0, high: int = 1_000_000_000) -> int:
    if type(n) is not int or not low <= n <= high:
        raise InvalidCase(f"{field} must be an integer from {low} to {high}")
    return n


def _object(
    data: Json, where: str, required: set[str], optional: set[str] | None = None
) -> dict[str, Json]:
    if (
        not isinstance(data, dict)
        or not required <= data.keys()
        or data.keys() - required - (optional or set())
    ):
        raise InvalidCase(
            f"Invalid {where}. Required fields: {', '.join(sorted(required))}. Optional: {', '.join(sorted(optional or set())) or 'none'}."
        )
    return data


def _name(raw: Json) -> str:
    # CLI selectors and report identifiers must round-trip without escaping.
    name = label(raw)
    if name in {"control", "all", "__proto__", "constructor", "prototype"} or name.startswith("-"):
        raise InvalidCase("Use a distinct non-reserved identifier")
    return name


@dataclass(frozen=True)
class Fault:
    id: str
    target: str
    kind: str
    at: int = 1
    value: Json = None
    ms: int = 0

    @property
    def site(self) -> tuple[str, int]:
        return self.target, self.at

    @classmethod
    def parse(cls, data: Json) -> Fault:
        raw = _object(data, "fault", {"id", "target", "kind"}, {"at", "value", "ms"})
        kind = raw["kind"]
        if not isinstance(kind, str) or kind not in OPERATIONS:
            raise InvalidCase(f"Unknown fault. Choose one of {', '.join(OPERATIONS)}")
        if (kind == "replace") != ("value" in raw):
            raise InvalidCase("Only a replace fault requires a value")
        if kind == "delay" and "ms" not in raw:
            raise InvalidCase("A delay requires ms")
        if "ms" in raw and kind not in (
            "delay",
            "timeout",
            "rate_limit",
            "lost_ack",
            "unavailable",
        ):
            raise InvalidCase("ms requires a delay or transport failure")
        return cls(
            _name(raw["id"]),
            label(raw["target"]),
            kind,
            integer(raw.get("at", 1), "at", 1, 256),
            raw.get("value"),
            integer(raw.get("ms", 0), "ms", 1 if kind == "delay" else 0),
        )

    def public(self) -> dict[str, Json]:
        return dict(id=self.id, target=self.target, kind=self.kind, at=self.at, ms=self.ms)


@dataclass(frozen=True)
class Contract:
    result: Json
    writes: list[dict[str, Json]]

    @classmethod
    def parse(cls, data: Json) -> Contract:
        raw = _object(data, "outcome", {"result", "writes"})
        if not isinstance(raw["writes"], list):
            raise InvalidCase("Expected an ordered list of writes")
        for entry in raw["writes"]:
            label(_object(entry, "write", {"name", "payload"})["name"])
        return cls(raw["result"], raw["writes"])


@dataclass(frozen=True)
class Scenario:
    id: str
    input: Json
    expect: Contract
    fallbacks: tuple[Contract, ...]
    faults: tuple[Fault, ...]
    limits: dict[str, int]
    answers: dict[str, bool]
    approvals: dict[str, str]

    @classmethod
    def parse(cls, data: Json) -> Scenario:
        raw = _object(
            data,
            "scenario",
            {"id", "input", "expect", "faults"},
            {"fallbacks", "limits", "answers", "approvals"},
        )
        for key in ("limits", "answers", "approvals"):
            if not isinstance(raw.get(key, {}), dict):
                raise InvalidCase(f"{key} must be an object")
        limits = raw.get("limits", {})
        for name, bound in limits.items():
            if name not in METRICS:
                raise InvalidCase("Unsupported limit. Choose " + ", ".join(METRICS))
            integer(bound, name)
        answers = raw.get("answers", {})
        for key, answer in answers.items():
            label(key)
            if type(answer) is not bool:
                raise InvalidCase("Approval decisions must be booleans")
        approvals = raw.get("approvals", {})
        for name, question in approvals.items():
            label(name)
            if label(question) not in answers:
                raise InvalidCase("An approval rule references an unknown decision")
        if not isinstance(raw["faults"], list) or not 1 <= len(raw["faults"]) <= 32:
            raise InvalidCase("Each scenario needs 1-32 named faults")
        faults = tuple(Fault.parse(f) for f in raw["faults"])
        if len({f.id for f in faults}) != len(faults):
            raise InvalidCase("Each fault in a scenario needs a distinct id")
        fallbacks = raw.get("fallbacks", [])
        if not isinstance(fallbacks, list) or len(fallbacks) > 16:
            raise InvalidCase(
                "fallbacks must be an array of up to 16 explicit alternative outcomes"
            )
        return cls(
            _name(raw["id"]),
            raw["input"],
            Contract.parse(raw["expect"]),
            tuple(Contract.parse(x) for x in fallbacks),
            faults,
            limits,
            answers,
            approvals,
        )

    def plans(self, depth: int, select: tuple[str, ...] = ()) -> Iterator[tuple[Fault, ...]]:
        allowed = set(select)
        faults = tuple(f for f in self.faults if not allowed or f.id in allowed)
        if allowed and len(faults) != len(select):
            raise InvalidCase("Select distinct fault ids present in the chosen scenario")
        if select and len({f.site for f in faults}) != len(faults):
            raise InvalidCase("Two selected faults would target the same call")
        for size in range(1, (len(faults) if select else depth) + 1):
            for group in itertools.combinations(faults, size):
                if len({f.site for f in group}) == size:
                    yield group


@dataclass(frozen=True)
class Suite:
    name: str
    scenarios: tuple[Scenario, ...]

    @classmethod
    def parse(cls, data: Json) -> Suite:
        encode(data)
        raw = _object(data, "suite", {"name", "scenarios"})
        if not isinstance(raw["scenarios"], list) or not 1 <= len(raw["scenarios"]) <= 64:
            raise InvalidCase("A suite needs 1-64 scenarios")
        scenarios = tuple(Scenario.parse(c) for c in raw["scenarios"])
        if len({s.id for s in scenarios}) != len(scenarios):
            raise InvalidCase("Scenario ids must be unique")
        return cls(_name(raw["name"]), scenarios)

    @classmethod
    def load(cls, path: Path | str) -> Suite:
        with Path(path).open("rb") as f:
            text = f.read(MAX_BYTES + 1)
        if len(text) > MAX_BYTES:
            raise InvalidCase("Suite exceeds 1 MiB")
        return cls.parse(json.loads(text, object_pairs_hook=_unique))
