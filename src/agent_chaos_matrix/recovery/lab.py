"""Test doubles for use inside the user's LangGraph factory."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from .model import InvalidCase, Json, label

if TYPE_CHECKING:
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

TAG = "_acm_prompt"


class Lab:
    """Injected into build(lab). Only the worker ever creates a live lab."""

    def __init__(
        self, saver: SqliteSaver | AsyncSqliteSaver, exchange: Callable[..., Json]
    ) -> None:
        self.saver = saver
        self._exchange = exchange

    def ask(self, name: str) -> Json:
        """A named LangGraph interrupt. Track which question actually consumed an answer."""
        from langgraph.types import interrupt

        response = interrupt({TAG: label(name)})
        if not isinstance(response, dict) or TAG not in response or "answer" not in response:
            raise InvalidCase("An instrumented prompt received an untagged answer")
        self._exchange("bind", name=name, source=label(response[TAG]))
        return response["answer"]

    def effect(self, name: str, payload: Json, *, key: str | None = None) -> int:
        """Simulate a committed write. Return the same receipt for a same-key retry."""
        if key is not None and (not isinstance(key, str) or not key):
            raise InvalidCase("An idempotency key must be a nonempty string or None")
        return int(self._exchange("effect", name=label(name), payload=payload, key=key))

    def lookup(self, name: str, *, key: str) -> int | None:
        """Return a prior receipt, if any, without attempting another write."""
        if not isinstance(key, str) or not key:
            raise InvalidCase("A lookup requires a nonempty string key")
        receipt = self._exchange("lookup", name=label(name), key=key)
        return None if receipt is None else int(receipt)

    def mark(self, name: str) -> None:
        """Expose an extra crash site, e.g. just after a local state transition."""
        self._exchange("mark", name=label(name))
