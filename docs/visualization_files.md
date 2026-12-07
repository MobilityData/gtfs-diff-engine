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
```

`<file>` is the GTFS file name without `.txt`: `stops.txt` gives `stops.parquet`.
The flag is off by default; without it, none of these folders is written.

At the start of each run, the `.parquet` files in `diffs/`, `id_matching/`,
`feeds/base/` and `feeds/new/` are removed, so they only hold the current run's
files. Nothing else is touched: other files, subfolders and the rest of the
output folder stay.

A file that cannot be written is reported in the trace and skipped; the diff
itself never fails because of these files.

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
