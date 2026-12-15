"""Borehole interval QC across single tables, collars and Excel worksheets."""

import asyncio
import csv
from pathlib import Path

import openpyxl
import pytest
from fastmcp import Client

from cn_geo_bridge import borehole_strata_check, mcp_server

DATA = Path(__file__).parents[1] / "sample_data"
STRATA = DATA / "borehole_strata_sample.csv"
COLLAR = DATA / "borehole_collar_sample.csv"
OPTIONS = dict(
    lithology_col="lithology",
    top_elev_col="top_elev",
    bottom_elev_col="bottom_elev",
    collar_x_col="X",
    collar_y_col="Y",
)


def test_dual_table_and_export(tmp_path):
    before = STRATA.read_bytes(), COLLAR.read_bytes()
    target = tmp_path / "flags.csv"
    result = borehole_strata_check(STRATA, COLLAR, target, **OPTIONS)
    assert (result.borehole_count, result.strata_row_count, result.collar_row_count) == (3, 6, 3)
    assert (result.error_count, result.warning_count) == (4, 4)
    assert result.issue_counts == {
        "unsorted_strata": 1,
        "strata_overlap": 1,
        "strata_gap": 1,
        "orphan_borehole_id": 1,
        "collar_without_strata": 1,
        "incomplete_final_depth": 1,
        "elevation_mismatch": 1,
        "missing_lithology": 1,
    }
    issues = {item.code: item for item in result.issues}
    assert "0.5 m" in issues["strata_overlap"].message
    assert "1 m" in issues["strata_gap"].message
    assert issues["collar_without_strata"].source == "collar"
    assert issues["unsorted_strata"].row_index == 4
    with target.open(encoding="utf8") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["qc_status"] for row in rows] == ["ok", "ok", "error", "warning", "error", "error"]
    assert rows[2]["qc_issues"] == "strata_gap"
    assert rows[4]["lithology"] == "" and rows[5]["bh_id"] == "BH04"
    for path in (STRATA, COLLAR):
        with pytest.raises(ValueError, match="different"):
            borehole_strata_check(STRATA, COLLAR, path, overwrite=True)
    assert before == (STRATA.read_bytes(), COLLAR.read_bytes())
    with pytest.raises(FileExistsError):
        borehole_strata_check(STRATA, COLLAR, target)
    with pytest.raises(ValueError, match="qc_issues"):
        borehole_strata_check(target, output_path=tmp_path / "copy.csv")
    with pytest.raises(ValueError, match="output"):
        borehole_strata_check(STRATA, output_path=tmp_path / "x.dat")


def test_invalid_collar_fields(tmp_path):
    path = tmp_path / "collar.csv"
    path.write_text(
        "hole,X,Y,h,d\nBH01,1,2,100,10\nBH01,,2,,0\n,1,2,inf,nan\nBH02,1,bad,120,\nBH04,2,3,90,2\n",
        encoding="utf8",
    )
    result = borehole_strata_check(
        STRATA,
        path,
        collar_bh_id_col="hole",
        collar_x_col="X",
        collar_y_col="Y",
        collar_table_elev_col="h",
        collar_final_depth_col="d",
    )
    assert result.issue_counts["duplicate_borehole_id"] == 1
    assert result.issue_counts["missing_bh_id"] == 1
    assert result.issue_counts["missing_or_invalid_collar_coord"] == 2
    assert result.issue_counts["invalid_final_depth"] == 3
    assert result.issue_counts["exceeds_final_depth"] == 1
    assert [
        (i.row_index, i.severity)
        for i in result.issues
        if i.code == "missing_or_invalid_collar_elev"
    ] == [(2, "warning"), (3, "error")]


def test_invalid_intervals_and_sorted_continuity(tmp_path):
    path = tmp_path / "strata.csv"
    path.write_text(
        "bh_id,top_depth,bottom_depth\nA,4,6\nB,1,2\nA,0,4\nA,NaN,1\nA,-1,2\n"
        "A,0,-1\nA,5,5\nA,2,inf\n,0,5\nA,1,2\nA,6,7\n",
        encoding="utf8",
    )
    report = borehole_strata_check(path)
    assert report.collar_path is None and report.collar_row_count == 0
    assert report.issue_counts == {
        "unsorted_strata": 1,
        "nonzero_start_depth": 1,
        "invalid_depth_value": 2,
        "negative_depth": 2,
        "non_positive_thickness": 2,
        "missing_bh_id": 1,
        "strata_overlap": 1,
    }
    assert report.borehole_count == 2
    assert next(i for i in report.issues if i.code == "strata_overlap").row_index == 10


