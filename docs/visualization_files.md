# Visualization files

`--generate-visualization-files` (`run_diff(..., generate_visualization_files=True)`)
writes Parquet files for visualizing the diff in `--output-dir` (`output_dir`,
default `output/`):

```
output/
  feeds/
    base/<file>.parquet     every file of the base feed
    new/<file>.parquet      every file of the new feed
  diffs/<file>.parquet      every row change of each compared file
  id_matching/<file>.parquet  every ID of each matched entity, and how it was matched
  analysis/
    shapes.parquet          one row per shape, with its lines
    route_shapes.parquet    the shapes each route uses, in each feed
    route_stops.parquet     the stops each route serves, in each feed
  manifest.json             every file of the run, written last
```

`<file>` is the GTFS file name without `.txt`: `stops.txt` gives `stops.parquet`.
The flag is off by default; without it, none of these folders is written.

At the start of each run, `manifest.json` and the `.parquet` files in `diffs/`,
`id_matching/`, `analysis/`, `feeds/base/` and `feeds/new/` are removed, so
they only hold the current run's files. Nothing else is touched: other files,
subfolders and the rest of the output folder stay.

A file that cannot be written is skipped and the diff itself does not fail;
`manifest.json` lists it under `errors`.

## feeds/

Each file of each feed, as published. Every column is text (`VARCHAR`), as in
the CSV, with the header names stripped of a byte order mark and spaces. An
empty field is `NULL` here (in `diffs/`, an empty value is `""`).

Rows keep the CSV's order: row *k* is line *k + 1* (the header is line 1),
which is how `base_line` and `new_line` in `diffs/` refer to rows here. Lines
count records, so a value with a line break inside quotes is still one line; a
blank line in the CSV may shift the count.

## diffs/

The full diff of each file: every added, deleted and modified row, whatever
`--cap` (`row_changes_cap_per_file`) is, including `0`. The diff JSON and the
HTML report keep their cap.

A file gets one only when it is in both feeds, was compared, and has at least
one row change. So there is none for:

- a file in only one feed (all its rows are in `feeds/base/` or `feeds/new/`)
- a file marked `not_compared` (regenerated IDs, missing or duplicate primary
  keys; see the `not_compared_reason` in the diff)
- a file with no row change (unchanged, or only columns added or removed)

One row per change:

| Column | Type | Meaning |
|---|---|---|
| `change_type` | `VARCHAR` | `added`, `deleted` or `modified` |
| `base_line` | `BIGINT` | The row's line in the base feed; `NULL` for `added` |
| `new_line` | `BIGINT` | The row's line in the new feed; `NULL` for `deleted` |
| one per primary-key column, e.g. `stop_id` | `VARCHAR` | The row's key: from the new feed for `added`, from the base feed otherwise |
| `field` | `VARCHAR` | For `modified`: the changed column. `NULL` otherwise |
| `base_value` | `VARCHAR` | For `modified`: its base value, as published. `NULL` otherwise |
| `new_value` | `VARCHAR` | For `modified`: its new value, as published. `NULL` otherwise |

- **A modified row with several changed columns has one row per column**, all
  with the same lines and key. Count modified rows with
  `count(DISTINCT base_line)`.
- **`added` and `deleted` rows carry only their key and line.** Join
  `feeds/new/` or `feeds/base/` on the line for their values.
- **Changes follow the diff's rules.** Values that are equal as numbers
  (`45.0` and `45.000`) are not changes, and columns ignored by the diff (foreign
  keys to a `not_compared` file) are not compared.
