"""Cross-tool checks for explicit Excel data merges and multi-row survey headers."""

import csv
from pathlib import Path
from unittest.mock import Mock

import openpyxl
import pytest

from cn_geo_bridge import (
    borehole_strata_check,
    clean_coords_csv,
    clean_coords_excel,
    coord_compare,
    crs_preflight_check_file,
    geotech_lab_check,
    inspect_table,
    pumping_test_check,
    reproject_coords_file,
    survey_point_qc,
)
from cn_geo_bridge.llm import clean_coordinates
from cn_geo_bridge.parsers._qc import read_table

BAND = dict(header_row=3, header_rows=2)
CLEAN = dict(lon_col="坐标 经度", lat_col="坐标 纬度", **BAND)
AXES = dict(x_col="坐标 经度", y_col="坐标 纬度", **BAND)
CRS = dict(target_crs="EPSG:3857", crs_justification="Synthetic WGS84 control points")
NAMES = ["id", "坐标 经度", "坐标 纬度", "备注"]


def _csv_rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


@pytest.fixture
def holes(tmp_path: Path) -> Path:
    """One merged hole, an unassigned sample, and collars sharing a final depth."""
    path = tmp_path / "holes.xlsx"
    book = openpyxl.Workbook()
    try:
        ws = book.active
        ws.append(["钻孔记录表"])
        ws.merge_cells("A1:F1")
        ws.append(["示例"])
        ws.append(["bh_id", "top_depth", "bottom_depth", "sample_id", "time_min", "water_level"])
        ws.append([])
        ws.merge_cells("A3:A4")
        for i in range(5):
            ws.append(["ZK01" if i == 0 else None, i, i + 1, f"S{i}", i, 12 - i])
        ws.merge_cells("A5:A8")
        collar = book.create_sheet("Collars")
        collar.append(["bh_id", "final_depth"])
        collar.append(["ZK02", 4])
        collar.append(["ZK01", None])
        collar.merge_cells("B2:B3")
        book.save(path)
    finally:
        book.close()
    return path


def test_inspect_and_borehole_only_fill_real_merges(holes: Path, tmp_path: Path) -> None:
    before = holes.read_bytes()
    original = inspect_table(holes, **BAND)
    assert any("fill_merged_data=true" in w for w in original.warnings)
    assert original.columns[0].null_count == 4
    filled = inspect_table(holes, fill_merged_data=True, **BAND)
    assert not filled.warnings and filled.columns[0].null_count == 1
    assert [r["bh_id"] for r in filled.preview_rows] == ["ZK01"] * 4 + [None]

    options = dict(strata_header_row=3, strata_header_rows=2, collar_sheet_name="Collars")
    default = borehole_strata_check(holes, holes, **options)
    assert default.issue_counts["missing_bh_id"] == 4
    assert default.issue_counts["invalid_final_depth"] == 1
    output = tmp_path / "flagged.csv"
    report = borehole_strata_check(holes, holes, output, fill_merged_data=True, **options)
    assert report.strata_row_count == 5 and report.borehole_count == 1
    assert [(i.row_index, i.code) for i in report.issues if i.severity == "error"] == [
        (5, "missing_bh_id")
    ]
    rows = _csv_rows(output)
    assert [r[0] for r in rows[1:]] == ["ZK01"] * 4 + [""]
    assert rows[5][-1] == "missing_bh_id"
    assert holes.read_bytes() == before


def test_lab_and_pumping_use_merged_ids(holes: Path) -> None:
    before = holes.read_bytes()
    lab = geotech_lab_check(
        holes,
        collar_path=holes,
        collar_sheet_name="Collars",
        bh_id_col="bh_id",
        bottom_depth_col="bottom_depth",
        fill_merged_data=True,
        **BAND,
    )
    assert [(i.row_index, i.code) for i in lab.issues] == [(5, "missing_bh_id")]
    pump = pumping_test_check(
        holes, level_mode="elevation", well_id_col="bh_id", fill_merged_data=True, **BAND
    )
    assert pump.well_count == 1 and pump.valid_records == 4
    assert [(i.row_index, i.code) for i in pump.issues] == [(5, "missing_well_id")]
    assert holes.read_bytes() == before