def test_single_table_metadata_elevations_and_tolerances(tmp_path):
    path = tmp_path / "strata.csv"
    path.write_text(
        "bh_id,top_depth,bottom_depth,h,d,t,b\n"
        "A,-0.0001,2,100,4,100,98.01\nA,2.0001,4.0001,100.01,4.0001,98,96\n"
        "B,0,1,200,2,nan,199\nB,1,3,201,4,198,inf\n"
        "C,0,2,50,4,50,48\nC,2,4,50,5,48,46\n",
        encoding="utf8",
    )
    options = dict(collar_elev_col="h", final_depth_col="d", top_elev_col="t", bottom_elev_col="b")
    report = borehole_strata_check(path, **options)
    assert report.issue_counts == {
        "inconsistent_single_table_meta": 2,
        "invalid_elevation_value": 2,
        "elevation_mismatch": 1,
        "exceeds_final_depth": 1,
    }
    assert all(i.record_id != "A" for i in report.issues)
    strict = borehole_strata_check(path, **options, depth_tolerance=0, elev_tolerance=0)
    assert strict.issue_counts["negative_depth"] == 1
    assert strict.issue_counts["exceeds_final_depth"] == 2
    assert strict.issue_counts["elevation_mismatch"] > 1


@pytest.mark.parametrize("shared", [True, False])
def test_workbooks(tmp_path, shared):
    path = tmp_path / "layers.xlsx"
    collar = path if shared else tmp_path / "holes.xlsx"
    book = openpyxl.Workbook()
    book.active.title = "分层"
    book.active.append(["bh_id", "top_depth", "bottom_depth", "h", "d", "top"])
    book.active.append(["001", 0, 3, 100, 4, 100])
    if not shared:
        book.save(path)
        book.close()
        book = openpyxl.Workbook()
    sheet = book.create_sheet("孔口")
    sheet.append(["bh_id", "h", "d"])
    sheet.append(["001", 101, 2])
    book.save(collar)
    book.close()
    before = path.read_bytes(), collar.read_bytes()
    options = dict(collar_elev_col="h", final_depth_col="d", top_elev_col="top")
    assert borehole_strata_check(path, **options).issue_counts == {"incomplete_final_depth": 1}
    output = tmp_path / "flags.xlsx"
    result = borehole_strata_check(
        path, collar, output, strata_sheet_name="分层", collar_sheet_name=1, **options
    )
    assert result.issue_counts == {"elevation_mismatch": 1, "exceeds_final_depth": 1}
    assert before == (path.read_bytes(), collar.read_bytes())
    book = openpyxl.load_workbook(output, read_only=True)
    try:
        header, data = list(book.active.values)
        assert header[-2:] == ("qc_status", "qc_issues")
        assert data[0] == "001" and data[-2] == "error"
        assert data[-1] == "elevation_mismatch;exceeds_final_depth"
    finally:
        book.close()


@pytest.mark.parametrize(
    "options",
    [
        {"top_depth_col": "bh_id"},
        {"bottom_depth_col": "bad"},
        {"lithology_col": "top_depth"},
        {"collar_x_col": "bh_id"},
        {"collar_table_elev_col": "X", "collar_x_col": "X"},
        {"collar_y_col": "absent"},
        {"depth_tolerance": -1},
        {"elev_tolerance": float("nan")},
    ],
)
def test_reject_bad_options(options):
    with pytest.raises(ValueError):
        borehole_strata_check(STRATA, COLLAR, **options)


def test_atomic_failure_and_duplicate_headers(tmp_path, monkeypatch):
    source = tmp_path / "duplicate.csv"
    source.write_text("bh_id,top_depth,bottom_depth,bottom_depth\nA,0,2,2\n", encoding="utf8")
    with pytest.raises(ValueError, match="unique"):
        borehole_strata_check(source)
    target = tmp_path / "old.xlsx"
    target.write_bytes(b"original")

    def fail(self, path):
        path.write_bytes(b"partial")
        raise OSError("simulated")

    monkeypatch.setattr(openpyxl.Workbook, "save", fail)
    with pytest.raises(OSError, match="simulated"):
        borehole_strata_check(STRATA, COLLAR, target, overwrite=True)
    assert target.read_bytes() == b"original"


def test_borehole_preview():
    async def exercise():
        async with Client(mcp_server.create_mcp_server("hydrogeo")) as client:
            args = dict(strata_path=str(STRATA), collar_path=str(COLLAR), **OPTIONS)
            for limit in (0, 2, 50):
                result = (
                    await client.call_tool("borehole_strata_check", args | {"detail_limit": limit})
                ).structured_content
                assert result["error_count"] == 4 and result["warning_count"] == 4
                assert len(result["issues"]) == min(limit, 8)
                assert result["omitted_issues"] + len(result["issues"]) == 8
            for limit in (-1, 501):
                response = await client.call_tool(
                    "borehole_strata_check", args | {"detail_limit": limit}, raise_on_error=False
                )
                assert response.is_error

    asyncio.run(exercise())


def test_lizheng_strata_thickness_check():
    report = borehole_strata_check(
        DATA / "lizheng_strata_sample.csv",
        bh_id_col="勘探点编号",
        top_depth_col="层顶深度(m)",
        bottom_depth_col="层底深度(m)",
        thickness_col="层厚(m)",
        lithology_col="岩土名称",
    )
    assert report.borehole_count == 2
    assert report.strata_row_count == 6
    assert report.issue_counts["thickness_mismatch"] == 1
    assert report.issue_counts["strata_overlap"] == 1
