"""manifest.json, progress reporting and the DuckDB memory limit."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from click.testing import CliRunner

import gtfs_diff
from gtfs_diff.cli import main
from gtfs_diff.diff.duckdb_backend import DUCKDB_TMPDIR_ENV
from gtfs_diff.duckdb_connection import connect, memory_limit
from gtfs_diff.engine import run_diff
from gtfs_diff.visualization.manifest import MANIFEST_NAME, write_manifest
from gtfs_diff.write_failures import WriteFailure
from tests.helpers import write_zip

STOPS = "stop_id,stop_name,stop_lat,stop_lon\n"
AGENCY = "agency_id,agency_name,agency_url,agency_timezone\nA,Agency,http://a,UTC\n"


def _feeds(tmp_path: Path) -> tuple[Path, Path]:
    base = write_zip(
        tmp_path / "base.zip",
        {"agency.txt": AGENCY, "stops.txt": STOPS + "S1,One,45.0,-73.0\n"},
    )
    new = write_zip(
        tmp_path / "new.zip",
        {
            "agency.txt": AGENCY,
            "stops.txt": STOPS + "S1,One renamed,45.0,-73.0\nS2,Two,45.1,-73.1\n",
            "routes.txt": "route_id,route_type\nR1,3\n",
        },
    )
    return base, new


def _setting(con, name: str) -> str:
    return con.execute("SELECT current_setting(?)", [name]).fetchone()[0]


def _limit_as_shown(limit: str) -> str:
    with duckdb.connect() as con:
        con.execute("SET memory_limit=?", [limit])
        return _setting(con, "memory_limit")


class TestManifest:
    def test_lists_every_file_of_the_run_last(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        out = tmp_path / "out"
        result = CliRunner().invoke(
            main,
            [
                str(base),
                str(new),
                "--output-dir",
                str(out),
                "-o",
                "diff.json",
                "--generate-visualization-files",
            ],
        )
        assert result.exit_code == 0, result.output

        manifest_path = out / MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text())
        assert manifest["format_version"] == 1
        assert manifest["engine_version"] == gtfs_diff.__version__
        assert manifest["errors"] == []
        others = [p for p in out.rglob("*") if p.is_file() and p != manifest_path]
        assert set(manifest["files"]) == {p.relative_to(out).as_posix() for p in others}
        assert {"diff.json", "diff.html", "diff.matching.json"} <= set(
            manifest["files"]
        )
        assert "analysis/route_stops.parquet" in manifest["files"]
        for name, entry in manifest["files"].items():
            assert entry["bytes"] == (out / name).stat().st_size
            if name.endswith(".parquet"):
                rows = duckdb.sql(f"SELECT count(*) FROM '{out / name}'").fetchall()[0]
                assert entry["rows"] == rows[0]
            else:
                assert "rows" not in entry
        newest = max(p.stat().st_mtime_ns for p in others)
        assert manifest_path.stat().st_mtime_ns >= newest

    def test_lists_files_that_failed(self, tmp_path: Path, monkeypatch):
        def fail(*_args):
            raise RuntimeError("disk full")

        monkeypatch.setattr("gtfs_diff.visualization.feeds._write_parquet", fail)
        base, new = _feeds(tmp_path)
        out = tmp_path / "out"
        result = CliRunner().invoke(
            main,
            [
                str(base),
                str(new),
                "--output-dir",
                str(out),
                "-o",
                "diff.json",
                "--generate-visualization-files",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "see errors in the manifest" in result.output
        manifest = json.loads((out / MANIFEST_NAME).read_text())
        assert {e["path"] for e in manifest["errors"]} == {
            f"feeds/{side}/{name}.parquet"
            for side, names in (
                ("base", ["agency", "stops"]),
                ("new", ["agency", "routes", "stops"]),
            )
            for name in names
        }
        assert all("disk full" in e["error"] for e in manifest["errors"])
        assert "diff.json" in manifest["files"]
        assert not any(f.startswith("feeds/") for f in manifest["files"])

    def test_run_lists_failed_files(self, tmp_path: Path, monkeypatch):
        base, new = _feeds(tmp_path)
        out = tmp_path / "out"
        run = run_diff(base, new, generate_visualization_files=True, output_dir=out)
        assert run.write_failures == []

        def fail(*_args):
            raise RuntimeError("disk full")

        monkeypatch.setattr("gtfs_diff.diff.full_diff._copy", fail)
        run = run_diff(base, new, generate_visualization_files=True, output_dir=out)
        assert [f.path for f in run.write_failures] == [out / "diffs" / "stops.parquet"]
        assert "disk full" in run.write_failures[0].error
        assert not (out / "diffs" / "stops.parquet").exists()

    def test_not_written_without_visualization_files(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        out = tmp_path / "out"
        result = CliRunner().invoke(
            main, [str(base), str(new), "--output-dir", str(out), "-o", "diff.json"]
        )
        assert result.exit_code == 0, result.output
        assert not (out / MANIFEST_NAME).exists()

    def test_earlier_runs_manifest_is_removed_first(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        out = tmp_path / "out"
        out.mkdir()
        (out / MANIFEST_NAME).write_text("{}")
        run_diff(base, new, generate_visualization_files=True, output_dir=out)
        assert not (out / MANIFEST_NAME).exists()

    def test_lists_only_parquet_folders_and_named_files(self, tmp_path: Path):
        out = tmp_path / "out"
        (out / "analysis").mkdir(parents=True)
        duckdb.sql(
            f"COPY (SELECT 1 AS a UNION ALL SELECT 2) "
            f"TO '{out / 'analysis' / 'shapes.parquet'}' (FORMAT parquet)"
        )
        (out / "analysis" / "notes.txt").write_text("not ours")
        (out / "other.json").write_text("{}")
        (out / "report.json").write_text('{"a": 1}')

        write_manifest(out, [out / "report.json"])

        manifest = json.loads((out / MANIFEST_NAME).read_text())
        assert manifest["files"] == {
            "analysis/shapes.parquet": {
                "bytes": (out / "analysis" / "shapes.parquet").stat().st_size,
                "rows": 2,
            },
            "report.json": {"bytes": 8},
        }
        assert not (out / (MANIFEST_NAME + ".tmp")).exists()

    def test_failed_path_is_not_listed_as_a_file(self, tmp_path: Path):
        out = tmp_path / "out"
        (out / "diffs").mkdir(parents=True)
        stale = out / "diffs" / "stops.parquet"
        duckdb.sql(f"COPY (SELECT 1 AS a) TO '{stale}' (FORMAT parquet)")

        write_manifest(
            out,
            failures=[
                WriteFailure(stale, "could not remove"),
                WriteFailure(out / "id_matching", "matching failed"),
            ],
        )

        manifest = json.loads((out / MANIFEST_NAME).read_text())
        assert manifest["files"] == {}
        assert manifest["errors"] == [
            {"path": "diffs/stops.parquet", "error": "could not remove"},
            {"path": "id_matching", "error": "matching failed"},
        ]


class TestProgress:
    def test_reports_each_step_in_order(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        calls = []
        run_diff(
            base,
            new,
            generate_visualization_files=True,
            output_dir=tmp_path / "out",
            progress=lambda *args: calls.append(args),
        )
        assert calls == [
            ("matching", 0, 5),
            ("files", 1, 5),
            ("files", 2, 5),
            ("files", 3, 5),
            ("visualization", 4, 5),
            ("done", 5, 5),
        ]

    def test_steps_follow_the_options(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        calls = []
        run_diff(base, new, id_matching=False, progress=lambda *a: calls.append(a))
        assert calls == [
            ("files", 0, 3),
            ("files", 1, 3),
            ("files", 2, 3),
            ("done", 3, 3),
        ]

    def test_failing_callback_does_not_fail_the_diff(self, tmp_path: Path):
        base, new = _feeds(tmp_path)

        def fail(*_args):
            raise RuntimeError("database down")

        run = run_diff(base, new, progress=fail)
        assert run.diff.summary.files_modified_count == 1


class TestMemoryLimit:
    def test_connections_get_the_limit_inside_the_block(self):
        with memory_limit("300MB"), connect() as con:
            assert _setting(con, "memory_limit") == _limit_as_shown("300MB")
        with connect() as con, duckdb.connect() as default:
            assert _setting(con, "memory_limit") == _setting(default, "memory_limit")

    def test_applies_during_the_run(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        seen = []

        def look(phase, _done, _total):
            with connect() as con:
                seen.append((phase, _setting(con, "memory_limit")))

        run = run_diff(base, new, progress=look, duckdb_memory_limit="300MB")
        limit = _limit_as_shown("300MB")
        assert {value for phase, value in seen if phase != "done"} == {limit}
        assert run.parameters["duckdb_memory_limit"] == "300MB"

    def test_invalid_limit_is_refused(self, tmp_path: Path):
        base, new = _feeds(tmp_path)
        with pytest.raises(ValueError, match="invalid DuckDB memory limit"):
            run_diff(base, new, duckdb_memory_limit="lots")
        result = CliRunner().invoke(
            main,
            [str(base), str(new), "--output-dir", str(tmp_path / "out")]
            + ["--duckdb-memory-limit", "lots"],
        )
        assert result.exit_code == 1
        assert "invalid DuckDB memory limit" in result.output

    @pytest.mark.parametrize(
        "options",
        [
            {"large_file_threshold_bytes": None},
            {"id_matching": False, "large_file_threshold_bytes": 0},
            {
                "id_matching": False,
                "large_file_threshold_bytes": None,
                "generate_visualization_files": True,
            },
        ],
        ids=["matching", "duckdb_backend", "visualization"],
    )
    def test_running_out_fails_the_run(self, tmp_path: Path, options):
        # Not a diff by ID, a fallback to the in-memory engine or a skipped
        # file: the caller must learn the run needs more memory.
        base, new = _feeds(tmp_path)
        with pytest.raises(duckdb.OutOfMemoryException):
            run_diff(
                base,
                new,
                duckdb_memory_limit="1KB",
                output_dir=tmp_path / "out",
                **options,
            )

    def test_spills_under_the_spill_base(self, tmp_path: Path, monkeypatch):
        monkeypatch.setenv(DUCKDB_TMPDIR_ENV, str(tmp_path / "spill"))
        with connect() as con:
            spill = Path(_setting(con, "temp_directory"))
        assert spill.parent == tmp_path / "spill"
        assert not spill.exists()
