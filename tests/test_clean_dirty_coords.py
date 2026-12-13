import csv
from pathlib import Path

import openpyxl
import pytest

from cn_geo_bridge import (
    CoordParseResult,
    CsvCleanReport,
    CsvCleanRow,
    clean_coords_csv,
    clean_coords_excel,
    clean_dirty_coords,
)

SAMPLE = Path(__file__).parents[1] / "sample_data" / "dirty_coords_sample.csv"


@pytest.mark.parametrize(
    ("raw", "kind", "direction", "expected"),
    [
        ("104°23'45.2\"", "dms", None, 104.39588889),
        ("１０４°　２３′ ４５．２″", "dms", None, 104.39588889),
        ("１０４º２３＇４５．２＂", "dms", None, 104.39588889),
        ("104˚23‘45.2“", "dms", None, 104.39588889),
        ("104°23’45.2”W", "dms", "W", -104.39588889),
        ("东经104度23分45.2秒", "dms", "E", 104.39588889),
        ("北纬30度40分12.6秒", "dms", "N", 30.67016667),
        ("30°39'31.5\"N", "dms", "N", 30.65875),
        ("104°23.7533'", "dm", None, 104.39588833),
        ("30°42.5'S", "dm", "S", -30.70833333),
        ("北纬30度42.5分", "dm", "N", 30.70833333),
        ("104.395889", "dd", None, 104.395889),
        ("-104.395889", "dd", None, -104.395889),
        ("E104.395889", "dd", "E", 104.395889),
        ("104.395889°E", "dd", "E", 104.395889),
        ("东经104.395889°", "dd", "E", 104.395889),
        ("北纬30.6586", "dd", "N", 30.6586),
        ("西经180", "dd", "W", -180),
        ("南纬90", "dd", "S", -90),
        ("－０°３０′", "dm", None, -0.5),
        (" ＋１２．５ ", "dd", None, 12.5),
        ("0", "dd", None, 0),
    ],
)
def test_valid(raw: str, kind: str, direction: str | None, expected: float) -> None:
    result = clean_dirty_coords(raw)
    assert isinstance(result, CoordParseResult)
    assert result.raw == raw and result.success and result.error is None
    assert (result.format_detected, result.hemisphere) == (kind, direction)
    assert result.decimal_degrees == pytest.approx(expected, abs=1e-10)


@pytest.mark.parametrize(
    "raw",
    [
        "-10E",
        "N-10",
        "-10W",
        "南纬－10",
        "E10W",
        "104°60'",
        "104°75'10\"",
        "30°59'60\"",
        "30°0'61.1\"",
        "30°-1'",
        "91N",
        "90°0'0.000001\"S",
        "181E",
        "180.000000001W",
        "-181",
        "",
        "　 ",
        "待补测",
        "10° junk",
        "1 04",
        "1e3",
    ],
)
def test_invalid(raw: str) -> None:
    result = clean_dirty_coords(raw)
    assert not result.success and result.error
    assert result.format_detected == "unparseable"
    assert result.decimal_degrees is None and result.raw == raw


