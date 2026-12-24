"""Each feed's files as Parquet, under ``feeds/base/`` and ``feeds/new/``."""

from __future__ import annotations

import contextlib
from pathlib import Path

import duckdb

from ..duckdb_connection import connect, reraise_out_of_memory
from ..feeds.sources import FeedHandle, _materialized_path
from ..write_failures import record_write_failure

FEEDS_DIR = "feeds"

_CSV = (
    "read_csv(?, all_varchar=true, header=true, null_padding=true, "
    "delim=',', quote='\"', escape='\"', sample_size=-1{names})"
)


def write_feeds_parquet(
    base_handle: FeedHandle, new_handle: FeedHandle, out_dir: Path
) -> dict[str, list[Path]]:
    """Write every file of both feeds as ``<out_dir>/feeds/<side>/<name>.parquet``.

    Every column is text, as in the feed, with the header names stripped of
    the BOM and surrounding spaces. A file that cannot be read is recorded and
    skipped, so one bad file does not stop the others. Returns the written
    paths per side.
    """
    written: dict[str, list[Path]] = {}
    with connect() as con:
        if any(
            meta.url is not None
            for handle in (base_handle, new_handle)
            for meta in handle.meta.values()
        ):
            con.execute("INSTALL httpfs")
            con.execute("LOAD httpfs")
        for side, handle in (("base", base_handle), ("new", new_handle)):
            side_dir = out_dir / FEEDS_DIR / side
            side_dir.mkdir(parents=True, exist_ok=True)
            written[side] = []
            for name in sorted(handle.meta):
                target = side_dir / (Path(name).stem + ".parquet")
                try:
                    with _materialized_path(handle.meta[name]) as source:
                        if source is None:
                            continue
                        _write_parquet(con, source, target)
                except Exception as exc:
                    reraise_out_of_memory(exc)
                    record_write_failure(
                        target,
                        repr(exc),
                        f"  could not write {side} {name} as Parquet ({exc!r})",
                    )
                    with contextlib.suppress(OSError):
                        target.unlink()
                    continue
                written[side].append(target)
    return written


def _write_parquet(con: duckdb.DuckDBPyConnection, source: str, target: Path) -> None:
    """Copy the CSV at *source* (a path or URL) to the Parquet file *target*."""
    described = con.execute(
        f"DESCRIBE SELECT * FROM {_CSV.format(names='')}", [source]
    ).fetchall()
    names = [row[0].lstrip("\ufeff").strip() for row in described]
    # COPY cannot take its destination as a parameter.
    destination = str(target).replace("'", "''")
    con.execute(
        f"COPY (SELECT * FROM {_CSV.format(names=', column_names=?')}) "
        f"TO '{destination}' (FORMAT parquet)",
        [source, names],
    )
