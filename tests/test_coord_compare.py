"""Two-epoch survey matching, raw-unit safeguards and flagged report exports."""

import csv
import math
from pathlib import Path

import geopandas as gpd
import openpyxl
import pytest
from pyproj import CRS
from shapely.geometry import LineString, Point, Polygon

from cn_geo_bridge.parsers._qc import Findings, Table, write_flags
from cn_geo_bridge.validators.compare import (
    CoordCompareReport,
    McpCoordCompareReport,
    _check_units,
    coord_compare,
)

DATA = Path(__file__).parents[1] / "sample_data"
BASE = DATA / "coord_compare_base.csv"
NEW = DATA / "coord_compare_new.csv"


def _csv(path: Path, rows: str) -> Path:
    path.write_text("id,E,N,Z\n" + rows, encoding="utf8")
    return path


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_samples_and_joined_locations(tmp_path):
    before = BASE.read_bytes(), NEW.read_bytes()
    target = tmp_path / "reports" / "joined.csv"
    report = coord_compare(BASE, NEW, target, z_col="Z", highlight=True)
    assert isinstance(report, CoordCompareReport)
    assert McpCoordCompareReport(**report.model_dump()).omitted_issues == 0
    assert (BASE.read_bytes(), NEW.read_bytes()) == before
    assert (report.baseline_format, report.new_format) == ("csv", "csv")
    assert (report.baseline_path, report.new_path, report.output_path) == (
        str(BASE),
        str(NEW),
        str(target),
    )
    assert (report.baseline_records, report.new_records) == (6, 5)
    assert report.matched_count == report.xy_compared_count == report.z_compared_count == 3
    assert report.exceeding_tolerance_count == 2
    assert report.added_count == report.removed_count == 1
    assert (report.error_count, report.warning_count) == (4, 2)
    assert report.issue_counts == {
        "duplicate_id_baseline": 2,
        "xy_exceeds_tolerance": 1,
        "z_exceeds_tolerance": 1,
        "added_point": 1,
        "removed_point": 1,
    }
    assert {(i.code, i.source, i.row_index) for i in report.issues} == {
        ("duplicate_id_baseline", "baseline", 5),
        ("duplicate_id_baseline", "baseline", 6),
        ("xy_exceeds_tolerance", "new", 3),
        ("z_exceeds_tolerance", "new", 1),
        ("removed_point", "baseline", 4),
        ("added_point", "new", 5),
    }
    assert any("Unknown CRS" in w and "raw source units" in w for w in report.warnings)
    assert not any("degrees" in w for w in report.warnings)
    rows = _rows(target)
    assert (
        list(rows[0])
        == (
            "point_id compare_status baseline_row new_row base_x base_y base_z new_x new_y new_z "
            "dx dy d_planar dz qc_status qc_issues"
        ).split()
    )
    assert [r["point_id"] for r in rows] == ["001", "002", "003", "004", "005", "005", "005", "006"]
    assert [r["compare_status"] for r in rows] == [
        "matched_ok",
        "exceeds_tolerance",
        "exceeds_tolerance",
        "removed",
        "duplicate_id",
        "duplicate_id",
        "duplicate_id",
        "added",
    ]
    assert [r["qc_issues"] for r in rows] == [
        "",
        "xy_exceeds_tolerance",
        "z_exceeds_tolerance",
        "removed_point",
        "duplicate_id_baseline",
        "duplicate_id_baseline",
        "duplicate_id_baseline",
        "added_point",
    ]
    assert (rows[2]["baseline_row"], rows[2]["new_row"]) == ("3", "1")
    assert all(not r["dx"] and not r["dz"] for r in rows[3:])
    plain = tmp_path / "plain.csv"
    coord_compare(BASE, NEW, plain, z_col="Z")
    assert plain.read_bytes() == target.read_bytes()


