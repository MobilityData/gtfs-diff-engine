"""Output files a run could not write, for the manifest to list."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from .tracing import _trace


@dataclass(frozen=True)
class WriteFailure:
    """A file (or, for a whole step, a folder) that is missing or not this
    run's, and why."""

    path: Path
    error: str


_failures: ContextVar[list[WriteFailure] | None] = ContextVar(
    "write_failures", default=None
)


def record_write_failure(path: str | Path, error: str, message: str) -> None:
    """Trace *message* and, inside :func:`collect_write_failures`, keep *path*
    and *error*."""
    _trace(message)
    failures = _failures.get()
    if failures is not None:
        failures.append(WriteFailure(Path(path), error))


@contextlib.contextmanager
def collect_write_failures() -> Iterator[list[WriteFailure]]:
    """Yield the list that :func:`record_write_failure` fills inside the block."""
    failures: list[WriteFailure] = []
    token = _failures.set(failures)
    try:
        yield failures
    finally:
        _failures.reset(token)
