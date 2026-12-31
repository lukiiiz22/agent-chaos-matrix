"""The adapter API. Mutations are simulated in the parent. Read handlers execute locally."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, ParamSpec

from ._protocol import InvalidCase, Json, label
from .spec import integer

P = ParamSpec("P")


class ToolFailure(Exception):
    """A simulated transport error. A timeout may have committed a write."""

    def __init__(self, code: str, retry_after_ms: int = 0):
        self.code = code
        self.retry_after_ms = retry_after_ms
        super().__init__(code)


class Context:
    def __init__(self, exchange: Callable[..., Json]):
        self._exchange = exchange

    def _request(
        self, operation: str, name: str, ms: int = 0, tokens: int = 0, **items: Any
    ) -> dict[str, Json]:
        reply: dict[str, Json] = self._exchange(
            "op",
            op=operation,
            name=label(name),
            ms=integer(ms, "ms"),
            tokens=integer(tokens, "tokens"),
            **items,
        )
        if "error" in reply:
            raise ToolFailure(reply["error"], reply.get("retry_after_ms", 0))
        return reply

    def read(self, name: str, reply: Json, *, ms: int = 0) -> Json:
        """Read a deterministic tool fixture."""
        return self._request("tool", name, ms, value=reply)["value"]

    def model(self, name: str, reply: Json, *, tokens: int = 0, ms: int = 0) -> Json:
        """A scripted model response with caller-supplied usage."""
        return self._request("model", name, ms, tokens, value=reply)["value"]

    def wrap(
        self,
        name: str,
        handler: Callable[P, Any],
        *,
        model: bool = False,
        awaitable: bool | None = None,
        ms: int = 0,
        tokens: int = 0,
    ) -> Callable[P, Any]:
        """Wrap a read-only tool or model. A substituted result bypasses the handler."""

        def before() -> dict[str, Json]:
            return self._request("model" if model else "tool", name, ms, tokens, delegate=True)

        # A callable SDK client may expose its coroutine on __call__. The
        # replacement must keep the same awaitable boundary as the real result.
        if awaitable is None:
            target: Any = handler
            while isinstance(target, functools.partial):
                target = target.func
            awaitable = inspect.iscoroutinefunction(target) or inspect.iscoroutinefunction(
                target.__call__
            )
        if awaitable:

            @functools.wraps(handler)
            async def asynchronous(*args: P.args, **kwargs: P.kwargs) -> Any:
                reply = before()
                if "value" in reply:
                    return reply["value"]
                return await handler(*args, **kwargs)

            return asynchronous

        @functools.wraps(handler)
        def synchronous(*args: P.args, **kwargs: P.kwargs) -> Any:
            reply = before()
            if "value" in reply:
                return reply["value"]
            return handler(*args, **kwargs)

        return synchronous

    def write(self, name: str, payload: Json, *, key: str | None = None, ms: int = 0) -> int:
        if key is not None and (not isinstance(key, str) or not key):
            raise InvalidCase("Provide a nonempty idempotency key or None")
        return int(self._request("write", name, ms, payload=payload, key=key)["value"])

    def lookup(self, name: str, *, key: str, ms: int = 0) -> Json:
        """Read the fake service's prior receipt. Address faults as lookup.<name>."""
        if not isinstance(key, str) or not key:
            raise InvalidCase("A lookup requires a key")
        result = self._request("lookup", "lookup." + label(name), ms, service=name, key=key)[
            "value"
        ]
        return result

    def approve(self, name: str, subject: Json, *, ms: int = 0) -> bool:
        return bool(self._request("approval", name, ms, subject=subject)["value"])

    def handoff(self, name: str, message: Json, *, ms: int = 0) -> list[Json]:
        responses: list[Json] = self._request("handoff", name, ms, value=message)["value"]
        return responses

    def wait(self, ms: int) -> None:
        """Advance virtual time without sleeping."""
        self._request("wait", "wait", ms)