def test_signed_deltas_thresholds_and_independent_stats(tmp_path):
    base = _csv(tmp_path / "base.csv", "001,10,20,9\n1,10,20,5\nC,,25,1\nD,10,20,\n")
    new = _csv(tmp_path / "new.csv", "1,7,24,7\n001,16,12,4\nC,10,25,2\nD,10,20,1\n")
    output = tmp_path / "delta.csv"
    report = coord_compare(base, new, output, z_col="Z", xy_tolerance=5, z_tolerance=2)
    assert report.matched_count == 4
    assert report.xy_compared_count == report.z_compared_count == 3
    assert report.max_planar_diff == 10 and report.max_z_diff == 5
    assert report.rmse_planar == pytest.approx(math.sqrt((100 + 25 + 0) / 3))
    assert report.exceeding_tolerance_count == 1
    assert report.issue_counts == {
        "xy_exceeds_tolerance": 1,
        "z_exceeds_tolerance": 1,
        "missing_or_invalid_coord": 1,
        "missing_or_invalid_elevation": 1,
    }
    first, second, third, fourth = _rows(output)
    assert [float(first[key]) for key in ("dx", "dy", "d_planar", "dz")] == [6, -8, 10, -5]
    assert first["qc_issues"] == "xy_exceeds_tolerance;z_exceeds_tolerance"
    assert second["compare_status"] == "matched_ok" and second["qc_status"] == "ok"
    assert third["dx"] == "" and float(third["dz"]) == 1 and third["qc_status"] == "error"
    assert float(fourth["dx"]) == 0 and fourth["dz"] == "" and fourth["qc_status"] == "warning"
    assert third["compare_status"] == fourth["compare_status"] == "invalid"
    disabled = coord_compare(base, new, z_col="Z", xy_tolerance=10, z_tolerance=None)
    assert disabled.max_z_diff == 5 and disabled.exceeding_tolerance_count == 0
    xy_only = coord_compare(base, new)
    assert xy_only.z_compared_count == 0 and xy_only.max_z_diff is None
    assert "missing_or_invalid_elevation" not in xy_only.issue_counts


def test_invalid_values_no_valid_pairs(tmp_path):
    base = _csv(tmp_path / "a.csv", "A,inf,20,1\nB,20,30,NaN\nC,20,bad,\n")
    new = _csv(tmp_path / "b.csv", "A,20,30,-inf\nB,20,,2\nC,20,30,text\n")
    report = coord_compare(base, new, z_col="Z")
    assert report.matched_count == 3
    assert report.xy_compared_count == report.z_compared_count == 0
    assert report.max_planar_diff is report.rmse_planar is report.max_z_diff is None
    assert (report.error_count, report.warning_count) == (6, 1)
    assert [(i.source, i.row_index) for i in report.issues if i.severity == "warning"] == [
        ("baseline", 3)
    ]
    assert report.issue_counts == {"missing_or_invalid_coord": 3, "missing_or_invalid_elevation": 4}


def test_extreme_finite_distances_and_overflow(tmp_path):
    base = _csv(tmp_path / "base.csv", "A,0,0,0\nB,0,0,0\n")
    new = _csv(tmp_path / "new.csv", "A,1e308,0,1e308\nB,0,0,0\n")
    report = coord_compare(base, new, z_col="Z")
    assert report.rmse_planar == pytest.approx(1e308 / math.sqrt(2))
    target = tmp_path / "flags.csv"
    for row in ("A,-1e308,0,0\n", "A,0,0,-1e308\n"):
        other = _csv(tmp_path / "opposite.csv", row)
        with pytest.raises(ValueError, match="finite numeric range"):
            coord_compare(other, new, target, z_col="Z")
        assert not target.exists()


def test_duplicates_on_either_side_and_missing_ids(tmp_path):
    base = _csv(tmp_path / "a.csv", "A,1,2\nB,3,4\nB,3,4\n,5,6\n001,7,8\n")
    new = _csv(tmp_path / "b.csv", "A,1,2\nA,,4\nB,3,4\nB,3,4\n  ,5,6\n1,7,8\n")
    output = tmp_path / "joined.csv"
    report = coord_compare(base, new, output)
    assert report.matched_count == 0
    assert report.added_count == report.removed_count == 1
    assert report.issue_counts == {
        "duplicate_id_baseline": 2,
        "duplicate_id_new": 4,
        "missing_id": 2,
        "missing_or_invalid_coord": 1,
        "removed_point": 1,
        "added_point": 1,
    }
    for issue in report.issues:
        if issue.code.startswith("duplicate_id"):
            assert issue.severity == "error" and issue.code == f"duplicate_id_{issue.source}"
        if issue.code == "missing_id":
            assert issue.severity == "warning" and issue.record_id is None
    rows = _rows(output)
    assert len(rows) == 11
    assert rows[0]["qc_issues"] == "duplicate_id_new"
    assert [
        (r["point_id"], r["compare_status"]) for r in rows if r["point_id"] not in ("A", "B")
    ] == [("", "invalid"), ("001", "removed"), ("", "invalid"), ("1", "added")]