def test_sample(tmp_path: Path) -> None:
    before = SAMPLE.read_bytes()
    target = tmp_path / "output" / "points.csv"
    report = clean_coords_csv(SAMPLE, target)
    assert SAMPLE.read_bytes() == before
    assert isinstance(report, CsvCleanReport)
    assert (report.input_path, report.output_path) == (str(SAMPLE), str(target))
    assert (report.total_rows, report.cleaned_rows, report.failed_rows) == (5, 4, 1)
    with target.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == [
            "id",
            "name",
            "lon",
            "lat",
            "lon_dd",
            "lat_dd",
            "parse_status",
            "parse_error",
        ]
        output = list(reader)
    with SAMPLE.open(encoding="utf-8-sig", newline="") as stream:
        original = list(csv.DictReader(stream))
    for i, (source, saved, row) in enumerate(zip(original, output, report.rows, strict=True), 1):
        assert isinstance(row, CsvCleanRow)
        assert source.items() <= saved.items()
        assert (row.raw_lon, row.raw_lat) == (source["lon"], source["lat"])
        assert row.row_index == i and row.point_id == f"ZK{i:02}"
        assert saved["parse_status"] == row.status
        assert saved["parse_error"] == (row.error or "")
    expected = [
        (104.39588889, 30.65875),
        (104.39588889, 30.65875),
        (104.25833333, 30.67016667),
        (104.512345, 30.70833333),
    ]
    for i, pair in enumerate(expected):
        row = report.rows[i]
        assert row.status == "ok" and row.error is None
        assert (row.lon_dd, row.lat_dd) == pytest.approx(pair, abs=1e-10)
        saved_pair = float(output[i]["lon_dd"]), float(output[i]["lat_dd"])
        assert saved_pair == pytest.approx(pair, abs=1e-10)
    failed = report.rows[-1]
    assert failed.status == "error" and failed.error
    assert "lon:" in failed.error and "lat:" in failed.error
    assert failed.lon_dd is failed.lat_dd is None
    assert output[-1]["lon_dd"] == output[-1]["lat_dd"] == ""


def test_file_protection(tmp_path: Path) -> None:
    source = tmp_path / "input.csv"
    source.write_bytes(SAMPLE.read_bytes())
    target = tmp_path / "existing.csv"
    target.write_bytes(b"keep")
    with pytest.raises(ValueError):
        clean_coords_csv(source, source, overwrite=True)
    with pytest.raises(FileExistsError):
        clean_coords_csv(source, target)
    assert target.read_bytes() == b"keep"
    clean_coords_csv(source, target, overwrite=True)
    assert target.read_bytes() != b"keep"
    assert source.read_bytes() == SAMPLE.read_bytes()


def test_hard_link(tmp_path: Path) -> None:
    source = tmp_path / "input.csv"
    source.write_bytes(SAMPLE.read_bytes())
    alias = tmp_path / "alias.csv"
    alias.hardlink_to(source)
    with pytest.raises(ValueError):
        clean_coords_csv(source, alias, overwrite=True)
    assert source.read_bytes() == SAMPLE.read_bytes()


@pytest.mark.parametrize("header", ["", "id,lon", "lat,id", "lon,lat,lon", "lon,lat,lon_dd"])
def test_bad_header(tmp_path: Path, header: str) -> None:
    source = tmp_path / "input.csv"
    source.write_text(header, encoding="utf-8")
    target = tmp_path / "output.csv"
    with pytest.raises(ValueError):
        clean_coords_csv(source, target)
    assert not target.exists()


def test_axes_and_custom_columns(tmp_path: Path) -> None:
    source = tmp_path / "bom.csv"
    source.write_text(
        "编号,x,y\nA,10N,20W\nB,181,-90\nC,180,90.000000001\nD,-180,90\nE,1,\n",
        encoding="utf-8-sig",
    )
    report = clean_coords_csv(
        str(source),
        str(tmp_path / "result.csv"),
        lon_col="x",
        lat_col="y",
        id_col="编号",
    )
    assert report.failed_rows == 4
    assert [(r.point_id, r.lon_dd, r.lat_dd) for r in report.rows] == [
        ("A", None, None),
        ("B", None, -90),
        ("C", 180, None),
        ("D", -180, 90),
        ("E", 1, None),
    ]


EXCEL = SAMPLE.with_name("messy_coords_sample.xlsx")


