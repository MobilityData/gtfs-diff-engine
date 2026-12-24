"""Tables for drawing routes and shapes, under ``analysis/``.

Built from the matcher's tables while they are open, so every ID pair comes
from the ID matching.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from ..duckdb_connection import reraise_out_of_memory
from ..geometry import encode_polyline, far_sections, simplify, sql_path
from ..write_failures import record_write_failure

ANALYSIS_DIR = "analysis"
# Lines are simplified this much before they are encoded.
SIMPLIFY_M = 4.0
# Distance between the points at which a line's gap to the other is measured.
SECTION_STEP_M = 20.0
FETCH_ROWS = 1_000

_NO_PAIRS = "(SELECT NULL::VARCHAR AS old_id, NULL::VARCHAR AS new_id WHERE false)"


def write_analysis_files(matcher, out_dir: Path) -> list[Path]:
    """Write ``shapes``, ``route_shapes`` and ``route_stops`` as Parquet in
    *out_dir*. A file that cannot be written is recorded and skipped. Returns
    the written paths."""
    con = matcher.con
    tables = {
        r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()
    }
    writers = [
        ("route_shapes", lambda: _route_shapes_sql(con, tables)),
        ("route_stops", lambda: _route_stops_sql(con, tables)),
    ]
    if "shape_change" in tables:
        writers.insert(0, ("shapes", lambda: _shapes_sql(con, matcher.shape_moved_m)))
    written = []
    for name, sql in writers:
        target = out_dir / f"{name}.parquet"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            con.execute(f"COPY ({sql()}) TO {sql_path(str(target))} (FORMAT parquet)")
        except Exception as exc:
            reraise_out_of_memory(exc)
            record_write_failure(
                target, repr(exc), f"  could not write {target} ({exc!r})"
            )
            with contextlib.suppress(OSError):
                target.unlink()
            continue
        written.append(target)
    return written


def _pairs(tables: set, kind: str) -> str:
    return f"pairs_{kind}" if f"pairs_{kind}" in tables else _NO_PAIRS


def _trip_tables(con, tables: set) -> None:
    """Tables analysis_old_trip and analysis_new_trip: each trip's route and
    shape as base and new IDs, and its new direction and headsign."""
    routes, shapes = _pairs(tables, "route"), _pairs(tables, "shape")
    con.execute(
        f"""
        CREATE TEMP TABLE IF NOT EXISTS analysis_old_trip AS
        SELECT t.trip_id, t.route_id AS base_route_id, r.new_id AS new_route_id,
               n.direction_id AS new_direction_id,
               n.trip_headsign AS new_trip_headsign,
               t.shape_id AS base_shape_id, s.new_id AS new_shape_id
        FROM old_trips t
        LEFT JOIN {_pairs(tables, "trip")} p ON p.old_id = t.trip_id
        LEFT JOIN new_trips n ON n.trip_id = p.new_id
        LEFT JOIN {routes} r ON r.old_id = t.route_id
        LEFT JOIN {shapes} s ON s.old_id = t.shape_id
        """
    )
    con.execute(
        f"""
        CREATE TEMP TABLE IF NOT EXISTS analysis_new_trip AS
        SELECT t.trip_id, r.old_id AS base_route_id, t.route_id AS new_route_id,
               t.direction_id AS new_direction_id,
               t.trip_headsign AS new_trip_headsign,
               s.old_id AS base_shape_id, t.shape_id AS new_shape_id
        FROM new_trips t
        LEFT JOIN {routes} r ON r.new_id = t.route_id
        LEFT JOIN {shapes} s ON s.new_id = t.shape_id
        """
    )


_GROUP = "base_route_id, new_route_id, new_direction_id, new_trip_headsign"


def _counted(rows: str, base_id: str, new_id: str) -> str:
    """*rows* (with a side column) counted per trip group and ID pair."""
    return f"""
        SELECT {_GROUP}, {base_id}, {new_id},
               count(*) FILTER (WHERE side = 'base') AS base_trips,
               count(*) FILTER (WHERE side = 'new') AS new_trips
        FROM ({rows})
        GROUP BY {_GROUP}, {base_id}, {new_id}
        ORDER BY coalesce(new_route_id, base_route_id), {_GROUP},
                 coalesce({new_id}, {base_id}), {base_id}, {new_id}
    """


def _route_shapes_sql(con, tables: set) -> str:
    _trip_tables(con, tables)
    return _counted(
        f"""SELECT {_GROUP}, base_shape_id, new_shape_id, 'base' AS side
            FROM analysis_old_trip
            UNION ALL
            SELECT {_GROUP}, base_shape_id, new_shape_id, 'new' AS side
            FROM analysis_new_trip""",
        "base_shape_id",
        "new_shape_id",
    )


def _route_stops_sql(con, tables: set) -> str:
    _trip_tables(con, tables)
    stops = _pairs(tables, "stop")
    calls = (
        "(SELECT DISTINCT trip_id, stop_id FROM {}_stop_times "
        "WHERE stop_id IS NOT NULL)"
    )
    return _counted(
        f"""SELECT {_GROUP}, c.stop_id AS base_stop_id, s.new_id AS new_stop_id,
                   'base' AS side
            FROM {calls.format("old")} c JOIN analysis_old_trip USING (trip_id)
            LEFT JOIN {stops} s ON s.old_id = c.stop_id
            UNION ALL
            SELECT {_GROUP}, s.old_id AS base_stop_id, c.stop_id AS new_stop_id,
                   'new' AS side
            FROM {calls.format("new")} c JOIN analysis_new_trip USING (trip_id)
            LEFT JOIN {stops} s ON s.new_id = c.stop_id""",
        "base_stop_id",
        "new_stop_id",
    )


def _shapes_sql(con, moved_m: float) -> str:
    """One row per shape, as the matcher classified it, with its lines."""
    lines = {}
    for side, where in (
        ("new", "true"),
        ("old", "change IN ('adjusted', 'rerouted', 'deleted')"),
    ):
        lines[side] = _lines(
            con, side, f"SELECT {side}_id FROM shape_change WHERE {where}"
        )
    rerouted = con.execute(
        "SELECT old_id, new_id FROM shape_change WHERE change = 'rerouted'"
    ).fetchall()
    full = {
        side: _points(con, side, [pair[i] for pair in rerouted])
        for i, side in enumerate(("old", "new"))
    }
    sections = []
    for old_id, new_id in rerouted:
        base, new = full["old"].get(old_id, []), full["new"].get(new_id, [])
        sections.append(
            (
                old_id,
                new_id,
                [_encode(s) for s in far_sections(new, base, moved_m, SECTION_STEP_M)],
                [_encode(s) for s in far_sections(base, new, moved_m, SECTION_STEP_M)],
            )
        )
    for side in ("old", "new"):
        con.execute(
            f"""CREATE OR REPLACE TEMP TABLE analysis_{side}_line AS
                SELECT unnest($ids::VARCHAR[]) AS shape_id,
                       unnest($lines::VARCHAR[]) AS line""",
            {"ids": list(lines[side]), "lines": list(lines[side].values())},
        )
    con.execute(
        """CREATE OR REPLACE TEMP TABLE analysis_sections AS
           SELECT unnest($old::VARCHAR[]) AS old_id,
                  unnest($new::VARCHAR[]) AS new_id,
                  unnest($added::VARCHAR[][]) AS added,
                  unnest($removed::VARCHAR[][]) AS removed""",
        {
            "old": [s[0] for s in sections],
            "new": [s[1] for s in sections],
            "added": [s[2] for s in sections],
            "removed": [s[3] for s in sections],
        },
    )
    return """
        SELECT c.old_id AS base_shape_id, c.new_id AS new_shape_id, c.change,
               round(c.dev_m, 1) AS deviation_m,
               o.line AS base_geom, n.line AS new_geom,
               coalesce(s.added, []::VARCHAR[]) AS added_sections,
               coalesce(s.removed, []::VARCHAR[]) AS removed_sections
        FROM shape_change c
        LEFT JOIN analysis_old_line o ON o.shape_id = c.old_id
        LEFT JOIN analysis_new_line n ON n.shape_id = c.new_id
        LEFT JOIN analysis_sections s
               ON s.old_id = c.old_id AND s.new_id = c.new_id
        ORDER BY coalesce(c.new_id, c.old_id), c.old_id
    """


def _encode(points) -> str:
    return encode_polyline(simplify(points, SIMPLIFY_M))


def _point_rows(con, side: str, ids_sql: str):
    """Each shape's points among *ids_sql*, in sequence order, in batches."""
    cursor = con.execute(
        f"""SELECT shape_id, list(lon ORDER BY seq), list(lat ORDER BY seq)
            FROM {side}_pts WHERE shape_id IN ({ids_sql}) GROUP BY shape_id"""
    )
    while rows := cursor.fetchmany(FETCH_ROWS):
        for shape_id, lons, lats in rows:
            yield shape_id, list(zip(lons, lats, strict=True))


def _lines(con, side: str, ids_sql: str) -> dict[str, str]:
    """{shape_id: simplified, encoded line} for the shapes of *ids_sql*."""
    return {
        shape_id: _encode(points)
        for shape_id, points in _point_rows(con, side, ids_sql)
    }


def _points(con, side: str, ids: list[str]) -> dict[str, list]:
    if not ids:
        return {}
    con.execute(
        "CREATE OR REPLACE TEMP TABLE analysis_ids AS "
        "SELECT unnest(?::VARCHAR[]) AS id",
        [ids],
    )
    return dict(_point_rows(con, side, "SELECT id FROM analysis_ids"))
