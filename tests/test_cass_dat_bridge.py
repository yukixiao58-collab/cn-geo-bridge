"""Step 2 conversion, error reporting and file safety checks."""

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry

from cn_geo_bridge import (
    CassBridgeReport,
    CassPoint,
    CassRowError,
    cass_dat_bridge,
    format_cass_dat_line,
    parse_cass_dat_line,
    read_cass_dat,
)

SAMPLE = Path(__file__).resolve().parents[1] / "sample_data" / "cass_points_sample.dat"


def test_parse_and_format() -> None:
    point = parse_cass_dat_line(" P01 , , 500120.000 , 3389012.789 , -12.45 \r\n")
    assert point == CassPoint(
        point_id="P01", easting=500120, northing=3389012.789, elevation=-12.45
    )
    assert format_cass_dat_line(point) == "P01,,500120,3389012.789,-12.45"
    coded = parse_cass_dat_line(" A , 001 ,1e20,1e-8,0")
    assert format_cass_dat_line(coded) == "A,001,100000000000000000000,0.00000001,0"


@pytest.mark.parametrize(
    "line",
    [
        "P01,500000,3380000,500",
        "P,,1,2,3,4",
        "ID,,E,N,Z",
        " ,,1,2,3",
        "P,,1,,3",
        "P,,oops,2,3",
        "P,,NaN,2,3",
        "P,,1,inf,3",
        "P,,1,2,-inf",
    ],
)
def test_bad_line(line: str) -> None:
    with pytest.raises(ValueError, match="Line 8"):
        parse_cass_dat_line(line, 8)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("point_id", " "),
        ("point_id", "a,b"),
        ("point_id", "A\n"),
        ("code", "a,b"),
        ("code", "\r"),
        ("code", "a\nb"),
        ("easting", float("nan")),
        ("northing", float("inf")),
        ("elevation", float("-inf")),
    ],
)
def test_bad_output_field(field: str, value: str | float) -> None:
    point = parse_cass_dat_line("P,,1,2,3").model_copy(update={field: value})
    with pytest.raises(ValueError):
        format_cass_dat_line(point)


@pytest.mark.parametrize("suffix,crs", [(".csv", None), (".gpkg", None), (".gpkg", "EPSG:4544")])
def test_round_trip(tmp_path: Path, suffix: str, crs: str | None) -> None:
    original = SAMPLE.read_bytes()
    intermediate = tmp_path / "new" / ("points" + suffix)
    out = tmp_path / "return.DAT"
    report = cass_dat_bridge(SAMPLE, intermediate, crs=crs, layer="survey")
    assert isinstance(report, CassBridgeReport)
    assert report.direction == f"dat_to_{suffix[1:]}"
    assert report.total_records == report.converted_records == 5
    assert report.failed_records == 0 and report.errors == []
    assert report.crs == crs
    if suffix == ".csv":
        assert intermediate.read_bytes().startswith(
            b"id,code,E,N,Z\nZK01,,500120.123,3389010.456,501.23\n"
        )
    else:
        frame = gpd.read_file(intermediate)
        assert list(frame.columns) == ["id", "code", "E", "N", "Z", "geometry"]
        assert (frame.crs.to_string() if frame.crs is not None else None) == crs
        assert all(isinstance(g, Point) and g.has_z for g in frame.geometry)
        assert list(frame.geometry[0].coords) == [(500120.123, 3389010.456, 501.23)]
    saved = intermediate.read_bytes()
    reverse = cass_dat_bridge(intermediate, out)
    assert reverse.direction == f"{suffix[1:]}_to_dat"
    assert reverse.crs == crs
    assert out.read_bytes().startswith(b"ZK01,,500120.123,3389010.456,501.23\n")
    assert b"\r" not in out.read_bytes()
    assert out.read_text().splitlines()[2] == "ZK03,141101,500132.456,3389020.321,498.76"
    assert out.read_text().splitlines()[-1] == "ZK05,,500148.9,3389045.12,-12.45"
    assert read_cass_dat(out) == read_cass_dat(SAMPLE)
    assert intermediate.read_bytes() == saved and SAMPLE.read_bytes() == original


@pytest.mark.parametrize("encoding", ["gbk", "utf-8-sig"])
def test_chinese_and_optional_code(tmp_path: Path, encoding: str) -> None:
    dat, source = tmp_path / "input.dat", tmp_path / "input.CSV"
    line = "控制点1,,500100,3389000,500"
    dat.write_bytes(line.encode(encoding))
    assert read_cass_dat(dat) == ([parse_cass_dat_line(line)], [])
    assert read_cass_dat(dat, encoding=encoding) == read_cass_dat(dat)
    source.write_bytes("编号,x,y,h\n控制点1,500100,3389000,500".encode(encoding))
    out = tmp_path / "new.dat"
    cass_dat_bridge(source, out, id_col="编号", e_col="x", n_col="y", z_col="h")
    assert out.read_bytes() == (line + "\n").encode()


