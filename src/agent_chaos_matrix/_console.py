"""CLI progress and atomic output for both engines."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path


def _save(path: Path, body: str, force: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_text(body, encoding="utf-8")
        if force:
            temp.replace(path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class _Progress:
    def __init__(self, policy: str) -> None:
        self.tty = sys.stderr.isatty()
        self.enabled = policy == "always" or (policy == "auto" and self.tty)
        self.width = 0

    def __call__(self, message: str) -> None:
        if not self.enabled:
            return
        if self.tty:
            width = max(1, shutil.get_terminal_size().columns - 1)
            text = ("Agent Chaos Matrix | " + message)[:width]
            print("\r" + text.ljust(min(self.width, width)), end="", file=sys.stderr, flush=True)
            self.width = len(text)
        else:
            print(message, file=sys.stderr, flush=True)

    def clear(self) -> None:
        if self.width:
            print("\r" + " " * self.width + "\r", end="", file=sys.stderr, flush=True)
