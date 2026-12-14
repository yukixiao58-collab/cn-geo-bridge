"""Survey file formats, geometric checks, bounded previews and export safety."""

import asyncio
import csv
import random
from pathlib import Path

import geopandas as gpd
import openpyxl
import pandas as pd
import pytest
from fastmcp import Client
from shapely.geometry import LineString, Point

from cn_geo_bridge import mcp_server, survey_point_qc
from cn_geo_bridge.validators._neighbors import Point as IndexedPoint
from cn_geo_bridge.validators._neighbors import different_ids

SAMPLE = Path(__file__).parents[1] / "sample_data/survey_qc_sample.csv"


def test_csv_flags_and_totals(tmp_path):
    before = SAMPLE.read_bytes()
    target = tmp_path / "new" / "flags.csv"
    report = survey_point_qc(SAMPLE, target, z_col="Z", min_x=90, max_x=105, max_z=102)
    assert SAMPLE.read_bytes() == before
    assert (report.total_records, report.valid_records) == (8, 3)
    assert (report.error_count, report.warning_count) == (8, 5)
    assert report.issue_counts == {
        "missing_id": 1,
        "duplicate_id_exact": 1,
        "duplicate_id_conflict": 1,
        "missing_or_invalid_coord": 1,
        "missing_or_invalid_elevation": 2,
        "out_of_bounds_z": 1,
        "out_of_bounds_xy": 3,
        "zero_coord": 1,
        "suspected_axis_swap": 1,
        "same_coord_different_id": 1,
    }
    with target.open(encoding="utf8") as stream:
        rows = list(csv.reader(stream))
    assert [row[:-2] for row in rows] == list(csv.reader(before.decode().splitlines()))
    assert rows[0][-2:] == ["qc_status", "qc_issues"]
    assert rows[1][-2:] == ["ok", ""]
    assert rows[2][-2:] == ["warning", "duplicate_id_exact"]
    assert rows[3][-2:] == ["error", "duplicate_id_conflict"]
    assert rows[8][-2:] == ["error", "out_of_bounds_z;out_of_bounds_xy"]
    with pytest.raises(FileExistsError):
        survey_point_qc(SAMPLE, target)
    with pytest.raises(ValueError, match="qc_status"):
        survey_point_qc(target, tmp_path / "x.csv")
    with pytest.raises(ValueError, match="different"):
        survey_point_qc(SAMPLE, SAMPLE, overwrite=True)
    with pytest.raises(ValueError, match="output"):
        survey_point_qc(SAMPLE, tmp_path / "x.gpkg")


def test_xlsx_sheet_fallback_and_literal_text(tmp_path):
    path = tmp_path / "survey.xlsx"
    book = openpyxl.Workbook()
    sheet = book.create_sheet("测点")
    sheet.append(["id", "E", "N", "Z"])
    sheet.append(["001", 3400000, 35500000, None])
    sheet.append(["002", True, 0, "inf"])
    book.save(path)
    book.close()
    before = path.read_bytes()
    output = tmp_path / "out.xlsx"
    report = survey_point_qc(path, output, sheet_name="测点", z_col="Z")
    assert [issue.severity for issue in report.issues] == ["warning", "warning", "error", "error"]
    assert report.issue_counts["suspected_axis_swap"] == 1
    assert path.read_bytes() == before
    book = openpyxl.load_workbook(output, read_only=True)
    try:
        assert list(book.active.values)[1][:5] == ("001", 3400000, 35500000, None, "warning")
    finally:
        book.close()
    with pytest.raises(ValueError, match="distinct"):
        survey_point_qc(path, sheet_name=1, id_col="E")
    with pytest.raises(ValueError, match="worksheet"):
        survey_point_qc(path, sheet_name=-1)
    source = tmp_path / "gbk.csv"
    source.write_bytes("id,E,N,note\n测01,105,30,=1+1\n".encode("gbk"))
    survey_point_qc(source, output, source_encoding="gbk", overwrite=True)
    book = openpyxl.load_workbook(output, read_only=True)
    try:
        row = list(book.active.rows)[1]
        assert row[0].value == "测01" and row[3].data_type == "s" and row[3].value == "=1+1"
    finally:
        book.close()


def test_dat(tmp_path):
    path = tmp_path / "cass.dat"
    path.write_text(
        "A,,10,20,5\nA,,10,20,5\nbad\nB,,10,20,\nC,,nan,20,1\nD,,3,5,2,extra\n", encoding="utf8"
    )
    target = tmp_path / "flags.csv"
    result = survey_point_qc(path, target)
    assert result.file_format == "dat" and result.total_records == 6
    assert [i.row_index for i in result.issues if i.code == "missing_or_invalid_coord"] == [3, 5, 6]
    assert result.issue_counts["duplicate_id_exact"] == 1
    assert result.issue_counts["same_coord_different_id"] == 1
    assert result.issue_counts["missing_or_invalid_elevation"] == 2
    assert "extra,error" in target.read_text(encoding="utf8")