def test_default_header_merge_detection_and_both_surveys(tmp_path: Path) -> None:
    path = tmp_path / "points.xlsx"
    book = openpyxl.Workbook()
    try:
        book.active.title = "Base"
        for ws in (book.active, book.create_sheet("New")):
            ws.append(["id", "lon", "lat", " literal "])
            ws.append(["A", 105, 30, "a"])
            ws.append(["B", None, 31, "b"])
            ws.merge_cells("B2:B3")
        book.create_sheet("Empty").merge_cells("A1:B1")
        book.save(path)
    finally:
        book.close()
    before = path.read_bytes()
    assert "fill_merged_data=true" in str(inspect_table(path).warnings)
    assert "fill_merged_data" not in str(inspect_table(path, sheet_name="Empty").warnings)
    table = read_table(path, 0, None, [], fill_merged_data=True)
    assert table.header[-1] == " literal " and table.rows[1][1] == 105
    assert survey_point_qc(path).issue_counts == {"missing_or_invalid_coord": 1}
    assert survey_point_qc(path, fill_merged_data=True).valid_records == 2
    report = coord_compare(path, path, new_sheet_name="New", fill_merged_data=True)
    assert report.xy_compared_count == 2 and report.max_planar_diff == 0
    assert not report.issues and path.read_bytes() == before


def test_rectangular_merge_with_zero_and_blank_neighbors(tmp_path: Path) -> None:
    path = tmp_path / "zeros.xlsx"
    book = openpyxl.Workbook()
    try:
        ws = book.active
        ws.append(["a", "b", "c"])
        ws.append([None, 0])
        ws.merge_cells("B2:C4")
        book.save(path)
    finally:
        book.close()
    assert read_table(path, 0, None, [], fill_merged_data=True).rows == [(None, 0, 0)] * 3


