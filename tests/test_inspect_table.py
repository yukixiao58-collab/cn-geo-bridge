"""Inspection must leave tables, worksheets, spatial layers and sidecars intact."""

from pathlib import Path

import geopandas as gpd
import openpyxl
import pytest
from shapely.geometry import Point, box

from cn_geo_bridge import inspect_table

DATA = Path(__file__).parents[1] / "sample_data"


def test_survey_header_and_nulls():
    source = DATA / "survey_axes.csv"
    before = source.read_bytes()
    report = inspect_table(source, preview_rows=1)
    assert report.row_count == 2 and report.omitted_rows == 1
    assert report.detected_encoding == "utf-8"
    assert report.preview_rows[0]["孔号"] == "ZK01"
    assert report.columns[-1].null_count == 1
    assert report.columns[-1].sample_values == ["砂岩"]
    assert report.candidate_columns.id_columns == ["孔号"]
    assert report.candidate_columns.depth_columns == ["终孔深度"]
    assert report.candidate_columns.z_or_elevation_columns == ["孔口高程"]
    assert "X=Northing, Y=Easting" in str(report.warnings)
    assert source.read_bytes() == before


def test_ambiguous_encoding():
    path = DATA / "ambiguous_gbk.csv"
    auto = inspect_table(path)
    assert auto.encoding_confidence == 0.5 and "GB18030" in auto.warnings[0]
    manual = inspect_table(path, source_encoding="gbk")
    assert manual.encoding_confidence == 1 and not manual.warnings
    assert "山" in str(manual.preview_rows)


def test_duplicate_ragged_and_bounded(tmp_path):
    path = tmp_path / "survey.csv"
    path.write_text(
        "id,id,id_2,,lon,lat\n"
        + "a,b,c, ,105,30,extra\n"
        + "d,"
        + "测" * 100
        + "\n"
        + "e,b,c,,1,2\n" * 50,
        encoding="utf-8-sig",
    )
    table = inspect_table(path, preview_rows=50)
    assert table.detected_encoding == "utf-8-sig"
    assert table.omitted_rows == 2 and table.row_count == 52
    assert len(table.columns) == len(table.preview_rows[0]) == 6
    assert table.preview_rows[0]["id_3"] == "b"
    assert table.preview_rows[1]["lat"] is None
    assert table.columns[3].null_count == 52
    assert table.columns[-1].non_null_count == 51
    assert len(table.columns[1].sample_values) == 3
    assert len(table.columns[1].sample_values[1]) == 80
    for word in ("duplicate", "blank", "2 ragged"):
        assert word in str(table.warnings).lower()
    for limit in (-1, 51):
        with pytest.raises(ValueError, match="preview_rows"):
            inspect_table(path, preview_rows=limit)


def test_excel(tmp_path):
    path = tmp_path / "table.xlsx"
    book = openpyxl.Workbook()
    try:
        book.active.title = "Empty"
        ws = book.create_sheet("测点")
        ws.append(["point_id", "X", "Y", "Z", "depth_m", None, "Z"])
        ws.append(["01", 30, 105, 0, 15, None, 1])
        book.save(path)
    finally:
        book.close()
    assert inspect_table(path).columns == []
    sheet = inspect_table(path, sheet_name=1)
    assert sheet == inspect_table(path, sheet_name="测点")
    assert sheet.sheet_names == ["Empty", "测点"] and sheet.active_sheet == "测点"
    assert sheet.candidate_columns.x_or_lon_columns == ["X"]
    assert sheet.candidate_columns.y_or_lat_columns == ["Y"]
    assert sheet.candidate_columns.depth_columns == ["depth_m"]
    assert sheet.preview_rows[0]["Z"] == "0"
    assert all(w in str(sheet.warnings) for w in ("Duplicate", "Blank", "X=Northing"))
    for index in (-1, "absent", 2):
        with pytest.raises(ValueError, match="worksheet"):
            inspect_table(path, sheet_name=index)
    path.rename(tmp_path / "closed.xlsx")


def test_cass(tmp_path):
    source = tmp_path / "points.dat"
    source.write_bytes((DATA / "cass_points_sample.dat").read_bytes() + b"\nbad\n")
    table = inspect_table(source, preview_rows=0)
    assert [c.name for c in table.columns] == ["id", "code", "E", "N", "Z"]
    assert table.omitted_rows == table.row_count == 5 and not table.preview_rows
    assert table.columns[1].null_count > 0
    assert "1 malformed" in str(table.warnings)


def test_gpkg_layers(tmp_path):
    path = tmp_path / "survey.gpkg"
    gpd.GeoDataFrame(geometry=[Point(105, 30)], crs=4326).to_file(path, layer="first")
    gpd.GeoDataFrame({"id": ["a", None]}, geometry=[box(104, 29, 106, 31), None], crs=4490).to_file(
        path, layer="boundaries"
    )
    before = path.read_bytes()
    first = inspect_table(path)
    assert first.layer_names == ["first", "boundaries"] and first.active_layer == "first"
    assert first.row_count == 1 and first.columns == []
    table = inspect_table(path, layer="boundaries")
    assert table.crs == "EPSG:4490" and table.geometry_types == ["Polygon"]
    assert table.preview_rows == [{"id": "a"}, {"id": None}]
    assert table.columns[0].null_count == 1
    with pytest.raises(ValueError, match="Unknown layer"):
        inspect_table(path, layer="absent")
    assert path.read_bytes() == before


@pytest.mark.parametrize("cpg", [False, True])
def test_shp(tmp_path, cpg):
    path = tmp_path / "survey.shp"
    gpd.GeoDataFrame({"id": ["钻孔一"]}, geometry=[Point(105, 30)], crs=4326).to_file(
        path, encoding="gbk"
    )
    if cpg:
        path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")
    else:
        path.with_suffix(".cpg").unlink()
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    table = inspect_table(path)
    assert table.preview_rows == [{"id": "钻孔一"}]
    assert table.geometry_types == ["Point"] and table.crs == "EPSG:4326"
    assert table.detected_encoding in ("gbk", "gb2312", "gb18030")
    assert ".cpg" in str(table.warnings)
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}


def test_gbk_survey_headers():
    table = inspect_table(DATA / "gbk_survey_points.csv")
    assert table.candidate_columns.id_columns == ["勘探孔编号"]
    assert table.candidate_columns.depth_columns == ["采样深度"]
