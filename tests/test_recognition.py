"""Offline recognition API and transport regression cases."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import openpyxl
import pytest
from fastmcp import Client

from cn_geo_bridge import (
    cli,
    detect_geology_table,
    geotech_lab_check,
    inspect_table,
    mcp_server,
    suggest_column_mapping,
    survey_point_qc,
)

DATA = Path(__file__).resolve().parents[1] / "sample_data"


@pytest.mark.parametrize(
    ("filename", "kind", "field", "label"),
    [
        ("lizheng_geotech_sample.xlsx", "geotech", "moisture_col", "含水率 (%)"),
        ("lizheng_banner_survey.xlsx", "survey", "x_col", "东坐标 (m)"),
        ("lizheng_strata_sample.csv", "strata", "bottom_depth_col", "层底深度(m)"),
        ("borehole_collar_sample.csv", "collar", "collar_final_depth_col", "final_depth"),
        ("pumping_test_sample.csv", "pumping", "time_col", "time_min"),
        ("geotech_lab_sample.csv", "geotech", "void_ratio_col", "e"),
        ("borehole_strata_sample.csv", "strata", "lithology_col", "lithology"),
    ],
)
def test_recognition(filename, kind, field, label):
    path = DATA / filename
    before = path.read_bytes()
    report = suggest_column_mapping(path)
    assert detect_geology_table(path).table_type == report.table_type == kind
    assert report.mapping[field] == label
    if filename.endswith(".xlsx"):
        assert (report.header_row, report.header_rows) == (3, 2)
    if filename == "lizheng_geotech_sample.xlsx":
        assert report.units[field] == "%"
        assert (
            geotech_lab_check(
                path, header_row=3, header_rows=2, ratio_unit="percent", **report.mapping
            ).total_records
            > 0
        )
    assert path.read_bytes() == before


def test_multiple_axes_and_ids():
    path = DATA / "recognition_ambiguous.csv"
    r = suggest_column_mapping(path)
    assert set(r.ambiguous) == {"collar_bh_id_col", "collar_x_col", "collar_y_col"}
    assert not r.mapping.keys() & r.ambiguous.keys()
    assert r.units["collar_table_elev_col"] == "m"
    hidden = suggest_column_mapping(path, detail_limit=0)
    assert not hidden.mapping and not hidden.ambiguous and hidden.omitted_fields == 5


@pytest.mark.parametrize(
    "header", ["Hole_ID,From,To,Ni,Fe", "time,level,wl,wp", "id,price", "Hole_ID,depth,dip,azimuth"]
)
def test_unknown(header, tmp_path):
    p = tmp_path / "lab.csv"
    p.write_text(header)
    r = suggest_column_mapping(p)
    assert r.table_type == "unknown" and not r.mapping and not r.recommended_tool and r.warnings


def test_manual_and_duplicate(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes(("标题\n" * 16 + "时间,水位,水位\n(min),(m),(m)\n1,2,3\n").encode("gbk"))
    assert detect_geology_table(p, source_encoding="gbk").table_type == "unknown"
    r = suggest_column_mapping(p, header_row=17, header_rows=2, source_encoding="gbk")
    assert r.ambiguous["level_col"] == ["水位 (m)"] * 2
    assert r.units == {"time_col": "min"}
    for kwargs in ({"detail_limit": 501}, {"header_row": 0}, {"header_rows": 6}):
        with pytest.raises(ValueError):
            suggest_column_mapping(p, **kwargs)


@pytest.mark.parametrize("name", ["detect_geology_table", "suggest_column_mapping"])
def test_cli_mcp_same(name, capsys):
    path = str(DATA / "lizheng_geotech_sample.xlsx")
    assert cli.main([name.replace("_", "-"), path, "--detail-limit", "2"]) == 0
    expected = json.loads(capsys.readouterr().out)
    assert expected["available_in_profile"] is None
    assert expected["required_profiles"] == ["hydrogeo", "all"]

    async def run():
        async with Client(mcp_server.create_mcp_server("hydrogeo")) as client:
            result = await client.call_tool(name, {"input_path": path, "detail_limit": 2})
            data = dict(result.structured_content)
            assert data.pop("available_in_profile") is True
            expected_copy = dict(expected)
            expected_copy.pop("available_in_profile")
            assert data == expected_copy
        async with Client(mcp_server.create_mcp_server("core")) as core_client:
            core_result = await core_client.call_tool(name, {"input_path": path, "detail_limit": 2})
            assert core_result.structured_content["available_in_profile"] is False
            assert any("unavailable" in w for w in core_result.structured_content["warnings"])

    asyncio.run(run())


@pytest.mark.parametrize(
    ("header", "kind"),
    [
        ("HoleID,From_m,To_m,Au_ppm,Lithology,QAQC_Flag", "unknown"),
        ("BHID,SAMPLE_ID,FROM,TO,SiO2,Al2O3,Li,Sr", "unknown"),
        ("BHID,FROM,TO,ROCK_CODE", "strata"),
        ("BHID,X_MGA,Y_MGA,Z_MGA,DEPTH", "collar"),
        ("hole_id,x,y,z,azimuth,dip,length", "collar"),
    ],
)
def test_external_header_patterns(tmp_path, header, kind):
    path = tmp_path / "neutral.csv"
    path.write_text(header)
    r = suggest_column_mapping(path)
    assert r.table_type == kind
    if kind == "unknown":
        assert not r.mapping and "assay" in r.warnings[0]


@pytest.mark.parametrize("ref", ["A1:C2", "A1:A3", "A1:A1"])
def test_stale_dimensions_do_not_hide_points(tmp_path, ref):
    book = openpyxl.Workbook()
    for row in (["id", "x", "y"], ["A", 10, 20], ["A", 0, 0]):
        book.active.append(row)
    buf = BytesIO()
    book.save(buf)
    book.close()
    path = tmp_path / "short.xlsx"
    with ZipFile(buf) as src, ZipFile(path, "x") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                assert b"A1:C3" in data
                data = data.replace(b"A1:C3", ref.encode())
            dst.writestr(name, data)
    before = path.read_bytes()
    report = suggest_column_mapping(path)
    assert report.checked_rows == inspect_table(path).row_count == 2
    assert any("understated" in w for w in report.warnings)
    qc = survey_point_qc(path, **report.mapping)
    assert qc.total_records == 2 and qc.issue_counts["zero_coord"] == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("header", "key"),
    [
        ("bh_id,from(cm),to(m),lithology", "top_depth_col"),
        ("sample_id,rho(kg/m3),rho_d(g/cm3),gs", "wet_density_col"),
        ("time,level(mm),well_id,stage", "level_col"),
    ],
)
def test_unsafe_units(tmp_path, header, key):
    path = tmp_path / "units.csv"
    path.write_text(header + "\nA,100,2,sand\n", encoding="utf8")
    r = suggest_column_mapping(path)
    assert key not in r.mapping and "Unsupported unit" in r.blocked[key]


@pytest.mark.parametrize("header", ["sample_id,E,N,Z", "Sample_ID,Li,Sr"])
def test_weak_aliases(tmp_path, header):
    path = tmp_path / "weak.csv"
    path.write_text(header)
    assert detect_geology_table(path).table_type == "unknown"


@pytest.mark.parametrize("content", ["id,x,y\nE,N,Z\nA,1,2", "time,level\nM,\n1,2"])
def test_data_is_not_header(tmp_path, content):
    path = tmp_path / "observations.csv"
    path.write_text(content)
    r = suggest_column_mapping(path)
    assert (r.header_row, r.header_rows, r.checked_rows) == (1, 1, 2)


def test_missing_values_and_real_zero():
    r = suggest_column_mapping(DATA / "recognition_missing.csv")
    assert r.checked_rows == 3
    assert r.missing_rates["time_col"] == 1
    assert r.missing_rates["level_col"] == pytest.approx(2 / 3)
    assert "time_col" in r.blocked and "time_col" not in r.mapping
    assert r.mapping["level_col"] == "water_level"
    assert any("2/3" in c for c in r.confirmations)


def test_mixed_axes(tmp_path):
    path = tmp_path / "mixed.csv"
    path.write_text("id,X(度),Y(m)\nA,110,15\n", encoding="utf8")
    report = suggest_column_mapping(path)
    assert set(report.blocked) == {"x_col", "y_col"}
    assert report.mapping == {"id_col": "id"}


def test_single_explicit_unit_row(tmp_path):
    path = tmp_path / "one.csv"
    path.write_text("time,level\n,(cm)\n0,100\n")
    r = suggest_column_mapping(path)
    assert r.header_rows == 2 and r.checked_rows == 1 and "level_col" in r.blocked
