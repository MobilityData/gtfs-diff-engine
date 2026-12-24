"""manifest.json: the files of a run's output folder, written last."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..duckdb_connection import connect
from ..write_failures import WriteFailure
from .analysis import ANALYSIS_DIR
from .feeds import FEEDS_DIR

MANIFEST_NAME = "manifest.json"
# Bumped when the folder's layout or a file's columns change in a way readers
# must know about.
FORMAT_VERSION = 1

FULL_DIFF_DIR = "diffs"
ID_MATCHING_DIR = "id_matching"
# The folders of Parquet files a run writes. Each run clears them first, so
# they only hold its own files.
PARQUET_DIRS = (
    f"{FEEDS_DIR}/base",
    f"{FEEDS_DIR}/new",
    FULL_DIFF_DIR,
    ID_MATCHING_DIR,
    ANALYSIS_DIR,
)


def write_manifest(
    output_dir: str | Path,
    files: Iterable[str | Path] = (),
    failures: Iterable[WriteFailure] = (),
) -> Path:
    """Write ``manifest.json`` in *output_dir*, listing the Parquet files of
    :data:`PARQUET_DIRS` and *files* (paths of the run's other files, inside
    *output_dir*, such as the diff JSON) with their size, and the row count of
    each Parquet file; and, under ``errors``, *failures* (the run's
    ``write_failures``). A path in *failures* is not listed as a file.

    Call it after every other file is written: a reader that finds the
    manifest can read every file it lists, and the run is complete when
    ``errors`` is empty. It is written under another name, then renamed, so it
    is never seen half written.
    """
    output_dir = Path(output_dir).resolve()
    errors = sorted({(_relative(f.path, output_dir), f.error) for f in failures})
    failed = {path for path, _ in errors}
    paths = {Path(f).resolve() for f in files}
    for folder in PARQUET_DIRS:
        paths.update((output_dir / folder).glob("*.parquet"))

    entries: dict[str, dict] = {}
    with connect() as con:
        for path in sorted(paths):
            entry: dict = {"bytes": path.stat().st_size}
            if path.suffix == ".parquet":
                entry["rows"] = con.execute(
                    "SELECT num_rows FROM parquet_file_metadata(?)", [str(path)]
                ).fetchone()[0]
            entries[path.relative_to(output_dir).as_posix()] = entry
    for path in failed:
        entries.pop(path, None)

    manifest = {
        "format_version": FORMAT_VERSION,
        "engine_version": __version__,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": entries,
        "errors": [{"path": path, "error": error} for path, error in errors],
    }
    target = output_dir / MANIFEST_NAME
    staged = target.with_name(MANIFEST_NAME + ".tmp")
    staged.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(staged, target)
    return target


def _relative(path: Path, output_dir: Path) -> str:
    path = path.resolve()
    if path.is_relative_to(output_dir):
        return path.relative_to(output_dir).as_posix()
    return path.as_posix()
