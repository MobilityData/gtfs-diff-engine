"""Distances between points and lines, in metres, and drawing lines."""

from __future__ import annotations

import math

METERS_PER_DEGREE = 111_320
GRID_M = 100.0
# Points this far or more from the other line are treated as this far.
MAX_GAP_M = 5_000.0


def coord_sql(column: str, limit: float) -> str:
    """SQL for a latitude (*limit* 90) or longitude (180) column: NULL unless a
    number within the limit, so NaN or 1e30 cannot break the grid maths."""
    value = f"try_cast({column} AS DOUBLE)"
    return f"CASE WHEN abs({value}) <= {limit} THEN {value} END"


def sql_path(path: str) -> str:
    """*path* as an SQL string literal."""
    return "'" + str(path).replace("'", "''") + "'"


def line_gaps(coords, other) -> list[float]:
    """Metres from each point of *coords* to the nearest segment of *other*.

    Segments are indexed on a GRID_M grid, and each point searches rings of
    cells outwards until no nearer segment can be found (up to MAX_GAP_M).
    """
    k = math.cos(math.radians(coords[0][1])) * METERS_PER_DEGREE

    def xy(p):
        return p[0] * k, p[1] * METERS_PER_DEGREE

    segs = [(xy(a), xy(b)) for a, b in zip(other, other[1:], strict=False)]
    grid: dict[tuple[int, int], list[int]] = {}
    for i, ((ax, ay), (bx, by)) in enumerate(segs):
        for cx in range(int(min(ax, bx) // GRID_M), int(max(ax, bx) // GRID_M) + 1):
            for cy in range(int(min(ay, by) // GRID_M), int(max(ay, by) // GRID_M) + 1):
                grid.setdefault((cx, cy), []).append(i)

    def seg_dist(px, py, i):
        (ax, ay), (bx, by) = segs[i]
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = 0.0
        if length:
            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
        return math.hypot(px - ax - t * dx, py - ay - t * dy)

    out = []
    rings = int(MAX_GAP_M // GRID_M)
    for p in coords:
        px, py = xy(p)
        cx, cy = int(px // GRID_M), int(py // GRID_M)
        best = MAX_GAP_M
        for r in range(rings + 1):
            if best <= (r - 1) * GRID_M:
                break
            for x in range(cx - r, cx + r + 1):
                for y in (
                    (cy - r, cy + r)
                    if 0 < abs(x - cx) < r
                    else range(cy - r, cy + r + 1)
                ):
                    if max(abs(x - cx), abs(y - cy)) != r:
                        continue
                    for i in grid.get((x, y), ()):
                        best = min(best, seg_dist(px, py, i))
        out.append(best)
    return out


def densify(coords, step_m: float) -> list:
    """*coords* ([lon, lat] points) with points added so that no segment is
    longer than *step_m*."""
    if len(coords) < 2:
        return list(coords)
    k = math.cos(math.radians(coords[0][1])) * METERS_PER_DEGREE
    out = [coords[0]]
    for a, b in zip(coords, coords[1:], strict=False):
        dx, dy = b[0] - a[0], b[1] - a[1]
        parts = max(1, math.ceil(math.hypot(dx * k, dy * METERS_PER_DEGREE) / step_m))
        out.extend(
            [a[0] + dx * j / parts, a[1] + dy * j / parts] for j in range(1, parts)
        )
        out.append(b)
    return out


def far_sections(coords, other, min_gap_m: float, step_m: float) -> list[list]:
    """The stretches of the line *coords* at least *min_gap_m* from the line
    *other*, measured every *step_m* along it. Each stretch keeps one point on
    either side, so it joins the rest of the line."""
    if len(coords) < 2 or len(other) < 2:
        return []
    points = densify(coords, step_m)
    gaps = line_gaps(points, other)
    spans: list[tuple[int, int]] = []
    start = None
    for i, gap in enumerate([*gaps, 0.0]):
        if gap >= min_gap_m:
            if start is None:
                start = i
            continue
        if start is None:
            continue
        lo, hi = max(start - 1, 0), min(i, len(points) - 1)
        if spans and lo <= spans[-1][1]:
            spans[-1] = (spans[-1][0], hi)
        else:
            spans.append((lo, hi))
        start = None
    return [points[lo : hi + 1] for lo, hi in spans]


def simplify(coords, tolerance_m: float) -> list:
    """The points of *coords* ([lon, lat]) that keep the line within
    *tolerance_m* of the original (Douglas-Peucker)."""
    n = len(coords)
    if n < 3:
        return list(coords)
    k = math.cos(math.radians(coords[0][1])) * METERS_PER_DEGREE
    xs = [p[0] * k for p in coords]
    ys = [p[1] * METERS_PER_DEGREE for p in coords]
    keep = [False] * n
    keep[0] = keep[-1] = True
    limit = tolerance_m * tolerance_m
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = xs[a], ys[a]
        dx, dy = xs[b] - ax, ys[b] - ay
        length = dx * dx + dy * dy
        worst, at = limit, -1
        for i in range(a + 1, b):
            px, py = xs[i] - ax, ys[i] - ay
            if length:
                t = min(1.0, max(0.0, (px * dx + py * dy) / length))
                px, py = px - t * dx, py - t * dy
            d = px * px + py * py
            if d > worst:
                worst, at = d, i
        if at >= 0:
            keep[at] = True
            stack += [(a, at), (at, b)]
    return [p for p, kept in zip(coords, keep, strict=True) if kept]


def encode_polyline(coords) -> str:
    """*coords* ([lon, lat]) as a Google encoded polyline, precision 5."""
    out: list[str] = []
    last_lat = last_lon = 0
    for lon, lat in coords:
        lat_e5, lon_e5 = round(lat * 1e5), round(lon * 1e5)
        for delta in (lat_e5 - last_lat, lon_e5 - last_lon):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        last_lat, last_lon = lat_e5, lon_e5
    return "".join(out)
