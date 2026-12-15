"""Chinese banner and multi-row headers, from raw records to flagged exports."""

from pathlib import Path
from unittest.mock import Mock

import openpyxl
import pytest

from cn_geo_bridge import coord_compare, inspect_table, survey_point_qc
from cn_geo_bridge.parsers._qc import Table, read_table

SAMPLE = Path(__file__).parents[1] / "sample_data" / "lizheng_banner_survey.xlsx"
NAMES = ["勘探点编号", "东坐标 (m)", "北坐标 (m)", "高程 (m)"]
MAPPING = dict(id_col=NAMES[0], x_col=NAMES[1], y_col=NAMES[2], z_col=NAMES[3])


def test_sample_banner_and_preview() -> None:
    before = SAMPLE.read_bytes()
    default = inspect_table(SAMPLE)
    assert any("banner" in w and "header_row=3" in w for w in default.warnings)
    assert default.columns[0].name == "勘探点测量成果表"
    assert default.row_count == 8  # Detection never silently skips records.
    table = read_table(SAMPLE, 0, None, [], header_row=3, header_rows=2)
    assert table.header == NAMES
    assert len(table.rows) == 4 and table.rows[-1][-1] is None
    report = inspect_table(
        SAMPLE, sheet_name="勘探点测量", header_row=3, header_rows=2, preview_rows=1
    )
    assert report.active_sheet == report.sheet_names[0] == "勘探点测量"
    assert [c.name for c in report.columns] == NAMES
    assert report.row_count == 4 and report.omitted_rows == 3
    assert report.preview_rows[0]["勘探点编号"] == "ZK01"
    assert report.columns[-1].null_count == 1
    assert report.candidate_columns.id_columns == [NAMES[0]]
    assert report.candidate_columns.x_or_lon_columns == [NAMES[1]]
    assert report.candidate_columns.y_or_lat_columns == [NAMES[2]]
    assert report.candidate_columns.z_or_elevation_columns == [NAMES[3]]
    assert not report.warnings and SAMPLE.read_bytes() == before


def test_merge_crossing_band_and_sparse_margins(tmp_path: Path) -> None:
    path = tmp_path / "lab.xlsx"
    book = openpyxl.Workbook()
    try:
        ws = book.active
        ws.append(["孔号", None, None, None, None, "项目名称"])
        ws.append([None, " 界限含水率 ", None, "含水率"])
        ws.append([None, "液限(%)", "塑限(%)", "(%)"])
        ws.merge_cells("A1:A3")
        ws.merge_cells("B2:C2")
        ws.append(["A", 35, 20, 22, "备注"])
        ws.append([])
        ws.append(["B", 36, 20, 0])
        ws["H10"] = "  "
        ws["Z1000"].number_format = "0.00"
        book.save(path)
    finally:
        book.close()
    table = read_table(path, 0, None, [], header_row=2, header_rows=2)
    assert table.header == ["孔号", "界限含水率 液限(%)", "界限含水率 塑限(%)", "含水率 (%)", ""]
    assert table.rows == [("A", 35, 20, 22, "备注"), (None,) * 5, ("B", 36, 20, 0, None)]
    assert read_table(path, 0, None, [], header_row=1001) == Table([], [])


@pytest.mark.parametrize("reader", ["inspect", "qc"])
@pytest.mark.parametrize("start", [1, 3])
def test_workbook_mode_and_close(monkeypatch: pytest.MonkeyPatch, reader: str, start: int) -> None:
    book = openpyxl.load_workbook(SAMPLE, read_only=start == 1, data_only=True)
    close = Mock(wraps=book.close)
    monkeypatch.setattr(book, "close", close)
    load = Mock(return_value=book)
    monkeypatch.setattr(openpyxl, "load_workbook", load)
    with pytest.raises(ValueError, match="worksheet"):
        if reader == "inspect":
            inspect_table(SAMPLE, sheet_name=2, header_row=start)
        else:
            read_table(SAMPLE, 2, None, [], header_row=start)
    load.assert_called_once_with(SAMPLE, read_only=start == 1, data_only=True)
    close.assert_called_once_with()