- **With ID matching, a matched entity is keyed by its base ID.** A stop whose
  ID changed from `S2` to `N2` and whose name changed is one `modified` row
  under `stop_id = 'S2'`, not a deleted and an added row. A new ID alone is not
  a change, unless `--include-key-changes` is set: then the key columns show up
  as changed `field`s. [id_matching/](#id_matching) gives the new ID.

Without ID matching, `stop_times.txt` is keyed by `trip_id` and
`stop_sequence` as usual; with it, a renumbered trip's stops are paired by stop
(see [How the diff uses matches](id_matching.md#how-the-diff-uses-matches)).

Example: the added, deleted and modified stops with their old and new names.

```sql
SELECT d.change_type, d.stop_id, b.stop_name AS base_name, n.stop_name AS new_name
FROM 'output/diffs/stops.parquet' d
LEFT JOIN (SELECT *, row_number() OVER () + 1 AS line
           FROM 'output/feeds/base/stops.parquet') b ON b.line = d.base_line
LEFT JOIN (SELECT *, row_number() OVER () + 1 AS line
           FROM 'output/feeds/new/stops.parquet') n ON n.line = d.new_line
WHERE d.field IS NULL OR d.field = 'stop_name';
```

## id_matching/

With ID matching on (the default; not with `--no-id-matching`), every ID of
each matched entity and how it was matched. See [ID matching](id_matching.md)
for how matching works.

One file per entity, named after its file:

| File | Entity |
|---|---|
| `agency.parquet` | agencies (`agency_id`) |
| `stops.parquet` | stops (`stop_id`) |
| `routes.parquet` | routes (`route_id`) |
| `calendar.parquet` | services (`service_id`, from `calendar.txt` and `calendar_dates.txt`) |
| `trips.parquet` | trips (`trip_id`) |
| `shapes.parquet` | shapes (`shape_id`) |

An entity is matched, and has a file, only when its file is in both feeds
(services: `trips.txt` and either calendar file in each). If matching fails,
the diff compares by ID and no file is left in `id_matching/`.

One row per ID, on either side:

| Column | Type | Meaning |
|---|---|---|
| `old_id` | `VARCHAR` | The ID in the base feed; `NULL` for `new_only` |
| `new_id` | `VARCHAR` | The ID in the new feed; `NULL` for `base_only` |
| `status` | `VARCHAR` | What happened to the entity (below) |
| `how` | `VARCHAR` | The step that paired it; `NULL` when unpaired. Every value is listed in [Step names](id_matching.md#step-names-how) |
| figures | | Per entity, below |

Rows are ordered by `status`, then ID.

### status

| `status` | `old_id` | `new_id` | `how` | Means |
|---|---|---|---|---|
| `same_id` | set | same as `old_id` | set | Matched, and kept its ID |
| `new_id` | set | different | set | Matched, under a new ID |
| `base_only` | set | `NULL` | `NULL` | Only in the base feed: removed, or changed too much to be matched |
| `new_only` | `NULL` | set | `NULL` | Only in the new feed: added, or changed too much to be matched |

The counts per status are the matching summary's `matched_same_id`,
`matched_new_id`, `unmatched_base` and `unmatched_new`.

`status` says whether the ID changed; `how` says why the two were paired.
They are independent: a `same_id` trip is usually paired by `exact days`, not
by `same id`, and a `new_id` stop can be paired by `same place`. A `same id`
pair is always `same_id`.

In the diff, a `same_id` or `new_id` entity's rows are compared with each
other; a `base_only` entity's rows are deleted and a `new_only` entity's rows
added. A `new_only` ID that is also a `base_only` ID (an ID reused for a
different entity) is kept apart the same way.

### Figures

The figures behind a pair, as in the HTML report:

| File | Column | Type | Meaning |
|---|---|---|---|
| `stops.parquet` | `meters` | `DOUBLE` | Distance between the two stops, rounded to 0.1 m. Set for pairs of the same `location_type` within 5 m of each other, whatever their `how`; `NULL` otherwise |
| `stops.parquet` | `same_name` | `BOOLEAN` | Whether the two stops have the same name. Set with `meters` |
| `trips.parquet` | `shift_s` | `INTEGER` | Largest time change at any stop, in seconds. For `time shift <N> min` and `most stops shared` pairs |
| `trips.parquet` | `shared` | `DOUBLE` | Share of the trip's stops in common, from 0 to 1. For `most stops shared` pairs |
| `routes.parquet`, `calendar.parquet`, `shapes.parquet` | `trips` | `BIGINT` | Matched trips linking the two. For `trip votes` pairs whose ID changed |

`agency.parquet` has no figures. `stops.parquet` and `trips.parquet` always
have their figure columns. The `trips` column is only there when at least one
`trip votes` pair changed ID.

Example: where removed and added stops are, from the feeds.

```sql
SELECT m.status, coalesce(m.old_id, m.new_id) AS stop_id,
       coalesce(b.stop_lat, n.stop_lat) AS lat,
       coalesce(b.stop_lon, n.stop_lon) AS lon
FROM 'output/id_matching/stops.parquet' m
LEFT JOIN 'output/feeds/base/stops.parquet' b ON b.stop_id = m.old_id
LEFT JOIN 'output/feeds/new/stops.parquet' n ON n.stop_id = m.new_id
WHERE m.status IN ('base_only', 'new_only');
```

## analysis/

Tables for drawing routes and shapes on a map, written with ID matching on (as
`id_matching/`). Every ID comes as a `base_` and a `new_` pair, each from its
own feed. A matched entity fills both; one only in a feed fills only its side.

Lines are [Google encoded polylines](https://developers.google.com/maps/documentation/utilities/polylinealgorithm)
(precision 5), simplified at about 4 m.

### shapes.parquet

One row per shape. A shape matched under a new ID is one row. Rows are ordered
by shape ID.

| Column | Type | Meaning |
|---|---|---|
| `base_shape_id`, `new_shape_id` | `VARCHAR` | The shape |
| `change` | `VARCHAR` | `same`, `renamed` (same line, new ID), `adjusted` (same path, moved under `--highlight-shape-moved-m`), `rerouted` (a different path somewhere: moved that far or more), `added`, `deleted` |
| `deviation_m` | `DOUBLE` | How far the line moved at its farthest point. `NULL` for `added` and `deleted` |
| `base_geom` | `VARCHAR` | The base line. `NULL` for `same`, `renamed` and `added`: draw `new_geom` |
| `new_geom` | `VARCHAR` | The new line. `NULL` for `deleted` |
| `added_sections` | `VARCHAR[]` | The new line's stretches at least `--highlight-shape-moved-m` (50 m) from the base line: the new path |
| `removed_sections` | `VARCHAR[]` | The base line's stretches at least that far from the new line: the abandoned path |

Sections are only set for `rerouted` shapes, so the map and the `shape_moved`
highlight agree; they are empty otherwise. A section begins and ends at most
20 m from where the line passes that distance, so it joins the shared part.

### route_shapes.parquet

One row per group of trips with the same route, shape, new direction and new
headsign.

| Column | Type | Meaning |
|---|---|---|
| `base_route_id`, `new_route_id` | `VARCHAR` | The route |
| `new_direction_id` | `VARCHAR` | The new trip's `direction_id`. `NULL` for a removed trip |
| `new_trip_headsign` | `VARCHAR` | The new trip's `trip_headsign`. `NULL` when missing or for a removed trip |
| `base_shape_id`, `new_shape_id` | `VARCHAR` | The shape these trips use |
| `base_trips`, `new_trips` | `BIGINT` | How many of these trips each feed has |

A matched trip counts in `base_trips` and `new_trips`, a removed trip only in
`base_trips` and an added trip only in `new_trips`. A shape these trips no
longer use has `new_trips` = 0; a new one has `base_trips` = 0.

### route_stops.parquet

The same groups of trips, without the shape, one row per stop they serve:
`base_route_id`, `new_route_id`, `new_direction_id`, `new_trip_headsign`,
`base_stop_id`, `new_stop_id`, and `base_trips` and `new_trips`, how many of
these trips stop there in each feed.

Both route tables are ordered by route, so reading one route's rows reads
little of the file.

Example: a route's old and new paths.

```sql
SELECT r.new_direction_id, r.new_trip_headsign, r.base_trips, r.new_trips,
       s.change, s.base_geom, s.new_geom, s.added_sections, s.removed_sections
FROM 'output/analysis/route_shapes.parquet' r
JOIN 'output/analysis/shapes.parquet' s
  ON s.base_shape_id IS NOT DISTINCT FROM r.base_shape_id
 AND s.new_shape_id IS NOT DISTINCT FROM r.new_shape_id
WHERE r.new_route_id = '10';
```

## manifest.json

The CLI writes it after every other file. A reader that finds it can read
every file it lists; the run is complete when `errors` is empty. It is written
under another name and then renamed, so it is never half written.

```json
{
  "format_version": 1,
  "engine_version": "0.4.0",
  "generated_at": "2026-12-15T14:02:11+00:00",
  "files": {
    "analysis/shapes.parquet": {"bytes": 35766, "rows": 537},
    "diff.json": {"bytes": 81234}
  },
  "errors": [
    {"path": "feeds/new/attributions.parquet", "error": "IOException(...)"}
  ]
}
```

| Field | Meaning |
|---|---|
| `format_version` | Goes up when this folder's layout or a file's columns change in a way readers must know about |
| `engine_version` | The engine that wrote the folder |
| `files` | Every file of the run, by path inside the output folder: the Parquet files above, the diff JSON (`-o`), the HTML report and the ID matching summary. `rows` is given for Parquet files only |
| `errors` | What is missing, and why: a file that could not be written, an earlier run's file that could not be removed (not listed in `files`), or a folder when a whole step failed (`id_matching` and `analysis` when matching failed). Empty when the run is complete |

When calling `run_diff` yourself, write your own files, then call
`gtfs_diff.visualization.manifest.write_manifest(output_dir, [their paths], run.write_failures)`.
