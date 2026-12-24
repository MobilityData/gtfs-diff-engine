"""Click-based CLI entry point for gtfs-diff."""

import json
import sys
from datetime import datetime
from pathlib import Path

import click

from gtfs_diff.diff.run import diff_json, run_diff
from gtfs_diff.feeds.csv_utils import _is_url
from gtfs_diff.gtfs_definitions import DEFAULT_ID_CHURN_THRESHOLD
from gtfs_diff.highlights import (
    DEFAULT_FARE_CHANGED_PCT,
    DEFAULT_SHAPE_MOVED_M,
    DEFAULT_STOP_MOVED_M,
)
from gtfs_diff.matching import (
    DEFAULT_SHAPE_TOLERANCE_M,
    DEFAULT_TRIP_MAX_SHIFT_MIN,
    DEFAULT_TRIP_MIN_SHARED_STOPS,
)
from gtfs_diff.report.html import HTML_ROW_CAP, render_html
from gtfs_diff.visualization.manifest import write_manifest

# Above the column count of any GTFS file, so a capped file can still show
# modified rows for every changed column.
MIN_CAP = 100


def _check_cap(value: int | None) -> int | None:
    if value is not None and value != 0 and value < MIN_CAP:
        raise click.BadParameter(f"must be 0 or at least {MIN_CAP}, got {value}.")
    return value


