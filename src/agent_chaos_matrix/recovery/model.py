"""Public case format and internal evidence objects. Only synthetic JSON goes on the wire."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .._protocol import MAX_BYTES as MAX_BYTES
from .._protocol import InvalidCase as InvalidCase
from .._protocol import Issue as Issue
from .._protocol import Json as Json
from .._protocol import _unique
from .._protocol import encode as encode
from .._protocol import label as label


@dataclass(frozen=True)
class Case:
    """One old request and the human decisions available during its lifetime."""

    input: Json
    answers: dict[str, Json] = field(default_factory=dict)
    expect: dict[str, Json] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.input is None:
            raise InvalidCase("A null input is reserved for resuming interrupted work")
        if not isinstance(self.answers, dict):
            raise InvalidCase("answers must be an object keyed by prompt")
        for key in self.answers:
            label(key)
        if not isinstance(self.expect, dict) or self.expect.keys() - {
            "result",
            "effects",
            "prompts",
        }:
            raise InvalidCase("expect accepts only result, effects and prompts")
        effects = self.expect.get("effects", [])
        if not isinstance(effects, list):
            raise InvalidCase("expect.effects must be an ordered array")
        for row in effects:
            if not isinstance(row, dict) or row.keys() != {"name", "payload"}:
                raise InvalidCase("Each expected write needs name and payload")
            label(row["name"])
        prompts = self.expect.get("prompts", [])
        if not isinstance(prompts, list):
            raise InvalidCase("expect.prompts must be an array of labels")
        for prompt in prompts:
            label(prompt)
        encode([self.input, self.answers, self.expect])

    @classmethod
    def load(cls, path: str | Path) -> Case:
        with Path(path).open("rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise InvalidCase("Case exceeds 1 MiB")
        source = json.loads(data, object_pairs_hook=_unique)
        if (
            not isinstance(source, dict)
            or "input" not in source
            or source.keys() - {"input", "answers", "expect"}
        ):
            raise InvalidCase("Case needs input. Other supported fields are answers and expect.")
        return cls(**source)


@dataclass(frozen=True)
class Event:
    """An observation at the boundary between the worker and the supervisor."""

    kind: str
    name: str
    number: int | None = None
    source: str | None = None
    receipt: int | None = None

    @property
    def cut(self) -> str | None:
        if self.number is None:
            return None
        return f"{self.kind}:{self.name}#{self.number}"


@dataclass
class Run:
    """A complete logical history including any events that predate a crash."""

    events: list[Event] = field(default_factory=list)
    effects: list[dict[str, Json]] = field(default_factory=list)
    result: Json = None
    error: Issue | None = None
    versions: dict[str, str] = field(default_factory=dict)
    completed: bool = False

    @property
    def prompts(self) -> list[str]:
        return [e.name for e in self.events if e.kind == "ask"]

    @property
    def cuts(self) -> list[str]:
        return [key for event in self.events if (key := event.cut) is not None]


@dataclass
class Branch:
    run: Run
    issues: list[Issue]


@dataclass
class Trial:
    schedule: tuple[str, ...]
    attempt: int
    status: str
    prefix: list[Event]
    snapshot: str = ""
    storage: dict[str, int] = field(default_factory=dict)
    baseline: Branch | None = None
    candidate: Branch | None = None
    error: Issue | None = None

    @property
    def cut(self) -> str:
        return self.schedule[-1]


@dataclass
class Report:
    control: Run
    trials: list[Trial]
    issues: list[Issue] = field(default_factory=list)
    selected: list[str] = field(default_factory=list)

    depth: int = 1
    repeat: int = 1
    checkpoints: bool = False
    redeliver: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def exit_code(self) -> int:
        if self.issues or not self.trials or any(t.status == "inconclusive" for t in self.trials):
            return 2
        return int(any(t.status not in ("match", "repaired") for t in self.trials))

    def as_dict(self, *, values: bool = False) -> dict[str, Json]:
        from .render import to_dict

        return to_dict(self, values=values)

    def summary(self, *, values: bool = False) -> str:
        from .render import summary

        return summary(self, values=values)

    def html(self, *, values: bool = False) -> str:
        from .render import html_report

        return html_report(self, values=values)