def test_csv_ragged_headers_and_data(tmp_path: Path) -> None:
    path = tmp_path / "lab.csv"
    path.write_text(
        '"项目名称：模拟\n第二行",,\n 孔号 , 含水率 ,取样深度\n孔号,(%),(m),备注\n'
        'A,30,2\n\n, , ,\nB,20,3,"粉土,黏土"\n',
        encoding="utf-8-sig",
    )
    table = read_table(path, 0, None, [], header_row=2, header_rows=2)
    assert table.header == ["孔号", "含水率 (%)", "取样深度 (m)", "备注"]
    assert table.rows == [("A", "30", "2", None), ("B", "20", "3", "粉土,黏土")]
    assert read_table(path, 0, None, [], header_row=9) == Table([], [])
    report = inspect_table(path, header_row=2, header_rows=2)
    assert report.row_count == 2 and report.preview_rows[0]["备注"] is None
    assert report.candidate_columns.depth_columns == ["取样深度 (m)"]
    assert "1 ragged" in str(report.warnings)
    extra = tmp_path / "extra.csv"
    extra.write_text("banner\nid,X,Y\na,1,2,3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Extra fields in data row 1"):
        read_table(extra, 0, None, [], header_row=2)
    assert "1 ragged" in str(inspect_table(extra, header_row=2).warnings)


def test_csv_legacy_names_and_five_rows(tmp_path: Path) -> None:
    path = tmp_path / "names.csv"
    path.write_text(" id , X \nid,Y\nid,X\nid,\nid,(m)\na,0\n", encoding="utf-8")
    assert read_table(path, 0, None, []).header == [" id ", " X "]
    table = read_table(path, 0, None, [], header_rows=5)
    assert table == Table(["id", "X Y X (m)"], [("a", "0")])


@pytest.mark.parametrize("at", [15, 16])
def test_csv_banner_window(tmp_path: Path, at: int) -> None:
    path = tmp_path / "lab.csv"
    path.write_text(
        "工程名称,示例,成果表\n" + "备注\n" * (at - 2) + "含水率(%),液限,塑限\n20,30,15\n",
        encoding="utf-8-sig",
    )
    report = inspect_table(path, preview_rows=0)
    assert report.row_count == at and not report.preview_rows
    assert ("header_row=" in str(report.warnings)) == (at == 15)
    assert inspect_table(path, header_row=at).row_count == 1


@pytest.mark.parametrize("rows", ["id,X\nA,X,Y", "标题\nid,X,X", "a,b,c\nid,X,Y"])
def test_no_false_banner(tmp_path: Path, rows: str) -> None:
    path = tmp_path / "plain.csv"
    path.write_text(rows, encoding="utf-8-sig")
    assert "header_row=" not in str(inspect_table(path).warnings)


def test_survey_and_lab_aliases(tmp_path: Path) -> None:
    ids = ["勘探点编号", "勘探点号", "试样编号", "样号", "井号", "孔号"]
    depths = "取土深度 取样深度 层顶深度 层底深度 层厚 终孔深度 静水位 动水位 降深（米）".split()
    heights = ["孔口标高", "孔口高程", "地面高程(m)", "标高", "高程"]
    path = tmp_path / "survey.csv"
    path.write_text(",".join(ids + depths + heights + ["X", "Y"]), encoding="utf-8-sig")
    report = inspect_table(path)
    assert report.candidate_columns.id_columns == ids
    assert report.candidate_columns.depth_columns == depths
    assert report.candidate_columns.z_or_elevation_columns == heights
    assert "X=Northing, Y=Easting" in str(report.warnings)


@pytest.mark.parametrize("field", ["header_row", "header_rows"])
@pytest.mark.parametrize("bad", [True, False, 0, -1, 1.0, "2", None])
def test_invalid_header_args(field: str, bad: object) -> None:
    with pytest.raises(ValueError, match=field):
        read_table(SAMPLE, 0, None, [], **{field: bad})


def test_validate_before_opening() -> None:
    with pytest.raises(ValueError, match="header_rows"):
        read_table(SAMPLE, 0, None, [], header_rows=6)
    with pytest.raises(ValueError, match="header_row"):
        inspect_table("missing.xlsx", header_row=False)
    with pytest.raises(ValueError, match="header_rows"):
        survey_point_qc("missing.csv", header_rows=1.0)
    with pytest.raises(ValueError, match="header_row"):
        coord_compare("missing.csv", "new.csv", baseline_header_row=0)
    with pytest.raises(ValueError, match="header_rows"):
        coord_compare("missing.csv", "new.csv", new_header_rows=6)