def test_csv_errors(tmp_path: Path) -> None:
    source, out = tmp_path / "in.csv", tmp_path / "out.dat"
    source.write_text("id,E,N\nA,1,2")
    with pytest.raises(ValueError):
        cass_dat_bridge(source, out, strict=False)
    source.write_bytes(b'id,E,N,Z\n"A,B",1,2,3\n"A\nB",1,2,3\nC,1,2\n001,1,2,0')
    report = cass_dat_bridge(source, out, strict=False)
    assert [error.line_number for error in report.errors] == [2, 3, 5]
    assert out.read_bytes() == b"001,,1,2,0\n"


def test_gpkg_height_and_null_code(tmp_path: Path) -> None:
    source, out = tmp_path / "in.gpkg", tmp_path / "out.dat"
    frame = gpd.GeoDataFrame(
        {"name": ["A", "B", "C"], "code": [None, " 01 ", "x"], "height": [-1, 0, None]},
        geometry=[Point(1, 2), Point(3, 4), Point(5, 6)],
        crs="EPSG:4544",
    )
    frame.to_file(source, layer="other")
    with pytest.raises(ValueError, match="ID column"):
        cass_dat_bridge(source, out)
    report = cass_dat_bridge(source, out, id_col="name", z_col="height", strict=False)
    assert report.failed_records == 1 and report.errors[0].line_number == 3
    assert out.read_bytes() == b"A,,1,2,-1\nB,01,3,4,0\n"


@pytest.mark.parametrize("geom", [Point(1, 2), Polygon([(0, 0), (1, 0), (0, 1)]), None, Point()])
def test_invalid_feature(tmp_path: Path, geom: BaseGeometry | None) -> None:
    source, out = tmp_path / "in.gpkg", tmp_path / "out.dat"
    gpd.GeoDataFrame({"id": ["A"]}, geometry=[geom], crs="EPSG:4544").to_file(source)
    with pytest.raises(ValueError, match="Point"):
        cass_dat_bridge(source, out)
    assert not out.exists()


def test_geometry_precedes_attributes(tmp_path: Path) -> None:
    source, out = tmp_path / "in.gpkg", tmp_path / "out.dat"
    gpd.GeoDataFrame(
        {"id": ["A"], "E": [7], "N": [8], "Z": [9]},
        geometry=[Point(1, 2, -3)],
        crs="EPSG:4544",
    ).to_file(source)
    cass_dat_bridge(source, out)
    assert out.read_bytes() == b"A,,1,2,-3\n"


def test_invalid_csv_preserves_dat(tmp_path: Path) -> None:
    source, out = tmp_path / "in.csv", tmp_path / "out.dat"
    source.write_bytes(b'id,E,N,Z\nA,1,2,3\n"B,C",1,2,3')
    out.write_bytes(b"original")
    with pytest.raises(ValueError, match="commas"):
        cass_dat_bridge(source, out, overwrite=True)
    assert out.read_bytes() == b"original"


def test_mixed_dat(tmp_path: Path) -> None:
    source, out = tmp_path / "input.dat", tmp_path / "new" / "out.csv"
    source.write_bytes(b"\nA,,1,2,3\r\n \ninvalid\nB,,1,2,nan\n")
    with pytest.raises(ValueError, match="Line 4"):
        cass_dat_bridge(source, out)
    assert not out.parent.exists()
    report = cass_dat_bridge(source, out, strict=False)
    assert (report.total_records, report.converted_records, report.failed_records) == (3, 1, 2)
    assert all(isinstance(error, CassRowError) for error in report.errors)
    assert [(e.line_number, e.raw_line) for e in report.errors] == [
        (4, "invalid"),
        (5, "B,,1,2,nan"),
    ]
    assert out.read_bytes() == b"id,code,E,N,Z\nA,,1,2,3\n"


def test_empty_and_replace_package(tmp_path: Path) -> None:
    source, out = tmp_path / "empty.dat", tmp_path / "points.gpkg"
    cass_dat_bridge(SAMPLE, out, layer="old")
    source.write_bytes(b"")
    assert cass_dat_bridge(source, out, overwrite=True).total_records == 0
    assert gpd.list_layers(out).name.tolist() == ["cass_points"]
    assert gpd.read_file(out).empty


@pytest.mark.parametrize("suffix", [".csv", ".gpkg"])
def test_preserve_existing_target(tmp_path: Path, suffix: str) -> None:
    source, out = tmp_path / "in.dat", tmp_path / ("out" + suffix)
    source.write_bytes(b"P,,1,2,3\nbad")
    out.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        cass_dat_bridge(source, out)
    with pytest.raises(ValueError):
        cass_dat_bridge(source, out, overwrite=True)
    assert out.read_bytes() == b"original"
    assert source.read_bytes() == b"P,,1,2,3\nbad"


def test_alias_and_extensions(tmp_path: Path) -> None:
    source, link = tmp_path / "input.dat", tmp_path / "alias.csv"
    source.write_bytes(b"P,,1,2,3")
    link.hardlink_to(source)
    for path in (source, link):
        with pytest.raises(ValueError, match="different files"):
            cass_dat_bridge(source, path, overwrite=True)
    with pytest.raises(ValueError, match="Unsupported"):
        cass_dat_bridge(source, tmp_path / "out.xlsx")
    assert source.read_bytes() == b"P,,1,2,3"