def test_xlsx_sheets_overrides_and_fallback(tmp_path):
    path = tmp_path / "points.xlsx"
    book = openpyxl.Workbook()
    try:
        book.active.append(["id", "E", "N", "Z"])
        book.active.append(["001", 500000, 3400000, 120])
        other = book.create_sheet("复测")
        other.append(["name", "east", "north", "height"])
        other.append(["001", 500003, 3400004, 121])
        book.save(path)
    finally:
        book.close()
    before = path.read_bytes()
    result = coord_compare(
        path,
        path,
        z_col="Z",
        baseline_sheet_name="Sheet",
        new_sheet_name=1,
        new_id_col="name",
        new_x_col="east",
        new_y_col="north",
        new_z_col="height",
    )
    assert result.baseline_format == result.new_format == "xlsx"
    assert result.matched_count == 1 and result.max_planar_diff == 5 and result.max_z_diff == 1
    assert result.exceeding_tolerance_count == 1
    with pytest.raises(ValueError, match="worksheet"):
        coord_compare(path, path, baseline_sheet_name=-1)
    assert path.read_bytes() == before


def test_mixed_dat_and_csv(tmp_path):
    dat = tmp_path / "points.dat"
    dat.write_bytes("测01,,1000,2000,3\n002,P,1003,2004,8,extra\n".encode("gbk"))
    csv_path = tmp_path / "survey.csv"
    csv_path.write_bytes("id,lon,lat,h\n测01,1003,2004,2\n002,1003,2004,8\n".encode("gbk"))
    report = coord_compare(dat, csv_path, new_z_col="h", source_encoding="gbk")
    assert (report.baseline_format, report.new_format) == ("dat", "csv")
    assert report.matched_count == 2 and report.xy_compared_count == 1
    assert report.max_planar_diff == report.rmse_planar == 5 and report.max_z_diff == 1
    assert report.issue_counts["missing_or_invalid_coord"] == 1
    reverse = coord_compare(csv_path, dat, z_col="h", source_encoding="gbk")
    assert reverse.max_planar_diff == 5 and reverse.max_z_diff == 1
    assert coord_compare(dat, csv_path, source_encoding="gbk").z_compared_count == 0
    same = coord_compare(dat, dat, source_encoding="gbk")
    assert same.max_planar_diff == same.rmse_planar == same.max_z_diff == 0


def test_gpkg_layers_and_crs(tmp_path):
    path = tmp_path / "points.gpkg"
    for layer, crs, point in (
        ("base", 3857, Point(1000, 2000)),
        ("new", 3857, Point(1003, 2004)),
        ("geographic", 4326, Point(105, 30)),
    ):
        gpd.GeoDataFrame(
            {"id": ["001", "002"], "height": [5, 8]}, geometry=[point, None], crs=crs
        ).to_file(path, layer=layer)
    before = path.read_bytes()
    report = coord_compare(path, path, baseline_layer="base", new_layer="new", z_col="height")
    assert report.baseline_format == report.new_format == "gpkg"
    assert report.matched_count == 2 and report.xy_compared_count == 1
    assert report.z_compared_count == 2 and report.max_planar_diff == 5
    assert not report.warnings
    assert report.issue_counts == {"missing_or_invalid_coord": 2, "xy_exceeds_tolerance": 1}
    with pytest.raises(ValueError, match="CRS mismatch"):
        coord_compare(path, path, new_layer="geographic")
    with pytest.raises(ValueError, match="layer"):
        coord_compare(path, path, baseline_layer="absent")
    degrees = coord_compare(path, path, baseline_layer="geographic", new_layer="geographic")
    assert len(degrees.warnings) == 1 and "degrees" in degrees.warnings[0]
    mixed = coord_compare(BASE, path)
    assert mixed.matched_count == 2 and any("Unknown CRS" in w for w in mixed.warnings)
    assert path.read_bytes() == before


@pytest.mark.parametrize("geom", [LineString([(1, 2), (2, 3)]), Polygon([(0, 0), (1, 0), (1, 1)])])
def test_gpkg_rejects_non_points(tmp_path, geom):
    path = tmp_path / "features.gpkg"
    gpd.GeoDataFrame({"id": ["A", "B"]}, geometry=[Point(1, 2), geom], crs=4326).to_file(path)
    with pytest.raises(ValueError, match="Point"):
        coord_compare(BASE, path)