@pytest.mark.parametrize("path", ["survey.dat", "survey.GPKG", "survey.shp"])
@pytest.mark.parametrize("field", ["header_row", "header_rows"])
def test_non_tabular_rejection(path: str, field: str) -> None:
    with pytest.raises(ValueError, match=field):
        inspect_table(path, **{field: 2})
    if path.endswith(".shp"):
        return
    with pytest.raises(ValueError, match=field):
        survey_point_qc(path, **{field: 2})
    with pytest.raises(ValueError, match=field):
        coord_compare(path, SAMPLE, **{f"baseline_{field}": 2})
    with pytest.raises(ValueError, match=field):
        coord_compare(SAMPLE, path, **{f"new_{field}": 2})


def test_survey_point_flags(tmp_path: Path) -> None:
    before = SAMPLE.read_bytes()
    target = tmp_path / "checked.xlsx"
    report = survey_point_qc(SAMPLE, target, **MAPPING, header_row=3, header_rows=2, highlight=True)
    assert (report.total_records, report.valid_records) == (4, 3)
    assert [(i.row_index, i.code) for i in report.issues] == [
        (3, "zero_coord"),
        (4, "missing_or_invalid_elevation"),
    ]
    book = openpyxl.load_workbook(target)
    try:
        ws = book.active
        assert ws.max_row == 5 and list(next(ws.values)) == [*NAMES, "qc_status", "qc_issues"]
        assert ws["E2"].value == "ok" and ws["E2"].fill.patternType is None
        assert ws["E4"].value == "error" and ws["F4"].fill.fgColor.rgb.endswith("FADBD8")
        assert ws["E5"].value == "warning" and ws["E5"].fill.fgColor.rgb.endswith("FCF3CF")
    finally:
        book.close()
    assert SAMPLE.read_bytes() == before


def test_independent_comparison_headers(tmp_path: Path) -> None:
    new = tmp_path / "new.csv"
    new.write_text(
        "复测成果表\n勘探点编号,东坐标,北坐标,高程\n,(m),(m),(m)\n"
        "ZK02,500143.25,3400134.50,25.15\nZK01,500120.25,3400120.50,25.35\n",
        encoding="utf-8-sig",
    )
    before = new.read_bytes()
    qc = survey_point_qc(new, **MAPPING, header_row=2, header_rows=2)
    assert qc.total_records == qc.valid_records == 2
    target = tmp_path / "compared.xlsx"
    report = coord_compare(
        SAMPLE,
        new,
        target,
        **MAPPING,
        baseline_header_row=3,
        baseline_header_rows=2,
        new_header_row=2,
        new_header_rows=2,
        highlight=True,
    )
    assert (report.baseline_records, report.new_records, report.matched_count) == (4, 2, 2)
    assert report.removed_count == 2 and report.exceeding_tolerance_count == 1
    assert report.max_planar_diff == 5 and report.max_z_diff == 0
    book = openpyxl.load_workbook(target)
    try:
        ws = book.active
        assert list(ws.values)[2][:4] == ("ZK02", "exceeds_tolerance", 2, 1)
        assert ws["O3"].value == "error" and ws["P3"].value == "xy_exceeds_tolerance"
        assert ws["O3"].fill.fgColor.rgb.endswith("FADBD8")
    finally:
        book.close()
    assert new.read_bytes() == before


def test_single_csv_header_against_two_excel_rows(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.csv"
    baseline.write_text("初测成果表\nid,lon,lat\nZK01,500120.25,3400120.50\n", encoding="utf-8-sig")
    report = coord_compare(
        baseline,
        SAMPLE,
        baseline_header_row=2,
        new_header_row=3,
        new_header_rows=2,
        new_id_col=NAMES[0],
        new_x_col=NAMES[1],
        new_y_col=NAMES[2],
    )
    assert (report.matched_count, report.added_count, report.removed_count) == (1, 3, 0)
    assert report.max_planar_diff == 0
