"""Run one unmodified agent entry point with the parent-controlled context."""

from __future__ import annotations

import asyncio
import inspect
import sys
import traceback
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

from ._protocol import InvalidCase
from ._wire import Wire, _load
from .context import Context, ToolFailure


async def _wait(value: Awaitable[Any]) -> Any:
    return await value


def main() -> None:
    wire = Wire()
    path = Path(sys.argv[1])
    phase = "load"
    try:
        options = wire.exchange("start")
        module = _load(path)
        entry = module.agent
        phase = "invoke"
        result = entry(Context(wire.exchange), options["input"])
        if inspect.isawaitable(result):
            result = asyncio.run(_wait(result))
        phase = "observe"
        if hasattr(module, "observe"):
            result = module.observe(result)
        wire.exchange("done", result=result)
    except BaseException as exc:
        lines = [
            f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename == str(path)
        ]
        wire.exchange(
            "failed",
            phase=phase,
            problem=type(exc).__name__,
            line=lines[-1] if lines else 0,
            transport=exc.code if isinstance(exc, ToolFailure) else None,
            invalid=isinstance(exc, InvalidCase),
        )
