"""Private worker. Executed in a new interpreter for every branch."""

from __future__ import annotations

import asyncio
import inspect
import platform
import sqlite3
import sys
import traceback
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .._wire import Wire, _load
from .lab import TAG, Lab
from .model import InvalidCase, Json, label


def _question(value: Json) -> tuple[str, bool]:
    if isinstance(value, dict) and TAG in value:
        return label(value[TAG]), True
    if isinstance(value, dict):
        value = value.get("key")
    return label(value), False


class Driver:
    def __init__(self, wire: Wire, options: dict[str, Json], module: Any) -> None:
        self.wire = wire
        self.options = options
        self.module = module
        self.result: Json = None
        self.phase = "build"
        self.config = {"configurable": {"thread_id": "recovery"}}

    def _saved(self, saved: Any) -> None:
        if self.options["checkpoints"]:
            space = saved.get("configurable", {}).get("checkpoint_ns", "")
            self.wire.exchange("checkpoint", name="nested" if space else "root")

    def _start(self, app: Any, saver: Any) -> Json:
        from langgraph.types import Command

        # LangGraph may clone the saver for serialization settings.
        actual = getattr(app, "checkpointer", None)
        if not isinstance(actual, type(saver)) or actual.conn is not saver.conn:
            raise InvalidCase("build(lab) must return a graph using checkpointer=lab.saver")
        self.phase = "invoke"
        if not self.options["resume"]:
            return self.options["input"]
        if self.options["pending"]:
            return Command(resume=self.options["answer"])
        return None

    def _next(self, result: Any) -> Any:
        from langgraph.types import Command

        pending = result.get("__interrupt__") if isinstance(result, dict) else None
        if not pending:
            self.phase = "observe"
            if hasattr(self.module, "observe"):
                result = self.module.observe(result)
            self.result = result
            return None
        # Deliver exactly one decision at a time. A parallel batch is ordered
        # by its stable business labels, never by scheduler or random id.
        questions = [(*_question(item.value), item.id) for item in pending]
        if len({q[0] for q in questions}) != len(questions):
            raise InvalidCase("Concurrent prompts require distinct labels")
        name, tagged, interrupt_id = min(questions)
        address = interrupt_id if len(questions) > 1 else None
        return Command(resume=self.wire.exchange("ask", name=name, tagged=tagged, address=address))

    def sync(self) -> None:
        from langgraph.checkpoint.sqlite import SqliteSaver

        driver = self

        class WatchedSaver(SqliteSaver):
            def put(self, *args: Any, **kwargs: Any) -> Any:
                saved = super().put(*args, **kwargs)
                driver._saved(saved)
                return saved

        with closing(sqlite3.connect("state.sqlite", check_same_thread=False)) as connection:
            saver = WatchedSaver(connection)
            app = self.module.build(Lab(saver, self.wire.exchange))
            value = self._start(app, saver)
            while True:
                value = self._next(app.invoke(value, self.config, durability="sync"))
                if value is None:
                    return

    async def asynchronous(self) -> None:
        import aiosqlite
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        driver = self

        class WatchedSaver(AsyncSqliteSaver):
            async def aput(self, *args: Any, **kwargs: Any) -> Any:
                saved = await super().aput(*args, **kwargs)
                driver._saved(saved)
                return saved

        async with aiosqlite.connect("state.sqlite") as connection:
            saver = WatchedSaver(connection)
            app = await self.module.build(Lab(saver, self.wire.exchange))
            value = self._start(app, saver)
            while True:
                value = self._next(await app.ainvoke(value, self.config, durability="sync"))
                if value is None:
                    return


def main() -> None:
    wire = Wire()
    path = Path(sys.argv[1])
    driver = None
    try:
        options = wire.exchange(
            "start",
            versions={
                "python": platform.python_version(),
                "langgraph": version("langgraph"),
                "langgraph-checkpoint-sqlite": version("langgraph-checkpoint-sqlite"),
                "sqlite": sqlite3.sqlite_version,
            },
        )
        driver = Driver(wire, options, _load(path))
        if inspect.iscoroutinefunction(driver.module.build):
            asyncio.run(driver.asynchronous())
        else:
            driver.sync()
        wire.exchange("done", result=driver.result)
    except BaseException as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        lines = [frame.lineno for frame in frames if frame.filename == str(path)]
        # Only harness validation errors have safe, static descriptions.
        local = Path(frames[-1].filename) if frames else None
        hint = ""
        if isinstance(exc, InvalidCase) and local and local.parent == Path(__file__).parent:
            hint = str(exc)
        wire.exchange(
            "error",
            phase=driver.phase if driver else "import",
            problem=type(exc).__name__,
            line=lines[-1] if lines else None,
            invalid=isinstance(exc, InvalidCase),
            hint=hint,
        )


if __name__ == "__main__":
    main()