@pytest.mark.parametrize(("suffix", "sheet"), [(".xlsx", 0), (".csv", "测点")])
def test_excel_sample(tmp_path: Path, suffix: str, sheet: str | int) -> None:
    before = EXCEL.read_bytes()
    target = tmp_path / "new" / ("cleaned" + suffix)
    report = clean_coords_excel(EXCEL, target, sheet_name=sheet)
    assert EXCEL.read_bytes() == before
    assert (report.total_rows, report.cleaned_rows, report.failed_rows) == (5, 4, 1)
    assert [row.point_id for row in report.rows] == [f"ZK{i:02}" for i in range(1, 6)]
    assert report.rows[3].raw_lon == "104.512345"
    assert (
        report.rows[-1].error
        == "lon: Minutes must be below 60; lat: Expected a DD, DM or DMS coordinate"
    )
    if suffix == ".xlsx":
        book = openpyxl.load_workbook(target, read_only=True, data_only=True)
        try:
            output = list(book["测点"].values)
            assert output[4][2] == 104.512345
        finally:
            book.close()
    else:
        assert not target.read_bytes().startswith(b"\xef\xbb\xbf")
        with target.open(encoding="utf-8", newline="") as stream:
            output = list(csv.reader(stream))
    assert list(output[0]) == [
        "id",
        "name",
        "lon",
        "lat",
        "lon_dd",
        "lat_dd",
        "parse_status",
        "parse_error",
    ]
    assert len(output) == 6
    for saved, expected in zip(
        output[1:5],
        [
            (104.39588889, 30.65875),
            (104.39588889, 30.65875),
            (104.25833333, 30.67016667),
            (104.512345, 30.70833),
        ],
        strict=True,
    ):
        assert (float(saved[4]), float(saved[5])) == pytest.approx(expected, abs=1e-10)
        assert saved[6] == "ok" and not saved[7]
    assert not output[-1][4] and not output[-1][5]
    assert output[-1][6] == "error" and output[-1][7] == report.rows[-1].error


def test_excel_selection_and_types(tmp_path: Path) -> None:
    source = tmp_path / "input.xlsx"
    book = openpyxl.Workbook()
    sheet = book.create_sheet("second")
    sheet.append(["编号", "x", "y"])
    sheet.append([1, 1e-7, -90])
    sheet.append(["B", True, None])
    sheet.append(["C", 45, "100N"])
    book.save(source)
    book.close()
    target = tmp_path / "out.csv"
    for sheet_name in [1, "second"]:
        report = clean_coords_excel(
            source,
            target,
            sheet_name=sheet_name,
            lon_col="x",
            lat_col="y",
            id_col="编号",
            overwrite=True,
        )
        assert report.failed_rows == 2
        first, second, third = report.rows
        assert (first.point_id, first.raw_lon, first.lon_dd, first.lat_dd) == (
            "1",
            "0.0000001",
            1e-7,
            -90,
        )
        assert (second.raw_lon, second.raw_lat) == ("True", "")
        assert third.lon_dd == 45 and third.lat_dd is None
    for invalid in [-1, 2, "absent"]:
        with pytest.raises(ValueError, match="worksheet"):
            clean_coords_excel(source, target, sheet_name=invalid, overwrite=True)


@pytest.mark.parametrize(
    "header", [[], ["lon"], ["lat"], ["lon", "lat", "lon"], ["lat", "lon", "parse_error"]]
)
def test_excel_bad_headers(tmp_path: Path, header: list[str]) -> None:
    source = tmp_path / "input.xlsx"
    book = openpyxl.Workbook()
    if header:
        book.active.append(header)
    book.save(source)
    book.close()
    target = tmp_path / "output.xlsx"
    target.write_bytes(b"keep")
    with pytest.raises(ValueError):
        clean_coords_excel(source, target, overwrite=True)
    assert target.read_bytes() == b"keep"


def test_excel_protection(tmp_path: Path) -> None:
    source = tmp_path / "input.xlsx"
    source.write_bytes(EXCEL.read_bytes())
    alias = tmp_path / "alias.xlsx"
    alias.hardlink_to(source)
    for path in (alias, source, tmp_path / "unsupported.xls"):
        with pytest.raises(ValueError):
            clean_coords_excel(source, path, overwrite=True)
    target = tmp_path / "out.xlsx"
    with pytest.raises(ValueError):
        clean_coords_excel(SAMPLE, target)
    target.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        clean_coords_excel(source, target)
    assert target.read_bytes() == b"keep"
    clean_coords_excel(source, target, overwrite=True)
    assert target.read_bytes() != b"keep"
    assert source.read_bytes() == EXCEL.read_bytes()
