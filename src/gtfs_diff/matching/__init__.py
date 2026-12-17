"""Content-based ID matching between two feeds.

Pairs agencies, stops, routes, services, trips and shapes by what they are rather
than by their IDs, so a renamed or regenerated ID is diffed as the same entity.
Trips pair on equal stops and times under a series of signatures, kept only
when a relaxed signature is unique on both sides, then on times that moved up
to a threshold. Everything else is paired from the trip pairs or from its own
content, then by ID for whatever is left (trips excepted). See
docs/id_matching.md.

Each kind lives in its own module: entities.py (agencies, stops, routes,
services), trips.py and shapes.py, on top of core.py.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from ..duckdb_connection import connect
from ..feeds.csv_utils import _is_url
from ..highlights import find_highlights
from ..tracing import _trace
from ..visualization.analysis import write_analysis_files
from .core import (
    DEFAULT_SHAPE_TOLERANCE_M,
    DEFAULT_TRIP_MAX_SHIFT_MIN,
    DEFAULT_TRIP_MIN_SHARED_STOPS,
    ID_COLUMNS,
    MATCH_COLUMNS,
    FileTranslation,
    MatcherBase,
    MatchResult,
    ShapeChange,
)
from .entities import EntitiesMixin
from .shapes import ShapesMixin
from .trips import TripsMixin, shift_steps

__all__ = [
    "DEFAULT_SHAPE_TOLERANCE_M",
    "DEFAULT_TRIP_MAX_SHIFT_MIN",
    "DEFAULT_TRIP_MIN_SHARED_STOPS",
    "ID_COLUMNS",
    "MATCH_COLUMNS",
    "FileTranslation",
    "MatchResult",
    "ShapeChange",
    "match_feeds",
    "shift_steps",
]


class _Matcher(EntitiesMixin, TripsMixin, ShapesMixin, MatcherBase):
    def run(self, shape_geometry: bool) -> None:
        start = time.monotonic()
        for side in ("old", "new"):
            for name, columns in MATCH_COLUMNS.items():
                self.load(side, name, columns)
        _trace(f"  [matching] loaded in {time.monotonic() - start:.1f}s")

        if self.has("agency.txt"):
            self.timed("agency", self.match_agencies)
        if self.has("stops.txt"):
            self.timed("stop", self.match_stops)
        trips = self.has("trips.txt", "stop_times.txt")
        if trips:
            self.timed("trip", self.match_trips)
            if self.shifts is not None:
                self.result.summary["trip"]["time_shift"] = self.shifts
            if self.stop_changes is not None:
                self.result.summary["trip"]["shared_stops"] = self.stop_changes
            self.result.summary["trip"]["renumbered_stops"] = self.renumbered
        if self.has("routes.txt"):
            self.timed("route", lambda: self.match_routes(trips))
        if self.has("trips.txt") and self.has_calendar():
            self.timed("service", lambda: self.match_services(trips))
        if self.has("shapes.txt"):
            self.timed("shape", lambda: self.match_shapes(trips, shape_geometry))
            self.result.summary["shape"]["changes"] = self.shape_counts


def match_feeds(
    base_paths: dict[str, str],
    new_paths: dict[str, str],
    shape_geometry: bool = False,
    spill_dir: str | None = None,
    trip_max_shift_min: float = DEFAULT_TRIP_MAX_SHIFT_MIN,
    highlights: dict | None = None,
    trip_min_shared_stops: float = DEFAULT_TRIP_MIN_SHARED_STOPS,
    shape_tolerance_m: float = DEFAULT_SHAPE_TOLERANCE_M,
    id_matching_dir: str | Path | None = None,
    analysis_dir: str | Path | None = None,
) -> MatchResult:
    """Match the entities of two feeds given ``{file name: path or URL}`` per side.

    Kinds whose files are missing on either side are left out, so the diff keys
    them by ID. Trips whose times moved by up to *trip_max_shift_min* minutes
    are paired too (0 turns that off), and so are trips sharing at least
    *trip_min_shared_stops* of their stops (1 turns that off). Shapes whose
    lines stay within *shape_tolerance_m* of each other are unchanged. With
    *shape_geometry*, the result also lists every changed shape with its points.
    With *highlights* (the keyword arguments of
    :func:`gtfs_diff.highlights.find_highlights`), it also has the notable
    highlights.
    With *id_matching_dir*, every ID of each kind and how it was
    matched is written there as Parquet (see ``MatcherBase.export_id_matching``);
    if matching fails, the files written are removed. With *analysis_dir*, the
    tables for drawing routes and shapes are written there (see
    :func:`gtfs_diff.visualization.analysis.write_analysis_files`).
    """
    workdir = tempfile.mkdtemp(prefix="gtfs_match_", dir=spill_dir)
    result = MatchResult(workdir=workdir)
    con = connect()
    try:
        con.execute("SET temp_directory=?", [str(Path(workdir) / "spill")])
        if any(_is_url(p) for p in [*base_paths.values(), *new_paths.values()]):
            con.execute("INSTALL httpfs")
            con.execute("LOAD httpfs")
        matcher = _Matcher(
            con,
            result,
            base_paths,
            new_paths,
            trip_max_shift_min,
            trip_min_shared_stops,
        )
        # Shapes moved this far are 'rerouted', matching the shape_moved highlight.
        if highlights is not None:
            matcher.shape_moved_m = highlights["shape_moved_m"]
        matcher.shape_tolerance_m = shape_tolerance_m
        if id_matching_dir is not None:
            matcher.id_matching_dir = Path(id_matching_dir)
        matcher.run(shape_geometry)
        if highlights is not None:
            start = time.monotonic()
            result.highlights = find_highlights(matcher, **highlights)
            _trace(
                f"  [matching] {len(result.highlights):,} notable highlights "
                f"in {time.monotonic() - start:.1f}s"
            )
        if analysis_dir is not None:
            start = time.monotonic()
            written = write_analysis_files(matcher, Path(analysis_dir))
            _trace(
                f"  [matching] {len(written)} analysis file(s) "
                f"in {time.monotonic() - start:.1f}s"
            )
    except Exception:
        # The diff then compares by ID: leave no ID matching behind.
        for path in result.id_matching_files.values():
            Path(path).unlink(missing_ok=True)
        result.close()
        raise
    finally:
        con.close()
    return result
