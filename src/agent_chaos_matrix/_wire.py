"""Private worker. Executed in a new interpreter for every branch."""

from __future__ import annotations

import importlib.util
import json
import os
import queue
import sys
import threading
from pathlib import Path
from typing import Any

from ._protocol import InvalidCase, Json, encode


class Wire:
    def __init__(self) -> None:
        # Only these two private copies speak the protocol. Native libraries and
        # print() can write to the normal stdout without corrupting the exchange.
        self.reader = os.fdopen(os.dup(0), "rb")
        self.writer = os.fdopen(os.dup(1), "wb")
        with open(os.devnull, "r+b") as devnull:
            os.dup2(devnull.fileno(), 0)
            os.dup2(devnull.fileno(), 1)
        self.lock = threading.Lock()
        self.inbox: queue.SimpleQueue[bytes] | None = None
        if os.name == "nt":
            self.inbox = queue.SimpleQueue()
            threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        """Let a Windows interpreter behind a launcher notice cancellation between calls."""
        assert self.inbox is not None
        while True:
            line = self.reader.readline()
            if not line:
                os._exit(3)
            if line.rstrip() == b"!exit":
                os._exit(86)
            self.inbox.put(line)

    def exchange(self, kind: str, **data: Any) -> Json:
        message = encode(dict(kind=kind, **data))
        with self.lock:
            self.writer.write(message + b"\n")
            self.writer.flush()
            answer = self.inbox.get() if self.inbox is not None else self.reader.readline()
            if not answer:
                os._exit(3)
            return json.loads(answer)


def _load(path: Path) -> Any:
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("_acm_app", path)
    if spec is None or spec.loader is None:
        raise InvalidCase("No Python loader for the workflow")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