def test_gpkg_long_nullable_ids_and_heights(tmp_path):
    path = tmp_path / "nullable.gpkg"
    output = tmp_path / "out.xlsx"
    ids = pd.array([2**60 + 1, None], dtype="Int64")
    heights = pd.array([120, None], dtype="Int64")
    gpd.GeoDataFrame(
        {"id": ids, "height": heights}, geometry=[Point(1, 2), Point(2, 3)], crs=4326
    ).to_file(path)
    report = survey_point_qc(path, output, z_col="height", max_z=110)
    assert report.issue_counts == {
        "out_of_bounds_z": 1,
        "missing_id": 1,
        "missing_or_invalid_elevation": 1,
    }
    book = openpyxl.load_workbook(output, read_only=True)
    try:
        header, first, _ = list(book.active.values)
        assert first[header.index("id")] == str(2**60 + 1)
    finally:
        book.close()


def test_gpkg(tmp_path):
    source = tmp_path / "features.gpkg"
    gpd.GeoDataFrame({"other": [1]}, geometry=[Point(1, 2)], crs=4326).to_file(
        source, layer="first"
    )
    gpd.GeoDataFrame(
        {"name": ["A", "B", "C", "D"], "height": [1, 2, 3, 4], "note": ["x"] * 4},
        geometry=[Point(105, 30), None, Point(), LineString([(105, 30), (106, 31)])],
        crs=4326,
    ).to_file(source, layer="survey")
    before = source.read_bytes()
    assert survey_point_qc(source).issue_counts == {"missing_id": 1}
    output = tmp_path / "attr.csv"
    report = survey_point_qc(source, output, layer="survey", id_col="name", z_col="height", max_z=3)
    assert report.total_records == 4
    assert report.issue_counts["missing_or_invalid_coord"] == 2
    assert report.issue_counts["out_of_bounds_z"] == 1
    assert source.read_bytes() == before
    with output.open(encoding="utf8") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[3]["note"] == "x" and rows[1]["qc_status"] == "error"
    assert rows[0]["name"] == "A" and rows[0]["height"] == "1"
    with pytest.raises(ValueError, match="layer"):
        survey_point_qc(source, layer="absent")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"coord_tolerance": -1},
        {"coord_tolerance": float("nan")},
        {"min_x": 3, "max_x": 2},
        {"min_y": 1, "max_y": 0},
        {"min_z": 5, "max_z": 4},
        {"max_x": float("inf")},
        {"min_z": 1},
        {"x_col": "lat"},
        {"id_col": "lon"},
        {"z_col": "id"},
        {"z_col": "bad"},
    ],
)
def test_bad_options(kwargs):
    with pytest.raises(ValueError):
        survey_point_qc(SAMPLE, **kwargs)


def test_thresholds_and_missing_values(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text(
        "id,E,N,h\nA,-0.5,1,1\nA,2.5,5,1\nB,2.5,5,2\nC,5.6,9,1\nD,,3,inf\n", encoding="utf8"
    )
    report = survey_point_qc(path, z_col="h", coord_tolerance=5)
    assert report.issue_counts == {
        "duplicate_id_exact": 1,
        "same_coord_different_id": 1,
        "missing_or_invalid_coord": 1,
        "missing_or_invalid_elevation": 1,
    }
    exact = survey_point_qc(path, coord_tolerance=0)
    assert exact.issue_counts["duplicate_id_conflict"] == 1
    assert exact.issue_counts["same_coord_different_id"] == 1
    path.write_text("id,lon,lon,lat\n1,2,3,4\n", encoding="utf8")
    with pytest.raises(ValueError, match="unique"):
        survey_point_qc(path)


@pytest.mark.parametrize("dx,dy", [(2, 0), (-2, 1), (0, 2), (0, -2), (1, 2), (-1, -2)])
def test_dense_grid_against_pairwise_oracle(dx, dy):
    rng = random.Random(2718)
    points = []
    for row in range(1, 501):
        offset = row % 2
        points.append(
            IndexedPoint(
                row, str(offset), (rng.random() + dx * offset) / 2, (rng.random() + dy * offset) / 2
            )
        )
    expected = {
        p.row
        for i, p in enumerate(points)
        if any(p.identifier != q.identifier and p.distance(q) <= 1 for q in points[:i])
    }
    actual = different_ids(points, 1)
    assert set(actual) == expected
    for row, other in actual.items():
        assert other < row and points[row - 1].distance(points[other - 1]) <= 1


def test_large_cluster(tmp_path):
    path = tmp_path / "cluster.csv"
    path.write_text("id,E,N\n" + "A,10,20\n" * 10000 + "B,10,20\n" * 10000, encoding="utf8")
    report = survey_point_qc(path)
    assert report.issue_counts == {"duplicate_id_exact": 19998, "same_coord_different_id": 10000}
    assert report.valid_records == 20000


def test_survey_preview(tmp_path):
    async def exercise():
        async with Client(mcp_server.create_mcp_server("gis")) as client:
            args = dict(
                input_path=str(SAMPLE),
                z_col="Z",
                detail_limit=1,
                output_path=str(tmp_path / "all.csv"),
            )
            result = (await client.call_tool("survey_point_qc", args)).structured_content
            assert len(result["issues"]) == 1 and result["omitted_issues"] == 8
            assert result["valid_records"] == 5
            assert len((tmp_path / "all.csv").read_text(encoding="utf8").splitlines()) == 9
            args.pop("output_path")
            for limit in (-1, 501):
                args["detail_limit"] = limit
                assert (
                    await client.call_tool("survey_point_qc", args, raise_on_error=False)
                ).is_error

    asyncio.run(exercise())
