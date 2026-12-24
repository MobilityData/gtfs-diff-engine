"""A file's full diff (every row change, whatever the row-changes cap) as Parquet.

Written for visualizing the diff, by both engines, for each file in both feeds
with at least one row change (not for files added or deleted whole, nor files
not compared), to ``<full_diff_dir>/<file stem>.parquet``, one row per change:

* ``change_type``: ``added``, ``deleted`` or ``modified``.
* ``base_line`` / ``new_line``: the row's line in each feed (header is line
  1); ``NULL`` on the side the row is missing from.
* one column per primary-key column: the row's key as published in the base
  feed, or in the new feed for an added row.
* ``field`` / ``base_value`` / ``new_value``: for a modified row, one changed
  column and its values as published (a modified row with several changed
  columns has several rows); ``NULL`` for added and deleted rows, whose full
  values are in the feeds' Parquet.

Rows are staged as newline-delimited JSON (which keeps ``""`` apart from
``NULL``) and copied to Parquet by DuckDB, so the rows of a large file never
have to be held in memory.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from ..duckdb_connection import connect, reraise_out_of_memory
from ..write_failures import record_write_failure

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ..models import FieldChange

_FIXED_COLUMNS = {
    "change_type": "VARCHAR",
    "base_line": "BIGINT",
    "new_line": "BIGINT",
}
_CHANGE_COLUMNS = {
    "field": "VARCHAR",
    "base_value": "VARCHAR",
    "new_value": "VARCHAR",
}


def _q(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class FullDiffWriter:
    """Collects one file's row changes and writes them as Parquet.

    Use as a context manager: :meth:`write` copies what was collected (plus
    any *extra* SQL selects of the same columns) to the Parquet file, and the
    staging file is removed on exit either way.
    """

    def __init__(self, full_diff_dir: Path, file_name: str, pk_cols: list[str]):
        self.pk_cols = list(pk_cols)
        self.target = full_diff_dir / (Path(file_name).stem + ".parquet")
        full_diff_dir.mkdir(parents=True, exist_ok=True)
        fd, staging = tempfile.mkstemp(
            prefix=f".{self.target.stem}.", suffix=".ndjson", dir=full_diff_dir
        )
        self._staging = Path(staging)
        self._out = os.fdopen(fd, "w", encoding="utf-8")

    def __enter__(self) -> FullDiffWriter:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        """Remove the staging file (the Parquet file, if written, stays)."""
        self._out.close()
        with contextlib.suppress(OSError):
            self._staging.unlink()

    def _row(self, change_type, base_line, new_line, key, field=None, b=None, n=None):
        row = {"change_type": change_type, "base_line": base_line, "new_line": new_line}
        row.update(zip(self.pk_cols, key, strict=True))
        row.update(field=field, base_value=b, new_value=n)
        self._out.write(json.dumps(row, ensure_ascii=False))
        self._out.write("\n")

    def added(self, key: Iterable[str], new_line: int) -> None:
        self._row("added", None, new_line, tuple(key))

    def deleted(self, key: Iterable[str], base_line: int) -> None:
        self._row("deleted", base_line, None, tuple(key))

    def modified(
        self,
        key: Iterable[str],
        base_line: int,
        new_line: int,
        field_changes: Iterable[FieldChange],
    ) -> None:
        key = tuple(key)
        for fc in field_changes:
            self._row(
                "modified",
                base_line,
                new_line,
                key,
                fc.field,
                fc.base_value,
                fc.new_value,
            )

    def columns(self) -> dict[str, str]:
        """Every column of the Parquet file and its DuckDB type, in order."""
        return {
            **_FIXED_COLUMNS,
            **{c: "VARCHAR" for c in self.pk_cols},
            **_CHANGE_COLUMNS,
        }

    def write(self, con=None, extra: Iterable[str] = ()) -> Path | None:
        """Copy the collected rows, and the rows of each SQL select in *extra*
        (run on *con*, giving the same columns by name), to the Parquet file.

        A failure is recorded (see :mod:`gtfs_diff.write_failures`), leaves no
        Parquet file and returns ``None``, so it never fails the diff.
        """
        self._out.close()
        types = ", ".join(f"{_lit(c)}: {_lit(t)}" for c, t in self.columns().items())
        staged = (
            f"SELECT * FROM read_json({_lit(str(self._staging))}, "
            f"format='newline_delimited', columns={{{types}}})"
        )
        query = " UNION ALL BY NAME ".join([staged, *extra])
        try:
            if con is None:
                with connect() as own:
                    _copy(own, query, self.target)
            else:
                _copy(con, query, self.target)
        except Exception as exc:
            reraise_out_of_memory(exc)
            record_write_failure(
                self.target,
                repr(exc),
                f"  could not write the full diff to {self.target} ({exc!r})",
            )
            with contextlib.suppress(OSError):
                self.target.unlink()
            return None
        return self.target


def _copy(con, query: str, target: Path) -> None:
    # COPY cannot take its destination as a parameter.
    con.execute(f"COPY ({query}) TO {_lit(str(target))} (FORMAT parquet)")


def sql_unmatched(change_type: str, pk_cols: list[str], pk_join: str) -> str:
    """A DuckDB select giving the full-diff columns of the rows of ``new_t``
    (*change_type* ``added``) or ``base_t`` (``deleted``) with no row of the
    same key in the other table, in line order. *pk_join* compares ``b`` (a
    base_t row) with ``n`` (a new_t row)."""
    alias, table, other, other_alias = (
        ("n", "new_t", "base_t", "b")
        if change_type == "added"
        else ("b", "base_t", "new_t", "n")
    )
    line = f"{alias}.__line"
    base_line = line if change_type == "deleted" else "NULL::BIGINT"
    new_line = line if change_type == "added" else "NULL::BIGINT"
    keys = ", ".join(f"{alias}.{_q(c)} AS {_q(c)}" for c in pk_cols)
    nulls = ", ".join(f"NULL::VARCHAR AS {_q(c)}" for c in _CHANGE_COLUMNS)
    return (
        f"SELECT * FROM (SELECT {_lit(change_type)} AS change_type, "
        f"{base_line} AS base_line, {new_line} AS new_line, {keys}, {nulls} "
        f"FROM {table} {alias} WHERE NOT EXISTS "
        f"(SELECT 1 FROM {other} {other_alias} WHERE {pk_join}) "
        f"ORDER BY {line})"
    )
