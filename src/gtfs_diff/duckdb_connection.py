"""Opening DuckDB connections with the run's memory limit."""

from __future__ import annotations

import contextlib
import os
import tempfile
import uuid
from collections.abc import Iterator
from contextvars import ContextVar

_memory_limit: ContextVar[str | None] = ContextVar("duckdb_memory_limit", default=None)


@contextlib.contextmanager
def memory_limit(limit: str | None) -> Iterator[None]:
    """Cap each DuckDB connection opened in the block at *limit*, such as
    ``"2GB"``. ``None`` keeps DuckDB's default, 80% of the machine's memory.

    Raises:
        ValueError: DuckDB does not accept *limit*.
    """
    if limit is not None:
        import duckdb

        with duckdb.connect() as con:
            try:
                con.execute("SET memory_limit=?", [limit])
            except duckdb.Error as exc:
                raise ValueError(f"invalid DuckDB memory limit {limit!r}") from exc
    token = _memory_limit.set(limit)
    try:
        yield
    finally:
        _memory_limit.reset(token)


def connect():
    """A new in-memory DuckDB connection, capped at the memory limit in effect.

    It spills to a folder of its own under the spill base (see
    ``_resolve_spill_base``), which DuckDB creates only if it spills and removes
    on close.
    """
    import duckdb

    from .diff.duckdb_backend import _resolve_spill_base

    con = duckdb.connect()
    try:
        spill = os.path.join(
            _resolve_spill_base() or tempfile.gettempdir(),
            f"gtfs_duckdb_{uuid.uuid4().hex}",
        )
        con.execute("SET temp_directory=?", [spill])
        limit = _memory_limit.get()
        if limit is not None:
            con.execute("SET memory_limit=?", [limit])
    except Exception:
        con.close()
        raise
    return con


def reraise_out_of_memory(exc: BaseException) -> None:
    """Raise *exc* again if memory ran out, in DuckDB or in Python.

    Handlers that skip a step or fall back on an error call it first: going on
    would hide that the run needs more memory, and a fallback to the in-memory
    engine would need more still.
    """
    import duckdb

    if isinstance(exc, (MemoryError, duckdb.OutOfMemoryException)):
        raise exc