def test_crs_less_gpkg_and_degree_heuristic(tmp_path):
    path = tmp_path / "unknown.gpkg"
    with pytest.warns(UserWarning, match="crs"):
        gpd.GeoDataFrame({"id": ["001"]}, geometry=[Point(500000, 3400000)]).to_file(path)
    assert any("Unknown CRS" in w for w in coord_compare(path, path).warnings)
    degrees = _csv(tmp_path / "lonlat.csv", "001,-180,-90\n")
    report = coord_compare(path, degrees)
    assert any(
        "degrees" in w and "not metres" in w and "xy_tolerance" in w for w in report.warnings
    )


def test_axis_order_alone_is_not_a_crs_mismatch():
    warnings = []
    _check_units(CRS("EPSG:4326"), CRS("OGC:CRS84"), iter(()), warnings)
    assert len(warnings) == 1 and "degrees" in warnings[0]


def test_xlsx_highlighting_and_inert_ids(tmp_path):
    base = _csv(tmp_path / "base.csv", "=1,10,20,5\nB,11,20,\nC,12,20,7\n")
    new = _csv(tmp_path / "new.csv", "C,12,20,7\nB,12,20,5\n")
    target = tmp_path / "flags.xlsx"
    coord_compare(base, new, target, z_col="Z", highlight=True)
    book = openpyxl.load_workbook(target)
    try:
        header, warning, error, ok = list(book.active.rows)
        assert warning[0].value == "=1" and warning[0].data_type == "s"
        assert error[-1].value == "missing_or_invalid_elevation;xy_exceeds_tolerance"
        for row, status, color in [(warning, "warning", "FCF3CF"), (error, "error", "FADBD8")]:
            assert row[-2].value == status
            for cell in row[-2:]:
                assert cell.fill.patternType == "solid"
                assert cell.fill.start_color.rgb.endswith(color)
                assert cell.fill.end_color.rgb.endswith(color)
            assert all(cell.fill.patternType is None for cell in row[:-2])
        assert ok[-2].value == "ok"
        assert all(cell.fill.patternType is None for cell in (*header, *ok))
    finally:
        book.close()


@pytest.mark.parametrize("kwargs", [{}, {"highlight": False}])
def test_write_flags_default_unstyled(tmp_path, kwargs):
    path = tmp_path / "plain.xlsx"
    findings = Findings()
    findings.add("survey", 1, "=1", "invalid", "Invalid value.")
    write_flags(Table(["id"], [("=1",)]), findings.issues, "survey", path, False, **kwargs)
    book = openpyxl.load_workbook(path)
    try:
        row = book.active[2]
        assert [c.value for c in row] == ["=1", "error", "invalid"]
        assert all(c.data_type == "s" and c.fill.patternType is None for c in row)
    finally:
        book.close()


def test_protect_both_inputs_and_existing_outputs(tmp_path):
    base = _csv(tmp_path / "base.csv", "A,1,2\n")
    new = _csv(tmp_path / "new.csv", "A,3,4\n")
    alias = tmp_path / "alias.csv"
    alias.hardlink_to(new)
    before = base.read_bytes(), new.read_bytes()
    for target in (base, new, alias):
        with pytest.raises(ValueError, match="different"):
            coord_compare(base, new, target, overwrite=True)
    assert (base.read_bytes(), new.read_bytes()) == before
    existing = tmp_path / "existing.csv"
    existing.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        coord_compare(base, new, existing)
    assert existing.read_bytes() == b"keep"
    coord_compare(base, new, existing, overwrite=True)
    assert _rows(existing)[0]["point_id"] == "A"
    with pytest.raises(ValueError, match="output"):
        coord_compare(base, new, tmp_path / "flags.dat")


@pytest.mark.parametrize("name", ["xy_tolerance", "z_tolerance"])
@pytest.mark.parametrize("value", [-1, math.nan, math.inf, -math.inf, True])
def test_invalid_tolerances(name, value):
    with pytest.raises(ValueError, match=name):
        coord_compare(BASE, NEW, **{name: value})


@pytest.mark.parametrize(
    "kwargs",
    [
        {"id_col": "E"},
        {"z_col": "id"},
        {"new_id_col": "N"},
        {"z_col": "Z", "new_z_col": "E"},
        {"new_x_col": "N", "new_y_col": "N"},
        {"id_col": "absent"},
        {"new_id_col": ""},
        {"new_z_col": "Z"},
    ],
)
def test_invalid_column_mappings(kwargs):
    with pytest.raises(ValueError):
        coord_compare(BASE, NEW, **kwargs)