@pytest.mark.parametrize("reader", ["qc", "inspect"])
def test_merge_mode_closes_on_error(
    holes: Path, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    book = openpyxl.load_workbook(holes, read_only=False, data_only=True)
    close = Mock(wraps=book.close)
    monkeypatch.setattr(book, "close", close)
    load = Mock(return_value=book)
    monkeypatch.setattr(openpyxl, "load_workbook", load)
    with pytest.raises(ValueError, match="worksheet"):
        if reader == "qc":
            read_table(holes, 9, None, [], fill_merged_data=True)
        else:
            inspect_table(holes, sheet_name=9, fill_merged_data=True)
    load.assert_called_once_with(holes, read_only=False, data_only=True)
    close.assert_called_once_with()


def _survey(path: Path, last_lat: object = 31) -> None:
    """Model the XLSX horizontal group label as repeated text in CSV."""
    rows = [
        ["测量成果表"],
        ["示例"],
        ["id", " 坐标 ", "坐标", "备注"],
        ["id", "经度", "纬度", None],
        ["001", 105, 30, "备注,一"],
        ["002", 106, last_lat, "二"],
    ]
    if path.suffix == ".csv":
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows(rows)
        return
    book = openpyxl.Workbook()
    try:
        book.active["A1"] = "=1+2"
        ws = book.create_sheet("测点")
        for row in rows:
            ws.append(row)
        for area in ("A1:D1", "A3:A4", "B3:C3", "D3:D4"):
            ws.merge_cells(area)
        ws["D6"] = "=1+3"
        book.save(path)
    finally:
        book.close()


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_clean_banner_and_dispatch(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / ("source" + suffix)
    _survey(path, "invalid")
    before = path.read_bytes()
    target = tmp_path / ("clean" + suffix)
    if suffix == ".csv":
        report = clean_coords_csv(path, target, **CLEAN)
        assert not target.read_bytes().startswith(b"\xef\xbb\xbf")
        rows = _csv_rows(target)
        assert read_table(path, 0, None, [], **BAND) == read_table(
            path, 0, None, [], fill_merged_data=True, **BAND
        )
    else:
        report = clean_coords_excel(path, target, sheet_name=1, **CLEAN)
        book = openpyxl.load_workbook(target)
        try:
            assert book.sheetnames == ["测点"]
            rows = list(book.active.values)
            assert rows[2][3] is None  # No cached result for the source formula.
        finally:
            book.close()
    assert [(r.row_index, r.point_id, r.status) for r in report.rows] == [
        (1, "001", "ok"),
        (2, "002", "error"),
    ]
    assert list(rows[0]) == [*NAMES, "lon_dd", "lat_dd", "parse_status", "parse_error"]
    assert len(rows) == 3 and rows[1][3] == "备注,一"
    assert tuple(map(float, rows[1][4:6])) == (105, 30)
    assert rows[2][-1] == report.rows[1].error
    exported = tmp_path / "dispatch.csv"
    result = clean_coordinates(
        input_path=str(path), output_path=str(exported), sheet_name="测点", row_limit=1, **CLEAN
    )
    assert result.total_rows == 2 and len(result.rows) == 1
    assert len(_csv_rows(exported)) == 3 and path.read_bytes() == before


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_banner_preflight_and_reprojection(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / ("source" + suffix)
    _survey(path)
    before = path.read_bytes()
    options = dict(sheet_name="测点", **AXES, **CRS)
    check = crs_preflight_check_file(path, declared_crs="EPSG:4326", **options)
    assert check.ready_for_reprojection and check.sample_count == 2
    assert check.x_range == (105, 106) and check.y_range == (30, 31)
    target = tmp_path / ("projected" + suffix)
    report = reproject_coords_file(path, target, source_crs="EPSG:4326", **options)
    assert report.preflight == check and report.transformed_records == 2
    if suffix == ".xlsx":
        book = openpyxl.load_workbook(target)
        try:
            ws = book["测点"]
            assert book.active["A1"].value == "=1+2" and ws["D6"].value == "=1+3"
            assert "B3:C3" in ws.merged_cells and ws["A1"].value == "测量成果表"
            assert ws["E3"].value == "x_reproj" and ws["E4"].value is None
        finally:
            book.close()
        table = read_table(target, 1, None, [], **BAND)
    else:
        table = read_table(target, 0, None, [])
    assert table.header == [*NAMES, "x_reproj", "y_reproj"]
    assert [row[0] for row in table.rows] == ["001", "002"]
    assert tuple(map(float, table.rows[0][-2:])) == pytest.approx((11688546.533, 3503549.844))
    assert float(table.rows[1][-1]) > float(table.rows[0][-1])
    with pytest.raises(ValueError, match="already exists"):
        reproject_coords_file(
            path, target, source_crs="EPSG:4326", overwrite=True, out_x_col=NAMES[1], **options
        )
    assert path.read_bytes() == before


@pytest.mark.parametrize("suffix, message", [(".csv", "CSV line 6"), (".xlsx", "XLSX row 6")])
def test_bad_survey_keeps_physical_row_number_and_target(
    tmp_path: Path, suffix: str, message: str
) -> None:
    path = tmp_path / ("source" + suffix)
    _survey(path, True)
    target = tmp_path / ("out" + suffix)
    target.write_bytes(b"existing")
    options = dict(sheet_name=1, **AXES)
    with pytest.raises(ValueError, match=message):
        crs_preflight_check_file(path, **options)
    with pytest.raises(ValueError, match=message):
        reproject_coords_file(
            path, target, source_crs="EPSG:4326", overwrite=True, **options, **CRS
        )
    assert target.read_bytes() == b"existing" and set(tmp_path.iterdir()) == {path, target}


def test_ragged_csv_aborts_staged_cleaning(tmp_path: Path) -> None:
    path = tmp_path / "survey.csv"
    _survey(path)
    with path.open("a", encoding="utf-8", newline="") as stream:
        stream.write("003,106\n")
    before = path.read_bytes()
    target = tmp_path / "out.csv"
    target.write_bytes(b"existing")
    with pytest.raises(ValueError, match="field count at CSV line 7"):
        clean_coords_csv(path, target, overwrite=True, **CLEAN)
    with pytest.raises(ValueError, match="field count at CSV line 7"):
        crs_preflight_check_file(path, **AXES)
    assert target.read_bytes() == b"existing" and path.read_bytes() == before
    assert set(tmp_path.iterdir()) == {path, target}


@pytest.mark.parametrize("operation", ["clean", "reproject"])
def test_staged_excel_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    path, target = tmp_path / "survey.xlsx", tmp_path / "out.xlsx"
    _survey(path)
    before = path.read_bytes()
    target.write_bytes(b"existing")

    def fail_save(book: openpyxl.Workbook, filename: Path) -> None:
        assert filename not in (path, target)
        filename.write_bytes(b"partial")
        raise OSError("simulated disk failure")

    monkeypatch.setattr(openpyxl.Workbook, "save", fail_save)
    with pytest.raises(OSError, match="disk failure"):
        if operation == "clean":
            clean_coords_excel(path, target, sheet_name=1, overwrite=True, **CLEAN)
        else:
            reproject_coords_file(
                path, target, sheet_name=1, overwrite=True, source_crs="EPSG:4326", **AXES, **CRS
            )
    assert target.read_bytes() == b"existing" and path.read_bytes() == before
    assert set(tmp_path.iterdir()) == {path, target}


def test_project_sample_retains_preflight_gate(tmp_path: Path) -> None:
    path = Path(__file__).parents[1] / "sample_data" / "lizheng_banner_survey.xlsx"
    before = path.read_bytes()
    axes = dict(x_col="东坐标 (m)", y_col="北坐标 (m)", **BAND)
    check = crs_preflight_check_file(path, **axes)
    assert check.sample_count == 4 and check.coordinate_kind == "mixed_or_unknown"
    target = tmp_path / "out.xlsx"
    with pytest.raises(ValueError, match="mixed or unknown"):
        reproject_coords_file(path, target, source_crs="EPSG:4326", **axes, **CRS)
    assert not target.exists() and path.read_bytes() == before


@pytest.mark.parametrize("suffix", [".dat", ".GPKG", ".shp"])
@pytest.mark.parametrize("field", ["header_row", "header_rows"])
def test_reject_non_tabular_header_before_io(suffix: str, field: str) -> None:
    with pytest.raises(ValueError, match=f"{field}.*not supported"):
        crs_preflight_check_file("missing" + suffix, **{field: 2})
    if suffix == ".GPKG":
        with pytest.raises(ValueError, match=f"{field}.*not supported"):
            reproject_coords_file(
                "missing.gpkg", "out.gpkg", source_crs="EPSG:4326", **CRS, **{field: 2}
            )


@pytest.mark.parametrize("field, value", [("header_row", True), ("header_rows", 6)])
def test_validate_before_opening(field: str, value: int) -> None:
    options = {field: value}
    with pytest.raises(ValueError, match=field):
        clean_coords_excel("missing.xlsx", "out.xlsx", **options)
    with pytest.raises(ValueError, match=field):
        clean_coords_csv("missing.csv", "out.csv", **options)
    with pytest.raises(ValueError, match=field):
        crs_preflight_check_file("missing.csv", **options)
    with pytest.raises(ValueError, match=field):
        reproject_coords_file("missing.xlsx", "out.xlsx", source_crs="EPSG:4326", **CRS, **options)


def test_header_boundary_merge_never_fabricates_data(tmp_path: Path) -> None:
    # Case 1: Single-row header with A1:A2 merged across header/data boundary.
    single = tmp_path / "cross_single.xlsx"
    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        ws.append(["bh_id", "top_depth", "bottom_depth"])
        ws.append([None, 0, 1])
        ws.merge_cells("A1:A2")
        wb.save(single)
    finally:
        wb.close()
    assert "fill_merged_data" not in str(inspect_table(single).warnings)
    rep1 = borehole_strata_check(single, fill_merged_data=True)
    assert rep1.issue_counts["missing_bh_id"] == 1
    assert any("header/data boundary" in w for w in rep1.warnings)

    # Case 2: Multi-row header (rows 2-3) with A2:A4 crossing into data row 4.
    multi = tmp_path / "cross_multi.xlsx"
    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        ws.append(["Banner"])
        ws.append(["bh_id", "top", "bottom"])
        ws.append([None, "(m)", "(m)"])
        ws.append([None, 0, 1])
        ws.merge_cells("A2:A4")
        wb.save(multi)
    finally:
        wb.close()
    rep2 = borehole_strata_check(
        multi,
        bh_id_col="bh_id",
        top_depth_col="top (m)",
        bottom_depth_col="bottom (m)",
        strata_header_row=2,
        strata_header_rows=2,
        fill_merged_data=True,
    )
    assert rep2.issue_counts["missing_bh_id"] == 1
    assert any("header/data boundary" in w for w in rep2.warnings)


def test_committed_merged_data_fixture_and_non_xlsx_merge_warning() -> None:
    sample_dir = Path(__file__).parents[1] / "sample_data"
    fixture = sample_dir / "merged_borehole_strata.xlsx"
    inspected = inspect_table(fixture, header_row=2)
    assert any("fill_merged_data=true" in w for w in inspected.warnings)

    report = borehole_strata_check(
        fixture,
        bh_id_col="孔号",
        top_depth_col="层顶深度(m)",
        bottom_depth_col="层底深度(m)",
        thickness_col="层厚(m)",
        lithology_col="岩土名称",
        strata_header_row=2,
        fill_merged_data=True,
    )
    assert report.borehole_count == 1
    assert report.strata_row_count == 4
    assert [(i.row_index, i.code) for i in report.issues] == [(4, "missing_bh_id")]

    # Non-XLSX inputs with fill_merged_data=True emit an explicit warning rather than silent no-op.
    csv_sample = sample_dir / "survey_qc_sample.csv"
    assert any("XLSX" in w for w in inspect_table(csv_sample, fill_merged_data=True).warnings)
    assert any("XLSX" in w for w in survey_point_qc(csv_sample, fill_merged_data=True).warnings)
    cmp_rep = coord_compare(
        sample_dir / "coord_compare_base.csv",
        sample_dir / "coord_compare_new.csv",
        fill_merged_data=True,
    )
    assert any("XLSX" in w for w in cmp_rep.warnings)
