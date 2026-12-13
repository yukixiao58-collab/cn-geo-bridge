"""Regression cases for batch safety, CRS decisions and bounded MCP reports."""

import asyncio
import csv
from pathlib import Path
from time import perf_counter

import geopandas as gpd
import pytest
from fastmcp import Client
from pyproj import Transformer
from shapely.geometry import Point

from cn_geo_bridge import (
    cass_dat_bridge,
    clean_coords_csv,
    clean_coords_excel,
    crs_preflight_check,
    crs_preflight_check_file,
    fix_cn_encoding,
    mcp_server,
    reproject_coords,
)

DATA = Path(__file__).parents[1] / "sample_data"
OPTIONS = dict(target_crs="EPSG:4490", crs_justification="synthetic survey metadata")


@pytest.mark.parametrize("exists", [False, True])
def test_atomic_csv(tmp_path: Path, exists: bool) -> None:
    target = tmp_path / "out.csv"
    if exists:
        target.write_bytes(b"original")
    with pytest.raises(ValueError, match="line 3"):
        clean_coords_csv(DATA / "irregular_survey.csv", target, overwrite=exists)
    if exists:
        assert target.read_bytes() == b"original"
    else:
        assert not target.exists()


@pytest.mark.parametrize("record", ["B,105", 'B,"105,30'])
def test_incomplete_csv(tmp_path: Path, record: str) -> None:
    source = tmp_path / "input.csv"
    source.write_text("id,lon,lat\nA,105,31\n" + record, encoding="utf-8")
    target = tmp_path / "out.csv"
    with pytest.raises((ValueError, csv.Error)):
        clean_coords_csv(source, target)
    assert not target.exists()


def test_preflight_ragged_csv() -> None:
    with pytest.raises(ValueError, match="line 3"):
        crs_preflight_check_file(DATA / "irregular_survey.csv")


def test_mapping(tmp_path: Path) -> None:
    target = tmp_path / "out.csv"
    with pytest.raises(ValueError, match="distinct"):
        clean_coords_csv(DATA / "dirty_coords_sample.csv", target, lon_col="lat")
    with pytest.raises(ValueError, match="distinct"):
        clean_coords_excel(DATA / "messy_coords_sample.xlsx", target, lat_col="lon")
    for name in ("n_col", "z_col", "id_col", "code_col"):
        with pytest.raises(ValueError, match="distinct"):
            cass_dat_bridge(DATA / "swapped_zone35.csv", tmp_path / "out.dat", **{name: "E"})
    with pytest.raises(ValueError, match="distinct"):
        cass_dat_bridge(tmp_path / "src.gpkg", tmp_path / "out.dat", z_col="id")
    assert not list(tmp_path.iterdir())


def test_ambiguous(tmp_path: Path) -> None:
    source = DATA / "ambiguous_gbk.csv"
    report = fix_cn_encoding(source, tmp_path / "auto.csv")
    assert report.confidence < 1 and "GB18030" in report.warnings[0]
    manual = tmp_path / "manual.csv"
    assert not fix_cn_encoding(source, manual, source_encoding="gbk").warnings
    assert manual.read_text(encoding="utf8") == source.read_text(encoding="gbk")


def test_swapped() -> None:
    report = crs_preflight_check_file(
        DATA / "swapped_zone35.csv", declared_crs="EPSG:4523", **OPTIONS
    )
    assert not report.ready_for_reprojection and "swapped" in report.warnings[0]
    with pytest.raises(ValueError, match="axes"):
        reproject_coords([(3400000, 35500000)], source_crs="EPSG:4523", **OPTIONS)


@pytest.mark.parametrize("source", ["EPSG:4978", "EPSG:4979"])
def test_reject_3d(source: str) -> None:
    report = crs_preflight_check([(105, 30)], declared_crs=source, **OPTIONS)
    assert not report.ready_for_reprojection and "2D" in report.blocking_issues[0]


def test_mercator() -> None:
    xy = Transformer.from_crs(4326, 3857, always_xy=True).transform(121.47, 31.23)
    report = crs_preflight_check([xy], declared_crs="EPSG:3857", **OPTIONS)
    assert report.ready_for_reprojection and not report.has_zone_prefix
    for points in ([(35_500_000, 3400000)], [xy, (105, 30)]):
        assert not crs_preflight_check(
            points, declared_crs="EPSG:3857", **OPTIONS
        ).ready_for_reprojection


@pytest.mark.parametrize("ext", [".shp", ".gpkg"])
def test_file_conflict(tmp_path: Path, ext: str) -> None:
    path = tmp_path / ("survey" + ext)
    gpd.GeoDataFrame({"id": [1]}, geometry=[Point(105, 30)], crs=4326).to_file(path)
    conflict = crs_preflight_check_file(path, declared_crs="EPSG:4490", **OPTIONS)
    assert not conflict.ready_for_reprojection and "File CRS" in conflict.blocking_issues[-1]
    assert crs_preflight_check_file(
        path, declared_crs="OGC:CRS84", **OPTIONS
    ).ready_for_reprojection


def test_mcp_limits(tmp_path: Path) -> None:
    async def exercise() -> None:
        async with Client(mcp_server.mcp) as client:
            for name in ("messy_coords_sample.xlsx", "dirty_coords_sample.csv"):
                args = dict(
                    input_path=str(DATA / name),
                    output_path=str(tmp_path / (name + ".csv")),
                    detail_limit=0,
                )
                response = await client.call_tool("clean_dirty_coords", args)
                data = response.structured_content
                assert data["rows"] == [] and data["omitted_rows"] == data["total_rows"]
                assert data["failed_rows"] == 1
                args["detail_limit"] = 501
                args["output_path"] = str(tmp_path / "bad.csv")
                assert (
                    await client.call_tool("clean_dirty_coords", args, raise_on_error=False)
                ).is_error
            src = tmp_path / "bad.dat"
            src.write_text("bad\nbad\nA,,1,2,3\n", encoding="utf8")
            result = await client.call_tool(
                "cass_dat_bridge",
                dict(
                    input_path=str(src),
                    output_path=str(tmp_path / "cass.csv"),
                    strict=False,
                    detail_limit=1,
                ),
            )
            data = result.structured_content
            assert (
                data["failed_records"] == 2 and data["omitted_errors"] == len(data["errors"]) == 1
            )

    asyncio.run(exercise())


def test_large_csv(tmp_path: Path) -> None:
    src = tmp_path / "large.csv"
    dst = tmp_path / "clean.csv"
    src.write_text("id,lon,lat\n" + "0001,105,30\n" * 99999 + "0002,105,91\n", encoding="utf8")
    start = perf_counter()
    report = clean_coords_csv(src, dst, row_limit=50)
    print(f"100k CSV cleaning: {perf_counter() - start:.2f}s")
    assert report.total_rows == 100000 and report.failed_rows == 1 and len(report.rows) == 50
    with dst.open(encoding="utf8") as stream:
        assert sum(1 for _ in stream) == 100001