@click.command()
@click.version_option(package_name="gtfs-diff-engine", prog_name="gtfs-diff-engine")
@click.argument("base_feed", type=str)
@click.argument("new_feed", type=str)
@click.option(
    "--files",
    default=None,
    metavar="NAMES",
    help=(
        "Comma-separated list of GTFS files to compare, e.g. "
        "'stops.txt,trips.txt'. Optional: for folder URLs, omitting it "
        "probes all known GTFS files; for local feeds it restricts the comparison."
    ),
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    default=None,
    help=(
        "Write the JSON to FILE in --output-dir instead of stdout. FILE is a "
        "name inside --output-dir."
    ),
)
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path, file_okay=False),
    default=Path("output"),
    show_default=True,
    help=("Folder for every file the run writes"),
)
@click.option(
    "--cap",
    "-c",
    type=int,
    default=None,
    callback=lambda _ctx, _param, value: _check_cap(value),
    help=(
        f"Max row changes per file: 0 omits row-level detail, otherwise at "
        f"least {MIN_CAP}, so every changed column can have examples."
    ),
)
@click.option(
    "--pretty/--no-pretty", default=True, help="Pretty-print JSON (default: --pretty)."
)
@click.option(
    "--base-downloaded-at",
    default=None,
    help="ISO 8601 datetime for when base was downloaded.",
)
@click.option(
    "--new-downloaded-at",
    default=None,
    help="ISO 8601 datetime for when new was downloaded.",
)
@click.option(
    "--id-churn-threshold",
    type=click.FloatRange(0.0, 1.0),
    default=DEFAULT_ID_CHURN_THRESHOLD,
    show_default=True,
    help=(
        "Primary-key churn ratio (0.0-1.0) above which a file is reported as "
        "not_compared instead of diffed (detects regenerated ids)."
    ),
)
@click.option(
    "--id-churn-threshold-for",
    type=(str, click.FloatRange(0.0, 1.0)),
    multiple=True,
    metavar="FILENAME RATIO",
    help=(
        "Per-file id-churn threshold override; repeatable. Takes precedence "
        "over --id-churn-threshold. Example: "
        "--id-churn-threshold-for shapes.txt 0.95"
    ),
)
@click.option(
    "--large-file-threshold-mb",
    type=click.FloatRange(0.0),
    default=50.0,
    show_default=True,
    help=(
        "Files whose larger side is at least this many megabytes are diffed "
        "with the built-in DuckDB backend (lower memory for very large files). "
        "Use --no-duckdb to always use the in-memory engine."
    ),
)
@click.option(
    "--no-duckdb",
    is_flag=True,
    default=False,
    help="Disable the DuckDB backend; always use the in-memory engine.",
)
@click.option(
    "--column-stats/--no-column-stats",
    default=True,
    help=(
        "Include per-column modification counts and percentages in each "
        "modified file's stats (default: on). The file-level "
        "rows_changed_percentage is always computed."
    ),
)
@click.option(
    "--id-matching/--no-id-matching",
    default=True,
    help=(
        "Match agencies, stops, routes, services, trips and shapes by content "
        "before comparing rows, so renamed or regenerated IDs are diffed as the "
        "same entity (default: on). Writes how each kind was matched to "
        "<output name>.matching.json in --output-dir. See docs/id_matching.md."
    ),
)
@click.option(
    "--trip-max-shift",
    "trip_max_shift",
    type=click.FloatRange(0.0),
    default=DEFAULT_TRIP_MAX_SHIFT_MIN,
    show_default=True,
    metavar="MINUTES",
    help=(
        "With --id-matching, also pair trips whose times moved by at most this "
        "many minutes at every stop, tried in 5-minute steps. 0 pairs only "
        "trips with identical times."
    ),
)
@click.option(
    "--trip-min-shared-stops",
    type=click.FloatRange(0.0, 1.0),
    default=DEFAULT_TRIP_MIN_SHARED_STOPS,
    show_default=True,
    metavar="SHARE",
    help=(
        "With --id-matching, also pair trips that share at least this share of "
        "their stops (0.9 = 90%, counted on the longer trip), with the same "
        "route, direction and days. 1 turns this off."
    ),
)
@click.option(
    "--include-key-changes",
    is_flag=True,
    default=False,
    help=(
        "With --id-matching, report a matched row whose key changed (a new "
        "trip_id, stop_id, shape_id...) as a change of its key columns, in "
        "every file. Off by default: a regenerated ID alone is not a change."
    ),
)
@click.option(
    "--as-of",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    default=None,
    metavar="YYYY-MM-DD",
    help=(
        "Notable highlights: report service days without trips from this date "
        "on (YYYY-MM-DD). Default: today."
    ),
)
@click.option(
    "--highlight-stop-moved-m",
    type=click.FloatRange(0.0),
    default=DEFAULT_STOP_MOVED_M,
    show_default=True,
    metavar="METRES",
    help="Notable highlights: report stops that moved at least this far.",
)
@click.option(
    "--highlight-shape-moved-m",
    type=click.FloatRange(0.0),
    default=DEFAULT_SHAPE_MOVED_M,
    show_default=True,
    metavar="METRES",
    help="Notable highlights: report shapes that moved at least this far.",
)
@click.option(
    "--highlight-fare-changed-pct",
    type=click.FloatRange(0.0),
    default=DEFAULT_FARE_CHANGED_PCT,
    show_default=True,
    metavar="PERCENT",
    help="Notable highlights: report fares whose price changed by this much.",
)
@click.option(
    "--shape-tolerance-m",
    type=click.FloatRange(0.0),
    default=DEFAULT_SHAPE_TOLERANCE_M,
    show_default=True,
    metavar="METRES",
    help=(
        "With --id-matching, shapes whose old and new lines stay this close "
        "everywhere count as unchanged, so export rounding is not an edit."
    ),
)
@click.option(
    "--shape-geometry",
    is_flag=True,
    default=False,
    help=(
        "Draw every changed, added and deleted shape on maps in the HTML "
        "report's Shapes tab. Needs --id-matching and the HTML report."
    ),
)
@click.option(
    "--html",
    "html_path",
    type=click.Path(path_type=Path),
    default=None,
    help=("Name of the HTML report in --output-dir. Default: <output name>.html."),
)
@click.option(
    "--no-html", is_flag=True, default=False, help="Do not write the HTML report."
)
@click.option(
    "--html-cap",
    type=click.IntRange(0),
    default=HTML_ROW_CAP,
    show_default=True,
    help=(
        "Max rows of each kind of change (added, deleted, modified) per file "
        "shown in the HTML report, and example rows per modified column. "
        "Applied on top of --cap."
    ),
)
@click.option(
    "--generate-visualization-files",
    is_flag=True,
    default=False,
    help=(
        "After the diff, also generate visualization files in --output-dir, "
        "and manifest.json last. Off by default."
    ),
)
@click.option(
    "--duckdb-memory-limit",
    default=None,
    metavar="SIZE",
    help=(
        "Cap each DuckDB connection at SIZE, such as 2GB. Default: 80% of the "
        "machine's memory. Python's own memory is not capped."
    ),
)
def main(
    base_feed: str,
    new_feed: str,
    files: str | None,
    output: Path | None,
    output_dir: Path,
    cap: int | None,
    pretty: bool,
    base_downloaded_at: str | None,
    new_downloaded_at: str | None,
    id_churn_threshold: float,
    id_churn_threshold_for: tuple[tuple[str, float], ...],
    large_file_threshold_mb: float,
    no_duckdb: bool,
    column_stats: bool,
    id_matching: bool,
    trip_max_shift: float,
    trip_min_shared_stops: float,
    include_key_changes: bool,
    as_of: datetime | None,
    highlight_stop_moved_m: float,
    highlight_shape_moved_m: float,
    highlight_fare_changed_pct: float,
    shape_tolerance_m: float,
    shape_geometry: bool,
    html_path: Path | None,
    no_html: bool,
    html_cap: int,
    generate_visualization_files: bool,
    duckdb_memory_limit: str | None,
) -> None:
    """Compare two GTFS feeds and output a JSON diff.

    BASE_FEED: local path or http(s):// folder URL to the base GTFS feed\n
    NEW_FEED:  local path or http(s):// folder URL to the new GTFS feed\n
    Use optional --files with a comma-separated GTFS file list. For URLs,
    omitting --files auto-discovers known GTFS files.
    """
    if shape_geometry and not id_matching:
        click.echo("Error: --shape-geometry needs --id-matching.", err=True)
        sys.exit(1)
    if shape_geometry and no_html:
        click.echo(
            "Error: --shape-geometry draws in the HTML report; remove --no-html.",
            err=True,
        )
        sys.exit(1)

    # Every file goes in output_dir; --output and --html only name files in it.
    for option, path in (("--output", output), ("--html", html_path)):
        if path is not None and (path.is_absolute() or ".." in path.parts):
            click.echo(
                f"Error: {option} names a file inside --output-dir; "
                "set the folder with --output-dir.",
                err=True,
            )
            sys.exit(1)
    if output is not None:
        output = output_dir / output
    if html_path is not None:
        html_path = output_dir / html_path

    base_is_url = _is_url(base_feed)
    new_is_url = _is_url(new_feed)

    base_path: str | Path = base_feed if base_is_url else Path(base_feed)
    new_path: str | Path = new_feed if new_is_url else Path(new_feed)

    if isinstance(base_path, Path) and not base_path.exists():
        click.echo(f"Error: {base_path} does not exist.", err=True)
        sys.exit(1)
    if isinstance(new_path, Path) and not new_path.exists():
        click.echo(f"Error: {new_path} does not exist.", err=True)
        sys.exit(1)

    try:
        base_dt = (
            datetime.fromisoformat(base_downloaded_at) if base_downloaded_at else None
        )
        new_dt = (
            datetime.fromisoformat(new_downloaded_at) if new_downloaded_at else None
        )
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    try:
        parsed_files = (
            [f.strip() for f in files.split(",") if f.strip()] if files else None
        )
        large_file_threshold_bytes = (
            None if no_duckdb else int(large_file_threshold_mb * 1024 * 1024)
        )
        run = run_diff(
            base_path=base_path,
            new_path=new_path,
            row_changes_cap_per_file=cap,
            base_downloaded_at=base_dt,
            new_downloaded_at=new_dt,
            id_churn_threshold=id_churn_threshold,
            id_churn_thresholds=dict(id_churn_threshold_for),
            files=parsed_files,
            large_file_threshold_bytes=large_file_threshold_bytes,
            column_stats=column_stats,
            id_matching=id_matching,
            shape_geometry=shape_geometry,
            trip_max_shift_minutes=trip_max_shift,
            trip_min_shared_stops=trip_min_shared_stops,
            include_key_changes=include_key_changes,
            as_of=as_of.date() if as_of else None,
            highlight_stop_moved_m=highlight_stop_moved_m,
            highlight_shape_moved_m=highlight_shape_moved_m,
            highlight_fare_changed_pct=highlight_fare_changed_pct,
            shape_tolerance_m=shape_tolerance_m,
            generate_visualization_files=generate_visualization_files,
            output_dir=output_dir,
            duckdb_memory_limit=duckdb_memory_limit,
        )
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    result = run.diff
    json_str = diff_json(result, pretty)

    written: list[Path] = []
    if output is not None:
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json_str, encoding="utf-8")
            written.append(output)
        except OSError as exc:
            click.echo(f"Error writing output: {exc}", err=True)
            sys.exit(1)
    else:
        click.echo(json_str)

    if result.highlights is not None:
        found = sum(result.highlights.model_dump(mode="json")["counts"].values())
        click.echo(f"{found} notable highlights", err=True)

    stem = output.with_suffix("") if output is not None else output_dir / "gtfs-diff"
    try:
        if not no_html:
            path = html_path or stem.with_name(stem.name + ".html")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                render_html(run, row_cap=html_cap),
                encoding="utf-8",
            )
            written.append(path)
            click.echo(f"HTML report written to {path}", err=True)
        if run.matching is not None:
            path = stem.with_name(stem.name + ".matching.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(run.matching, indent=2), encoding="utf-8")
            written.append(path)
            click.echo(f"ID matching summary written to {path}", err=True)
        if generate_visualization_files:
            path = write_manifest(output_dir, written, run.write_failures)
            click.echo(f"Manifest written to {path}", err=True)
            if run.write_failures:
                click.echo(
                    f"Warning: {len(run.write_failures)} visualization file(s) "
                    "could not be written; see errors in the manifest",
                    err=True,
                )
    except OSError as exc:
        click.echo(f"Error writing output: {exc}", err=True)
        sys.exit(1)
