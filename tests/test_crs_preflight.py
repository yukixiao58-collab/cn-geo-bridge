"""Step 4 regression tests using synthetic survey points."""

from pathlib import Path

import geopandas as gpd
import openpyxl
import pytest
from pyproj import CRS
from shapely.geometry import Point, box

from cn_geo_bridge import (
    CrsPreflightReport,
    crs_preflight_check,
    crs_preflight_check_file,
    get_cached_transformer,
    reproject_coords,
)

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"
ZONE35 = (35500120.123, 3389010.456)
LOCAL = (500120.123, 3389010.456)
GEO = (105, 30)
REASON = "Survey control sheet confirms CGCS2000 and the project zone."


@pytest.mark.parametrize(
    "zone,epsg",
    [
        (13, 4491),
        (18, 4496),
        (23, 4501),
        (25, 4513),
        (35, 4523),
        (45, 4533),
    ],
)
def test_zone_candidates(zone: int, epsg: int) -> None:
    report = crs_preflight_check([(zone * 1_000_000 + 500000, 3389010)])
    assert isinstance(report, CrsPreflightReport)
    assert report.coordinate_kind == "projected_8digit_zone"
    assert report.has_zone_prefix and report.in_china_bounds
    assert report.detected_zone_numbers == [zone]
    assert report.suggested_epsg_candidates == [f"EPSG:{epsg}"]
    assert CRS.from_epsg(epsg).name.endswith(f"Gauss-Kruger zone {zone}")


def test_multiple_zones() -> None:
    report = crs_preflight_check(
        [ZONE35, (18100000, 0), (35900000, 6500000)],
        declared_crs="EPSG:4523",
        target_crs="EPSG:4490",
        crs_justification=REASON,
    )
    assert report.detected_zone_numbers == [18, 35]
    assert report.suggested_epsg_candidates == ["EPSG:4496", "EPSG:4523"]
    assert "multiple" in report.warnings[0]
    assert not report.ready_for_reprojection


def test_unprefixed() -> None:
    report = crs_preflight_check([LOCAL, (100000, 0), (900000, 6500000)])
    assert report.coordinate_kind == "projected_6digit_no_zone"
    assert report.in_china_bounds and not report.has_zone_prefix
    assert not report.suggested_epsg_candidates
    assert "central meridian" in report.warnings[0]


@pytest.mark.parametrize(
    "point,source,issue",
    [
        (ZONE35, "EPSG:4544", "Zone prefix mismatch"),
        (LOCAL, "EPSG:4523", "Missing zone prefix"),
        (ZONE35, "EPSG:4524", "Wrong zone"),
        (ZONE35, "EPSG:4490", "Geographic"),
        (GEO, "EPSG:4523", "Projected"),
    ],
)
def test_mismatches(point: tuple[float, float], source: str, issue: str) -> None:
    report = crs_preflight_check(
        [point],
        declared_crs=source,
        target_crs="EPSG:4490",
        crs_justification=REASON,
    )
    assert not report.ready_for_reprojection
    assert issue in report.blocking_issues[0]


def test_geographic_risk() -> None:
    outside = (-77, 38)
    report = crs_preflight_check([outside, GEO])
    assert report.coordinate_kind == "geographic_degrees"
    assert report.in_china_bounds and report.gcj02_bd09_risk
    assert report.suggested_epsg_candidates == ["EPSG:4490"]
    assert "GCJ-02 / BD-09" in report.warnings[0] and "100m" in report.warnings[0]
    assert not crs_preflight_check([outside]).gcj02_bd09_risk
    for lon in (80, 105):
        assert "swapped" in crs_preflight_check([(30, lon)]).warnings[0]


@pytest.mark.parametrize("hint", ["高德地图", "BD-09", "腾讯", "Amap", "GCJ02", "百度", "火星"])
def test_web_hint(hint: str) -> None:
    report = crs_preflight_check([ZONE35], source_hint=hint)
    assert report.gcj02_bd09_risk
    assert "100m" in report.warnings[0]


