# GTFS Diff Engine

A memory-efficient Python library and CLI for comparing two GTFS feeds and producing a structured diff conforming to the [GTFS Diff v2 schema](https://github.com/MobilityData/gtfs_diff).

## Overview

GTFS Diff Engine compares two GTFS feeds (zip archives, directories, or public HTTP(S) folder URLs) file-by-file and row-by-row, emitting a machine-readable JSON document that describes exactly what changed: which files were added or deleted, which columns appeared or disappeared, and which rows were inserted, removed, or modified (with before/after field values).

The output conforms to the **GTFS Diff v2 schema** maintained by MobilityData:
<https://github.com/MobilityData/gtfs_diff>

## Features

- **Memory-efficient streaming diff** — two-pass CSV indexing; no full in-memory table loads
- **Built-in DuckDB backend for very large files** — automatically diffs eligible 50 MB+ files such as million-row `stop_times.txt` on disk without exhausting memory
- **Supports `.zip` archives, plain directories, and public HTTP(S) folder URLs** — including non-listable folders whose individual GTFS files are public
- **Row-level changes with primary key identification** — each change record includes the primary key fields for the affected row
- **Column-level change tracking** — columns added or deleted between feeds are reported with their original positions
- **Per-file and per-column change statistics** — modified files report true row-change percentages and optional per-column modification counts
- **Unreliable-diff detection (`not_compared`)** — files whose primary keys are regenerated between versions ("id churn"), missing mandatory key columns, or duplicate primary-key values are flagged `not_compared` instead of producing a misleading row diff; id-churn thresholds are tunable globally or per file
- **Configurable row-changes cap** — limit output size per file; omitted changes are counted in a `Truncated` record
- **ID matching** — pairs entities by content, so regenerated IDs are not reported as changes ([docs/id_matching.md](docs/id_matching.md))
- **Notable highlights** — what to check first, such as removed stops or days without trips ([docs/highlights.md](docs/highlights.md))
- **HTML report** — one offline page next to the JSON, with optional shape maps (`--shape-geometry`) ([docs/html_report.md](docs/html_report.md))
- **Visualization files** — both feeds, each file's full uncapped diff, every ID matching and tables for drawing routes and shapes as Parquet (`--generate-visualization-files`) ([docs/visualization_files.md](docs/visualization_files.md))
- **CLI and Python API** — use as a command-line tool or import directly in your code

## Installation

```bash
pip install gtfs-diff-engine
```

This installs the DuckDB backend used for very large files automatically, so no extra steps are required.

For a development (editable) install with test dependencies:

```bash
git clone https://github.com/MobilityData/gtfs-diff-engine
cd gtfs-diff-engine
pip install -e ".[dev]"
```

## Quick Start

```python
from gtfs_diff.engine import diff_feeds

result = diff_feeds("base.zip", "new.zip")
print(result.summary.total_changes)

# Save to JSON
with open("diff.json", "w") as f:
    f.write(result.model_dump_json(indent=2))
```

## CLI Usage

```
Usage: python -m gtfs_diff [OPTIONS] BASE_FEED NEW_FEED

  Compare two GTFS feeds and output a JSON diff.

  BASE_FEED: local path or http(s):// folder URL to the base GTFS feed

  NEW_FEED:  local path or http(s):// folder URL to the new GTFS feed

  Use optional --files with a comma-separated GTFS file list. For URLs,
  omitting --files auto-discovers known GTFS files.

Options:
  --version                       Show the version and exit.
  --files NAMES                   Comma-separated list of GTFS files to
                                  compare, e.g. 'stops.txt,trips.txt'.
                                  Optional: for folder URLs, omitting it
                                  probes all known GTFS files; for local feeds
                                  it restricts the comparison.
  -o, --output PATH               Write the JSON to FILE in --output-dir
                                  instead of stdout. FILE is a name inside
                                  --output-dir, not an absolute path.
  --output-dir DIRECTORY          Folder for every file the run writes
                                  [default: output]
  -c, --cap INTEGER               Max row changes per file: 0 omits row-level
                                  detail, otherwise at least 100, so every
                                  changed column can have examples.
  --pretty / --no-pretty          Pretty-print JSON (default: --pretty).
  --base-downloaded-at TEXT       ISO 8601 datetime for when base was
                                  downloaded.
  --new-downloaded-at TEXT        ISO 8601 datetime for when new was
                                  downloaded.
  --id-churn-threshold FLOAT RANGE
                                  Primary-key churn ratio (0.0-1.0) above
                                  which a file is reported as not_compared
                                  instead of diffed (detects regenerated ids).
                                  [default: 0.7; 0.0<=x<=1.0]
  --id-churn-threshold-for FILENAME RATIO
                                  Per-file id-churn threshold override;
                                  repeatable. Takes precedence over --id-
                                  churn-threshold. Example: --id-churn-
                                  threshold-for shapes.txt 0.95
  --large-file-threshold-mb FLOAT RANGE
                                  Files whose larger side is at least this
                                  many megabytes are diffed with the built-in
                                  DuckDB backend (lower memory for very large
                                  files). Use --no-duckdb to always use the
                                  in-memory engine.  [default: 50.0; x>=0.0]
  --no-duckdb                     Disable the DuckDB backend; always use the
                                  in-memory engine.
  --column-stats / --no-column-stats
                                  Include per-column modification counts and
                                  percentages in each modified file's stats
                                  (default: on). The file-level
                                  rows_changed_percentage is always computed.
  --id-matching / --no-id-matching
                                  Match agencies, stops, routes, services,
                                  trips and shapes by content before comparing
                                  rows, so renamed or regenerated IDs are
                                  diffed as the same entity (default: on).
                                  Writes how each kind was matched to
                                  <name>.matching.json in --output-dir, <name>
                                  being the --output name or gtfs-diff. See
                                  docs/id_matching.md.
  --trip-max-shift MINUTES        With --id-matching, also pair trips whose
                                  times moved by at most this many minutes at
                                  every stop, tried in 5-minute steps. 0 pairs
                                  only trips with identical times.  [default:
                                  15.0; x>=0.0]
  --trip-min-shared-stops SHARE   With --id-matching, also pair trips that
                                  share at least this share of their stops
                                  (0.9 = 90%, counted on the longer trip),
                                  with the same route, direction and days. 1
                                  turns this off.  [default: 0.9; 0.0<=x<=1.0]
  --include-key-changes           With --id-matching, report a matched row
                                  whose key changed (a new trip_id, stop_id,
                                  shape_id...) as a change of its key columns,
                                  in every file. Off by default: a regenerated
                                  ID alone is not a change.
  --as-of YYYY-MM-DD              Notable highlights: report service days
                                  without trips from this date on (YYYY-MM-
                                  DD). Default: today.
  --highlight-stop-moved-m METRES
                                  Notable highlights: report stops that moved
                                  at least this far.  [default: 50.0; x>=0.0]
  --highlight-shape-moved-m METRES
                                  Notable highlights: report shapes that moved
                                  at least this far.  [default: 50.0; x>=0.0]
  --highlight-fare-changed-pct PERCENT
                                  Notable highlights: report fares whose price
                                  changed by this much.  [default: 50.0;
                                  x>=0.0]
  --shape-tolerance-m METRES      With --id-matching, shapes whose old and new
                                  lines stay this close everywhere count as
                                  unchanged, so export rounding is not an
                                  edit.  [default: 1.0; x>=0.0]
  --shape-geometry                Draw every changed, added and deleted shape
                                  on maps in the HTML report's Shapes tab.
                                  Needs --id-matching and the HTML report.
  --html PATH                     Name of the HTML report in --output-dir.
                                  Default: <name>.html, <name> being the
                                  --output name or gtfs-diff.
  --no-html                       Do not write the HTML report.
  --html-cap INTEGER RANGE        Max rows of each kind of change (added,
                                  deleted, modified) per file shown in the
                                  HTML report, and example rows per modified
                                  column. Applied on top of --cap.  [default:
                                  100; x>=0]
  --generate-visualization-files  After the diff, also generate visualization
                                  files in --output-dir, and manifest.json
                                  last. Off by default.
  --duckdb-memory-limit SIZE      Cap each DuckDB connection at SIZE, such as
                                  2GB. Default: 80% of the machine's memory.
                                  Python's own memory is not capped.
  --help                          Show this message and exit.
```

**Examples:**

```bash
# Basic usage: JSON on stdout, HTML report and ID matching summary in output/
gtfs-diff base.zip new.zip

# Cap row changes to 500 per file
gtfs-diff --cap 500 base.zip new.zip

# Save the JSON to output/diff.json (the report becomes output/diff.html)
gtfs-diff -o diff.json base.zip new.zip

# Write every file in results/ instead of output/
gtfs-diff --output-dir results -o diff.json base.zip new.zip

# Also write Parquet for visualizing the diff in results/: both feeds
# (feeds/base/, feeds/new/), every row change (diffs/), every ID matching
# (id_matching/) and route and shape tables (analysis/), then manifest.json;
# see docs/visualization_files.md
gtfs-diff --output-dir results --generate-visualization-files base.zip new.zip

# Cap DuckDB's memory at 2 GB; it spills to disk past that
gtfs-diff --duckdb-memory-limit 2GB base.zip new.zip

# Compare public HTTP(S) folder feeds; auto-discovers known GTFS files
gtfs-diff https://storage.googleapis.com/example/base \
          https://storage.googleapis.com/example/new

# Non-listable folders are OK if individual files are public;
# missing files that return 403/404 are skipped
gtfs-diff https://files.mobilitydatabase.org/mdb-2126/base/extracted \
          https://files.mobilitydatabase.org/mdb-2126/new/extracted

# Compare only selected files from public HTTP(S) folder feeds
gtfs-diff https://storage.googleapis.com/example/base \
          https://storage.googleapis.com/example/new \
          --files "stops.txt,trips.txt"

# Lower the id-churn sensitivity globally (mark a file not_compared sooner)
gtfs-diff --id-churn-threshold 0.5 base.zip new.zip

# Override the id-churn threshold for specific files (repeatable)
gtfs-diff --id-churn-threshold-for shapes.txt 0.95 \
          --id-churn-threshold-for trips.txt 0.9 \
          base.zip new.zip

# Omit row-level detail (column diffs and counts are still computed)
gtfs-diff --cap 0 base.zip new.zip

# Lower the DuckDB auto-switch threshold to 10 MB
gtfs-diff --large-file-threshold-mb 10 base.zip new.zip

# Disable DuckDB and always use the in-memory engine
gtfs-diff --no-duckdb base.zip new.zip

# Omit per-column modification statistics
gtfs-diff --no-column-stats base.zip new.zip

# Diff by ID only, without matching entities by content
gtfs-diff --no-id-matching base.zip new.zip

# Let matched trips move by up to 30 minutes (default 15; 0 = identical times only)
gtfs-diff --trip-max-shift 30 base.zip new.zip

# Pair trips that kept at least 80% of their stops (default 90%; 1 = off)
gtfs-diff --trip-min-shared-stops 0.8 base.zip new.zip

# Report days without trips from a given date (default today), and stops or
# shapes that moved 100 m or more (default 50)
gtfs-diff -o diff.json --as-of 2026-06-25 --highlight-stop-moved-m 100 \
          --highlight-shape-moved-m 100 base.zip new.zip

# Count shapes that moved less than 2 m as unchanged (default 1 m; 0 = off)
gtfs-diff --shape-tolerance-m 2 base.zip new.zip

# Also list regenerated IDs of matched entities as changes (off by default)
gtfs-diff --include-key-changes base.zip new.zip

# Also draw changed shapes on maps in the HTML report (diff.html)
gtfs-diff -o diff.json --shape-geometry base.zip new.zip

# Choose where the HTML report goes, or skip it
gtfs-diff -o diff.json --html report.html base.zip new.zip
gtfs-diff -o diff.json --no-html base.zip new.zip

# With feed download timestamps
gtfs-diff --base-downloaded-at 2024-01-01T00:00:00Z \
          --new-downloaded-at 2024-06-01T00:00:00Z \
          base.zip new.zip
```

## Python API Reference

### `diff_feeds()`

```python
def diff_feeds(
    base_path: str | Path,
    new_path: str | Path,
    row_changes_cap_per_file: int | None = None,
    base_downloaded_at: datetime | None = None,
    new_downloaded_at: datetime | None = None,
    id_churn_threshold: float = 0.7,
    id_churn_thresholds: Mapping[str, float] | None = None,
    files: Iterable[str] | None = None,
    large_file_threshold_bytes: int | None = 52428800,
    column_stats: bool = True,
    id_matching: bool = True,
    trip_max_shift_minutes: float = 15.0,
    include_key_changes: bool = False,
) -> GtfsDiff
```

| Parameter | Type | Description |
|---|---|---|
| `base_path` | `str \| Path` | Path or URL to the base (old) GTFS feed — zip, directory, or HTTP(S) folder URL |
| `new_path` | `str \| Path` | Path or URL to the new GTFS feed — zip, directory, or HTTP(S) folder URL |
| `row_changes_cap_per_file` | `int \| None` | `None` = include all; `0` = omit row detail; `N` = cap at N per file |
| `base_downloaded_at` | `datetime \| None` | When the base feed was downloaded (defaults to now) |
| `new_downloaded_at` | `datetime \| None` | When the new feed was downloaded (defaults to now) |
| `id_churn_threshold` | `float` | Global primary-key churn ratio (`0.0`–`1.0`, default `0.7`) above which a file is marked `not_compared` instead of diffed |
| `id_churn_thresholds` | `Mapping[str, float] \| None` | Optional `{file_name: threshold}` per-file overrides; take precedence over `id_churn_threshold` |
| `files` | `Iterable[str] \| None` | Optional file list. Local feeds compare all discoverable files when omitted or only these files when supplied; HTTP(S) folder URLs probe all known supported GTFS files when omitted or these exact files when supplied. Non-listable folders are supported when individual files are public; missing files that return 403/404 are skipped |
| `large_file_threshold_bytes` | `int \| None` | Files whose larger side is at least this many uncompressed bytes are routed to the built-in DuckDB backend (default `52428800`, 50 MB). Pass `None` to disable DuckDB entirely and always use the in-memory engine; pass a smaller number to route more eligible files |
| `column_stats` | `bool` | When `True` (default), include per-column modification counts and percentages in each modified file's `stats.column_stats`. Pass `False` to omit that per-column breakdown; `stats.rows_changed_percentage` is still computed |
| `id_matching` | `bool` | When `True` (default), match entities by content before comparing rows. How each entity was matched is on `run_diff(...).matching` (the CLI's `.matching.json`), not in the diff JSON. See [docs/id_matching.md](docs/id_matching.md) |
| `trip_max_shift_minutes` | `float` | With `id_matching`, also pair trips whose times moved by at most this many minutes at every stop (default `15`); `0` pairs only trips with identical times |
| `include_key_changes` | `bool` | With `id_matching`, also report a new ID of a matched entity as a change of the key columns, in every file (default `False`: regenerated IDs alone are not changes) |

`run_diff()` takes the same arguments, plus `shape_geometry`,
`shape_tolerance_m`, `trip_min_shared_stops`, `as_of`,
`highlight_stop_moved_m`, `highlight_shape_moved_m` and
`highlight_fare_changed_pct` (see the CLI options), and
`generate_visualization_files` with `output_dir` (default `"output"`), which
write the Parquet files described in
[docs/visualization_files.md](docs/visualization_files.md), and
`duckdb_memory_limit` (the CLI's `--duckdb-memory-limit`). Past the limit,
DuckDB spills to disk. If it still runs out, the run raises
`duckdb.OutOfMemoryException` rather than skip a step, so a caller can retry
with more memory. It also takes
`progress`, called as each step starts with `(phase, done, total)`: `done` of
the run's `total` steps are finished. Phases come in this order: `matching`
(one step), `files` (one step per file), `visualization` (one step), then
`done`. A callback that raises does not fail the diff. It returns a
`DiffRun`:

| Field | Holds |
|---|---|
| `diff` | The diff, as written to the JSON (with its `highlights`) |
| `matching` | How each kind of entity was matched (the CLI's `.matching.json`) |
| `id_matches` | How changed IDs were matched: those in the diff's modified rows, and the first 100 of each step |
| `shape_changes` | With `shape_geometry`, the shapes the report draws |
| `parameters`, `files_unchanged`, `new_identifiers`, `duration_seconds` | What the report shows beyond the JSON |

```python
# URL feeds can auto-discover known supported GTFS files
result = diff_feeds(
    "https://storage.googleapis.com/example/base",
    "https://storage.googleapis.com/example/new",
)

# Or restrict the comparison to selected files
result = diff_feeds(
    "https://storage.googleapis.com/example/base",
    "https://storage.googleapis.com/example/new",
    files=["stops.txt", "trips.txt"],
)

# Route smaller eligible files through DuckDB
result = diff_feeds(
    "base.zip",
    "new.zip",
    large_file_threshold_bytes=10 * 1024 * 1024,
)

# Or disable DuckDB entirely
result = diff_feeds("base.zip", "new.zip", large_file_threshold_bytes=None)
```

**Returns:** a `GtfsDiff` Pydantic model with three top-level fields:

| Field | Type | Description |
|---|---|---|
| `metadata` | `Metadata` | Schema version, timestamps, feed sources, unsupported files |
| `summary` | `Summary` | Aggregate counts of changed files, rows, columns |
| `file_diffs` | `list[FileDiff]` | Per-file diff records |

The JSON follows the GTFS Diff v2 schema exactly, notable highlights included.

## Supported GTFS Files

| File | Primary Key |
|---|---|
| `agency.txt` | `agency_id` |
| `stops.txt` | `stop_id` |
| `routes.txt` | `route_id` |
| `trips.txt` | `trip_id` |
| `stop_times.txt` | `trip_id`, `stop_sequence` |
| `calendar.txt` | `service_id` |
| `calendar_dates.txt` | `service_id`, `date` |
| `fare_attributes.txt` | `fare_id` |
| `fare_rules.txt` | `fare_id`, `route_id`, `origin_id`, `destination_id`, `contains_id` |
| `shapes.txt` | `shape_id`, `shape_pt_sequence` |
| `frequencies.txt` | `trip_id`, `start_time` |
| `transfers.txt` | `from_stop_id`, `to_stop_id`, `from_route_id`, `to_route_id`, `from_trip_id`, `to_trip_id` |
| `pathways.txt` | `pathway_id` |
| `levels.txt` | `level_id` |
| `feed_info.txt` | `feed_publisher_name`, `feed_publisher_url` |
| `translations.txt` | `table_name`, `field_name`, `language`, `record_id`, `record_sub_id`, `field_value` |
| `attributions.txt` | `attribution_id` |
| `areas.txt` | `area_id` |
| `stop_areas.txt` | `area_id`, `stop_id` |
| `networks.txt` | `network_id` |
| `route_networks.txt` | `route_id` |
| `fare_media.txt` | `fare_media_id` |
| `fare_products.txt` | `fare_product_id`, `rider_category_id`, `fare_media_id` |
| `fare_leg_rules.txt` | `leg_group_id` |
| `fare_transfer_rules.txt` | `from_leg_group_id`, `to_leg_group_id`, `fare_product_id`, `transfer_count`, `duration_limit` |
| `timeframes.txt` | `timeframe_group_id`, `start_time`, `end_time`, `service_id` |
| `rider_categories.txt` | `rider_category_id` |
| `booking_rules.txt` | `booking_rule_id` |
| `location_groups.txt` | `location_group_id` |
| `location_group_stops.txt` | `location_group_id`, `stop_id` |

For `translations.txt`, `record_id`, `record_sub_id`, and `field_value` are conditional primary-key columns. When some are absent from a feed, the engine keeps the full primary key and treats the missing columns as null (empty) values during comparison only, so feeds that include different subsets still align. Missing mandatory key columns and duplicate primary-key values mark only that file as `not_compared` with reason `missing_primary_key` or `duplicate_primary_key`; the feed diff continues, and column-level differences are still reported. For these primary-key problems, the reason message identifies whether the base feed, new feed, or both feeds caused the issue. Foreign-key columns in other files that reference that not-compared file are excluded from field-level diffs and listed under `ignored_columns` with reason `references_not_compared_file`, matching id-churn handling. The same optional-column padding applies to other files with conditionally-required key columns (e.g. `agency.txt`, `fare_rules.txt`, `fare_products.txt`, `fare_leg_rules.txt`, `fare_transfer_rules.txt`, `timeframes.txt`, `transfers.txt`, `attributions.txt`).

Files not in this table (e.g. GeoJSON flex locations) are recorded in `metadata.unsupported_files` and skipped.

## Output Schema

The output follows the GTFS Diff v2 schema. Below is a minimal example:

```json
{
  "metadata": {
    "schema_version": "2.0",
    "generated_at": "2024-06-01T12:00:00Z",
    "row_changes_cap_per_file": null,
    "base_feed": { "source": "base.zip", "downloaded_at": "2024-01-01T00:00:00Z" },
    "new_feed":  { "source": "new.zip",  "downloaded_at": "2024-06-01T00:00:00Z" },
    "unsupported_files": []
  },
  "summary": {
    "total_changes": 3,
    "files_added_count": 0,
    "files_deleted_count": 0,
    "files_modified_count": 1,
    "files": [
      {
        "file_name": "stops.txt",
        "status": "modified",
        "columns_added_count": 0,
        "columns_deleted_count": 0,
        "rows_added_count": 1,
        "rows_deleted_count": 0,
        "rows_modified_count": 2
      }
    ]
  },
  "file_diffs": [
    {
      "file_name": "stops.txt",
      "file_action": "modified",
      "columns_added": [],
      "columns_deleted": [],
      "row_changes": {
        "primary_key": ["stop_id"],
        "columns": ["stop_id", "stop_name", "stop_lat", "stop_lon"],
        "added": [
          {
            "identifier": { "stop_id": "S999" },
            "raw_value": "S999,New Stop,48.8566,2.3522",
            "new_line_number": 42
          }
        ],
        "deleted": [],
        "modified": [
          {
            "identifier": { "stop_id": "S001" },
            "raw_value": "S001,Central Station,48.8600,2.3470",
            "base_line_number": 5,
            "new_line_number": 5,
            "field_changes": [
              { "field": "stop_name", "base_value": "Central Stn", "new_value": "Central Station" }
            ]
          }
        ]
      },
      "stats": {
        "total_rows_base": 10,
        "total_rows_new": 11,
        "columns_added_count": 0,
        "columns_deleted_count": 0,
        "rows_added_count": 1,
        "rows_deleted_count": 0,
        "rows_modified_count": 2,
        "rows_changed_percentage": 27.27,
        "column_stats": [
          {
            "column": "stop_name",
            "modifications_count": 1,
            "modifications_percentage": 50.0
          }
        ]
      },
      "truncated": null
    }
  ]
}
```

For modified files, `stats.rows_changed_percentage` is the percentage of rows that were added, deleted, or modified relative to the larger of the two versions: `min((rows_added + rows_deleted + rows_modified) / max(total_rows_base, total_rows_new) * 100, 100)`, rounded to 2 decimals. It is `null` when both versions are empty and uses true counts, so it is not affected by `--cap` or `row_changes_cap_per_file` truncation.

`stats.column_stats` is per-column modification statistics. Only covers modified rows. Each entry has `column`, `modifications_count`, and `modifications_percentage`; the count is the number of modified rows whose value changed in that column, and the percentage is relative to total modified rows. Counts are true counts, unaffected by caps. Columns with no modified-row changes are omitted, and entries follow `row_changes.columns` order. `column_stats` is `null` when there are no modifications or when `column_stats=False` / `--no-column-stats` is used. These stats appear only for files with `file_action: "modified"`.

## Configuration

### Environment variables

- `GTFS_DIFF_DUCKDB_TMPDIR`: optional base directory for DuckDB's on-disk spill files: large eligible files (50 MB+ by default), ID matching, and any DuckDB work past `--duckdb-memory-limit`. Set this to a volume with enough free space if the system temp directory (for example, `/tmp`) is too small for multi-gigabyte feed comparisons. A leading `~` is expanded and the directory is created if needed. If unset or blank, the engine uses the system temp directory.

## Memory Efficiency

The engine uses a **streaming two-pass algorithm**:

1. **Pass 1 (base feed):** stream the CSV line by line, building a `primary_key_tuple → (line_number, raw_csv_string)` in-memory index.
2. **Pass 2 (new feed):** same, producing a second index.
3. **Set arithmetic:** `added = new_keys − base_keys`, `deleted = base_keys − new_keys`, `common = intersection`.
4. **Modified detection:** for keys in `common`, parse the stored raw lines and compare only the *shared* columns — this avoids flagging every row as changed when a column is added or removed.

Only the raw CSV strings are stored in the index (not parsed dicts), keeping memory proportional to the number of rows rather than rows × columns.

> **Note:** Very large eligible files are diffed with the built-in, disk-backed DuckDB backend. It auto-switches at 50 MB by default, reads remote HTTP(S) files in place through DuckDB `httpfs` range requests after Python-side `HEAD` checks, uses the in-memory engine for ineligible files, and can be disabled with `large_file_threshold_bytes=None` or `--no-duckdb`.

## Running Tests

```bash
pip install -e ".[dev]"
pytest tests/ -v
```

## Releasing a New Version

The version is derived automatically from git tags via `hatch-vcs` — no manual version bumps needed.

1. **Create a GitHub Release** via the GitHub UI (or `gh release create`):
   - Set the tag to `vx.y.z` (e.g. `v0.2.0`)
   - Write a release title and notes summarising changes
   - Click **Publish release**

2. **The publish workflow fires automatically.** The [`python-release.yml`](.github/workflows/python-release.yml) GitHub Actions workflow triggers on release publication, builds the package (reading the version from the git tag), and pushes it to PyPI via [Trusted Publisher (OIDC)](https://docs.pypi.org/trusted-publishers/) — no API token required.

3. **Verify** the new version appears on [https://pypi.org/project/gtfs-diff-engine](https://pypi.org/project/gtfs-diff-engine) and is installable:
   ```bash
   pip install gtfs-diff-engine==x.y.z
   ```

> **One-time PyPI setup:** A maintainer must configure the repository as a Trusted Publisher on PyPI before the first automated release. Go to the [gtfs-diff-engine PyPI project](https://pypi.org/manage/project/gtfs-diff-engine/settings/publishing/), add a publisher for `MobilityData/gtfs-diff-engine`, workflow `python-release.yml`, environment `pypi`.

## License

See [LICENSE](LICENSE).
