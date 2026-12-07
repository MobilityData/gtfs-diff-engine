"""Files for visualizing a diff, generated next to the diff output."""

from __future__ import annotations

from pathlib import Path

from ..feeds.sources import FeedHandle
from ..tracing import _trace
from .feeds import write_feeds_parquet

__all__ = ["generate_visualization_files"]


def generate_visualization_files(
    base_handle: FeedHandle, new_handle: FeedHandle, out_dir: Path
) -> None:
    """Write the visualization files under *out_dir*.

    For now: both feeds as Parquet, in ``feeds/base/`` and ``feeds/new/``.
    """
    _trace(f"Generating visualization files in {out_dir}...")
    written = write_feeds_parquet(base_handle, new_handle, out_dir)
    _trace(
        f"  wrote {len(written['base'])} base and {len(written['new'])} new "
        "file(s) as Parquet"
    )