@pytest.mark.parametrize(
    "field,value",
    [
        ("declared_crs", "EPSG:4214"),
        ("declared_crs", "Beijing 1954"),
        ("declared_crs", "EPSG:4610"),
        ("declared_crs", "Xian 1980"),
        ("target_crs", "EPSG:21418"),
        ("target_crs", "EPSG:2327"),
        ("source_hint", "北京54"),
        ("source_hint", "西安80"),
        ("source_hint", "BJ54"),
        ("source_hint", "XA80"),
        ("source_hint", "survey EPSG:2442"),
        ("source_hint", "EPSG:21483"),
        ("source_hint", "urn:ogc:def:crs:EPSG::4214"),
    ],
)
def test_legacy_gate(field: str, value: str) -> None:
    options = dict(declared_crs="EPSG:4490", target_crs="EPSG:4326", crs_justification=REASON)
    options[field] = value
    report = crs_preflight_check([GEO], **options)
    assert report.legacy_datum_out_of_scope and not report.ready_for_reprojection
    assert any("7-parameter" in issue for issue in report.blocking_issues)


@pytest.mark.parametrize(
    "coords",
    [
        [],
        [(1, float("nan"))],
        [(float("inf"), 1)],
        [(1,)],
        [("1", 2)],
        [(True, 1)],
    ],
)
def test_bad_coords(coords: list) -> None:
    with pytest.raises(ValueError):
        crs_preflight_check(coords)


def test_unknown_patterns() -> None:
    for x in (24500000, 35099999, 35900001, 46500000):
        report = crs_preflight_check([(x, 3000000)])
        assert report.coordinate_kind == "projected_other" and report.warnings
    mixed = crs_preflight_check(
        [LOCAL, GEO], declared_crs="EPSG:4544", target_crs="EPSG:4490", crs_justification=REASON
    )
    assert mixed.coordinate_kind == "mixed_or_unknown" and mixed.warnings
    assert not mixed.ready_for_reprojection


def test_missing_and_invalid_crs() -> None:
    for value in (None, " ", "EPSG:99999999"):
        report = crs_preflight_check(
            [GEO],
            declared_crs=value,
            target_crs=value,
            crs_justification=REASON,
        )
        assert not report.ready_for_reprojection
        assert "declared_crs" in report.blocking_issues[0]
        assert "target_crs" in report.blocking_issues[1]


def test_reprojection_gate_and_xy() -> None:
    options = dict(source_crs="EPSG:4523", target_crs="EPSG:4490")
    for reason in (None, " \t"):
        with pytest.raises(ValueError, match="Explicit CRS justification"):
            reproject_coords([ZONE35], crs_justification=reason, **options)
    points = [ZONE35, (35500000, 0)]
    output, report = reproject_coords(points, crs_justification=REASON, **options)
    assert report.ready_for_reprojection and not report.requires_explicit_justification
    assert output[0] == pytest.approx((105.0012528551, 30.6214909435), abs=1e-8)
    assert output[1] == pytest.approx((105, 0))
    assert points[0] == ZONE35


def test_transformer_cache() -> None:
    get_cached_transformer.cache_clear()
    first = get_cached_transformer("EPSG:4523", "EPSG:4490")
    assert get_cached_transformer("EPSG:4523", "EPSG:4490") is first
    assert get_cached_transformer.cache_info().hits >= 1


@pytest.mark.parametrize(
    "filename,prefix",
    [
        ("cgcs2000_zone35_sample.csv", True),
        ("cass_points_sample.dat", False),
    ],
)
def test_survey_files(filename: str, prefix: bool) -> None:
    path = SAMPLES / filename
    before = path.read_bytes()
    report = crs_preflight_check_file(path)
    assert report.sample_count == 5 and report.has_zone_prefix is prefix
    assert report.x_range[0] == (ZONE35 if prefix else LOCAL)[0]
    assert report.y_range == (3389010.456, 3389045.12)
    assert path.read_bytes() == before


