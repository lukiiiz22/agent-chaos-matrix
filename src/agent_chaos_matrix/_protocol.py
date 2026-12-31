"""Public case format and internal evidence objects. Only synthetic JSON goes on the wire."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

Json = Any
LABEL = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_./-]{0,95}")
MAX_BYTES = 1024 * 1024


class InvalidCase(ValueError):
    """The harness cannot meaningfully evaluate this case."""


def label(text: object) -> str:
    if not isinstance(text, str) or not LABEL.fullmatch(text):
        raise InvalidCase("Use a stable label of 1-96 letters, digits, dots, slashes, _ or -")
    return text


def validate(value: Json, depth: int = 0) -> None:
    # Avoid accidental conversion of tuples, dates and non-string keys in a JSON round trip.
    if depth > 64:
        raise InvalidCase("Values can be nested at most 64 levels deep")
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise InvalidCase("JSON object keys must be strings")
        for item in value.values():
            validate(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            validate(item, depth + 1)
    elif value is not None and type(value) not in (str, int, bool, float):
        raise InvalidCase("Expected a JSON value. Use observe(result) to project workflow outputs.")
    elif isinstance(value, float) and not math.isfinite(value):
        raise InvalidCase("Non-finite number")


def encode(value: Json, *, canonical: bool = False) -> bytes:
    validate(value)
    data = json.dumps(value, separators=(",", ":"), allow_nan=False, sort_keys=canonical).encode()
    if len(data) > MAX_BYTES:
        raise InvalidCase("Single message exceeds 1 MiB")
    return data


def _unique(items: list[tuple[str, Json]]) -> dict[str, Json]:
    out: dict[str, Json] = {}
    for key, value in items:
        if key in out:
            raise InvalidCase("Duplicate JSON object key")
        out[key] = value
    return out


@dataclass(frozen=True)
class Issue:
    code: str
    detail: str = ""
    path: str = ""
    expected: Json = None
    actual: Json = None
