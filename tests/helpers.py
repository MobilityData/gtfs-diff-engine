"""Shared helper functions for building in-memory GTFS zip archives."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path


def make_gtfs_zip(files: dict[str, str]) -> bytes:
    """Build an in-memory GTFS zip archive from a {filename: csv_content} dict."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def write_zip(path: Path, files: dict[str, str]) -> Path:
    """Write a GTFS zip to *path* and return the path."""
    path.write_bytes(make_gtfs_zip(files))
    return path


def decode_polyline(text: str) -> list[tuple[float, float]]:
    """A Google encoded polyline as [(lon, lat)]."""
    values, value, shift = [], 0, 0
    for char in text:
        byte = ord(char) - 63
        value |= (byte & 0x1F) << shift
        shift += 5
        if byte < 0x20:
            values.append(~(value >> 1) if value & 1 else value >> 1)
            value, shift = 0, 0
    lat = lon = 0
    out = []
    for i in range(0, len(values), 2):
        lat, lon = lat + values[i], lon + values[i + 1]
        out.append((lon / 1e5, lat / 1e5))
    return out
