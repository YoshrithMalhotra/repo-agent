"""Append-only JSONL trace of a run: every model response and tool result.

Traces are the raw material for evals later: replay, failure analysis, cost breakdowns.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


class Trace:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("a", encoding="utf-8")

    def write(self, record: dict) -> None:
        self._file.write(json.dumps({"ts": time.time(), **record}, default=str) + "\n")
        self._file.flush()

    def close(self) -> None:
        self._file.close()


class NullTrace(Trace):
    def __init__(self):  # noqa: D107 - intentionally skips opening a file
        pass

    def write(self, record: dict) -> None:
        pass

    def close(self) -> None:
        pass