@pytest.mark.parametrize("suffix", [".gpkg", ".shp"])
def test_vector_read_only(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / ("survey" + suffix)
    geom = Point(*GEO) if suffix == ".gpkg" else box(104, 29, 106, 31)
    gpd.GeoDataFrame({"id": [1, 2]}, geometry=[geom, None], crs="EPSG:4490").to_file(path)
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    report = crs_preflight_check_file(path, target_crs="EPSG:4523", crs_justification=REASON)
    assert report.sample_count == 1 and report.ready_for_reprojection
    assert report.x_range == (105, 105) and report.y_range == (30, 30)
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_csv_columns_and_encoding(tmp_path: Path) -> None:
    path = tmp_path / "points.csv"
    path.write_text("经度,纬度\n105,30\n", encoding="gb18030")
    assert crs_preflight_check_file(path, x_col="经度", y_col="纬度").in_china_bounds
    bom = tmp_path / "bom.csv"
    bom.write_text("lon,lat,E,N\n105,30,1,2\n", encoding="utf-8-sig")
    assert crs_preflight_check_file(bom).x_range == (105, 105)


@pytest.mark.parametrize(
    "filename,data",
    [
        ("bad.csv", "lon,lat\n1,nan"),
        ("short.csv", "lon,lat\n1"),
        ("missing.csv", "x,y\n1,2"),
        ("bad.dat", "1,,1,2,3\nbad"),
        ("bad.txt", ""),
    ],
)
def test_bad_files(tmp_path: Path, filename: str, data: str) -> None:
    path = tmp_path / filename
    path.write_text(data, encoding="utf-8")
    with pytest.raises(ValueError):
        crs_preflight_check_file(path)


WORKBOOK = SAMPLES / "crs_preflight_sample.xlsx"


@pytest.mark.parametrize("sheet", [1, "Zone35"])
def test_xlsx_sheet_and_fallback(sheet: str | int) -> None:
    before = WORKBOOK.read_bytes()
    report = crs_preflight_check_file(WORKBOOK)
    assert report.sample_count == 2 and report.x_range == (105.25, 105.5)
    assert report.y_range == (30.5, 30.75)
    options = dict(declared_crs="EPSG:4523", target_crs="EPSG:4490", crs_justification=REASON)
    projected = crs_preflight_check_file(WORKBOOK, sheet_name=sheet, **options)
    assert projected.ready_for_reprojection and projected.detected_zone_numbers == [35]
    assert projected == crs_preflight_check_file(SAMPLES / "cgcs2000_zone35_sample.csv", **options)
    assert WORKBOOK.read_bytes() == before


@pytest.mark.parametrize("sheet", [-1, 2, "missing", ""])
def test_xlsx_missing_sheet(sheet: str | int) -> None:
    with pytest.raises(ValueError, match="worksheet"):
        crs_preflight_check_file(WORKBOOK, sheet_name=sheet)


def _workbook(tmp_path: Path, *rows: tuple) -> Path:
    path = tmp_path / "points.xlsx"
    book = openpyxl.Workbook()
    try:
        for row in rows:
            book.active.append(row)
        book.save(path)
    finally:
        book.close()
    return path


def test_xlsx_survey_axes(tmp_path: Path) -> None:
    path = _workbook(tmp_path, ("X", "Y"), (ZONE35[1], str(ZONE35[0])))
    swapped = crs_preflight_check_file(path, x_col="X", y_col="Y")
    assert "swapped" in swapped.warnings[0] and not swapped.ready_for_reprojection
    assert crs_preflight_check_file(path, x_col="Y", y_col="X") == crs_preflight_check([ZONE35])


@pytest.mark.parametrize("header", [("lon", "lon", "lat"), ("E", "N", "N"), ("lon", "N")])
def test_xlsx_invalid_headers(tmp_path: Path, header: tuple[str, ...]) -> None:
    path = _workbook(tmp_path, header, GEO)
    with pytest.raises(ValueError, match="distinct, unique XLSX"):
        crs_preflight_check_file(path)


def test_xlsx_column_selection(tmp_path: Path) -> None:
    path = _workbook(tmp_path, ("lon", "lat", "E", "N"), GEO + ZONE35)
    assert crs_preflight_check_file(path) == crs_preflight_check([GEO])
    for x_col in ("lat", "missing"):
        with pytest.raises(ValueError, match="distinct, unique XLSX"):
            crs_preflight_check_file(path, x_col=x_col)


@pytest.mark.parametrize("value", [None, "", " ", "30N", True, "nan", "-inf", "1e999", "=10+20"])
def test_xlsx_bad_cell(tmp_path: Path, value: object) -> None:
    path = _workbook(tmp_path, ("lon", "lat"), GEO, (105, value))
    with pytest.raises(ValueError, match="XLSX row 3.*finite.*lon, lat"):
        crs_preflight_check_file(path)
    path.rename(tmp_path / "closed.xlsx")


@pytest.mark.parametrize("rows", [(), (("lon", "lat"),)])
def test_xlsx_empty(tmp_path: Path, rows: tuple) -> None:
    with pytest.raises(ValueError, match="columns|At least one"):
        crs_preflight_check_file(_workbook(tmp_path, *rows))
