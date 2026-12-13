"""File-level transformation, inverse accuracy and failure isolation."""

import csv
from pathlib import Path

import geopandas as gpd
import openpyxl
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import Point, box

from cn_geo_bridge import get_cached_transformer, reproject_coords_file
from cn_geo_bridge.validators import reproject

DATA = Path(__file__).parents[1] / "sample_data"
ZONE = DATA / "cgcs2000_zone35_sample.csv"
BOOK = DATA / "crs_preflight_sample.xlsx"
REASON = "Synthetic survey control sheet"
CGCS = dict(source_crs="EPSG:4523", target_crs="EPSG:4490", crs_justification=REASON)
WEB = dict(source_crs="EPSG:4326", target_crs="EPSG:3857", crs_justification=REASON)


def _rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


@pytest.mark.parametrize("survey", [True, False])
def test_csv_roundtrip(tmp_path, survey):
    source = DATA / "survey_axes.csv" if survey else ZONE
    options = dict(x_col="Y", y_col="X") if survey else {}
    before = source.read_bytes()
    target = tmp_path / "output" / "degrees.csv"
    get_cached_transformer.cache_clear()
    result = reproject_coords_file(source, target, **CGCS, **options)
    assert result.total_records == result.transformed_records == (2 if survey else 5)
    assert result.preflight.ready_for_reprojection and result.failed_records == 0
    assert result.source_units == "metre" and result.target_units == "degree"
    assert result.max_roundtrip_error < 1e-3
    rows = _rows(target)
    assert [row[:-2] for row in rows] == _rows(source)
    assert rows[0][-2:] == ["x_reproj", "y_reproj"]
    assert list(map(float, rows[1][-2:])) == pytest.approx(
        [105.0012528551, 30.6214909435], abs=1e-8
    )
    reverse = tmp_path / "roundtrip.csv"
    check = reproject_coords_file(
        target,
        reverse,
        source_crs="EPSG:4490",
        target_crs="EPSG:4523",
        crs_justification=REASON,
        x_col="x_reproj",
        y_col="y_reproj",
        out_x_col="restored_e",
        out_y_col="restored_n",
    )
    assert get_cached_transformer.cache_info().hits >= 2
    assert check.max_roundtrip_error < 1e-6
    assert list(map(float, _rows(reverse)[1][-2:])) == pytest.approx(
        [35500120.123, 3389010.456], abs=1e-3
    )
    assert source.read_bytes() == before


@pytest.mark.parametrize("sheet", ["Zone35", 1])
def test_excel_zone35(tmp_path, sheet):
    before = BOOK.read_bytes()
    path = tmp_path / "points.xlsx"
    report = reproject_coords_file(BOOK, path, sheet_name=sheet, **CGCS)
    assert report.transformed_records == 5 and report.max_roundtrip_error < 1e-3
    book = openpyxl.load_workbook(path, read_only=True)
    try:
        assert book.sheetnames == ["Degrees", "Zone35"]
        assert list(book["Degrees"].values)[1] == ("S01", 105.25, 30.5)
        header, first, *_ = book["Zone35"].values
        assert header[-2:] == ("x_reproj", "y_reproj")
        assert first[:5] == ("ZK01", "Survey01", 35500120.123, 3389010.456, 501.23)
        assert first[-2:] == pytest.approx((105.0012528551, 30.6214909435), abs=1e-8)
    finally:
        book.close()
    assert BOOK.read_bytes() == before


def test_excel_mercator_and_formulas(tmp_path):
    source = tmp_path / "source.xlsx"
    book = openpyxl.Workbook()
    try:
        book.active.append(["lon", "lat", "id", "calc"])
        book.active.append([105, 30, "001", "=1+2"])
        book.save(source)
    finally:
        book.close()
    target = tmp_path / "target.xlsx"
    report = reproject_coords_file(source, target, **WEB)
    assert report.source_units == "degree" and report.max_roundtrip_error < 1e-6
    book = openpyxl.load_workbook(target, read_only=True)
    try:
        assert list(book.active.values)[1][:4] == (105, 30, "001", "=1+2")
    finally:
        book.close()
    back = tmp_path / "back.xlsx"
    reproject_coords_file(
        target,
        back,
        source_crs="EPSG:3857",
        target_crs="EPSG:4326",
        crs_justification=REASON,
        x_col="x_reproj",
        y_col="y_reproj",
        out_x_col="lon2",
        out_y_col="lat2",
    )
    book = openpyxl.load_workbook(back, read_only=True)
    try:
        assert list(book.active.values)[1][-2:] == pytest.approx((105, 30), abs=1e-8)
    finally:
        book.close()


@pytest.mark.parametrize("geometry", [Point(105, 30, 50), box(104, 29, 106, 31)])
def test_vector_roundtrip(tmp_path, geometry):
    path = tmp_path / "survey.gpkg"
    gpd.GeoDataFrame(geometry=[Point(0, 0)], crs=4490).to_file(path, layer="other")
    gpd.GeoDataFrame(
        {"id": ["001"], "name": ["测点"], "geom": ["value"], "E": [123.45]},
        geometry=[geometry],
        crs=4326,
    ).to_file(path, layer="selected", layer_options={"GEOMETRY_NAME": "shape"})
    before = path.read_bytes()
    target = tmp_path / "projected.gpkg"
    result = reproject_coords_file(path, target, layer="selected", **WEB)
    assert result.total_records == 1 and result.out_x_col is None and result.out_y_col is None
    assert result.max_roundtrip_error < 1e-6
    assert gpd.list_layers(target)["name"].tolist() == ["selected"]
    projected = gpd.read_file(target)
    assert projected.crs.to_epsg() == 3857 and projected.geometry.iloc[0].bounds[0] > 1e7
    assert projected.drop(columns="geometry").iloc[0].to_dict() == dict(
        id="001", name="测点", geom="value", E=123.45
    )
    if geometry.has_z:
        assert projected.geometry.iloc[0].z == 50
    back = tmp_path / "restored.gpkg"
    report = reproject_coords_file(
        target, back, source_crs="EPSG:3857", target_crs="EPSG:4326", crs_justification=REASON
    )
    assert report.max_roundtrip_error < 1e-3
    assert gpd.read_file(back).geometry.iloc[0].equals_exact(geometry, 1e-8)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "source,options,issue",
    [
        (ZONE, dict(crs_justification=None), "justification"),
        (ZONE, dict(crs_justification=" "), "justification"),
        (ZONE, dict(source_crs="EPSG:4524"), "Wrong zone"),
        (ZONE, dict(source_crs="EPSG:4214"), "Beijing54"),
        (ZONE, dict(target_crs="EPSG:4610"), "Xi'an80"),
        (ZONE, dict(source_hint="西安80"), "7-parameter"),
        (DATA / "swapped_zone35.csv", {}, "axes"),
        (ZONE, dict(x_col="N", y_col="N"), "distinct"),
        (ZONE, dict(out_x_col="name"), "already exists"),
        (BOOK, dict(sheet_name=1, out_y_col="Z"), "already exists"),
        (BOOK, dict(sheet_name=1, out_y_col="x_reproj"), "distinct"),
        (DATA / "irregular_survey.csv", {}, "field count"),
    ],
)
def test_abort_before_staging(tmp_path, source, options, issue):
    target = tmp_path / "new" / source.name
    with pytest.raises(ValueError, match=issue):
        reproject_coords_file(source, target, **(CGCS | options))
    assert not target.parent.exists()


def test_vector_conflict(tmp_path):
    path = tmp_path / "vector.gpkg"
    gpd.GeoDataFrame(geometry=[Point(105, 30)], crs=4490).to_file(path, layer="geo")
    target = tmp_path / "out.gpkg"
    with pytest.raises(ValueError, match="File CRS.*conflicts"):
        reproject_coords_file(path, target, **WEB)
    with pytest.raises(ValueError, match="Unknown layer"):
        reproject_coords_file(path, target, layer="missing", **WEB)
    assert not target.exists()


def test_protection(tmp_path, monkeypatch):
    source = tmp_path / "source.csv"
    source.write_bytes(ZONE.read_bytes())
    alias = tmp_path / "alias.csv"
    alias.hardlink_to(source)
    for name in (alias, source):
        with pytest.raises(ValueError, match="different"):
            reproject_coords_file(source, name, overwrite=True, **CGCS)
    with pytest.raises(ValueError, match="matching"):
        reproject_coords_file(source, tmp_path / "wrong.xlsx", **CGCS)
    target = tmp_path / "out.csv"
    target.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        reproject_coords_file(source, target, **CGCS)

    def fail(stream):
        stream.write("partial")
        raise OSError("simulated disk failure")

    with monkeypatch.context() as patch:
        patch.setattr(csv, "writer", fail)
        with pytest.raises(OSError, match="disk failure"):
            reproject_coords_file(source, target, overwrite=True, **CGCS)
    assert set(tmp_path.iterdir()) == {source, alias, target}
    assert target.read_bytes() == b"existing"
    reproject_coords_file(source, target, overwrite=True, **CGCS)
    assert _rows(target)[0][-1] == "y_reproj"
    assert source.read_bytes() == ZONE.read_bytes()


def test_roundtrip_warning(monkeypatch):
    class Drift:
        def transform(self, x, y, *, errcheck):
            assert errcheck
            return 105.002, 30

    monkeypatch.setattr(reproject, "get_cached_transformer", lambda *_: Drift())
    report = reproject.reproject_pairs([(105, 30)], **WEB)
    assert report.max_roundtrip_error == pytest.approx(0.002)
    assert "round-trip" in report.warnings[-1]


def test_gpkg_identifiers(tmp_path):
    source = tmp_path / "survey.gpkg"
    target = tmp_path / "web.gpkg"
    ids = pd.array([2**60 + 1, None], dtype="Int64")
    frame = gpd.GeoDataFrame(
        {"pk": [7, 10], "fid": ["a", "b"], "survey_id": ids},
        geometry=[Point(105, 30), Point(105, 31)],
        crs=4326,
    )
    frame = frame.rename_geometry("shape")
    frame["geometry"] = ["field", "note"]
    frame.to_file(source, layer="points", layer_options={"FID": "pk"})
    reproject_coords_file(source, target, **WEB)
    values = pyogrio.read_dataframe(
        target,
        sql="SELECT pk, fid, geometry, CAST(survey_id AS TEXT) AS orig FROM points",
        fid_as_index=True,
        read_geometry=False,
    )
    assert values.index.tolist() == [7, 10]
    assert values["fid"].tolist() == ["a", "b"]
    assert values["geometry"].tolist() == ["field", "note"]
    assert values["orig"].iloc[0] == str(2**60 + 1)
    assert pd.isna(values["orig"].iloc[1])


@pytest.mark.parametrize(
    "body,issue",
    [
        ("lon,lat,lon\n105,30,105", "unique"),
        ("lon,lat\n30,105", "mixed or unknown"),
        ("lon,lat\n105,nan", "finite"),
    ],
)
def test_unsafe_table(tmp_path, body, issue):
    source = tmp_path / "source.csv"
    source.write_text(body, encoding="utf-8")
    target = tmp_path / "target.csv"
    with pytest.raises(ValueError, match=issue):
        reproject_coords_file(source, target, **WEB)
    assert not target.exists()


def test_empty_geometries(tmp_path):
    source = tmp_path / "empty.gpkg"
    gpd.GeoDataFrame(geometry=[Point(105, 30), None], crs=4326).to_file(source)
    with pytest.raises(ValueError, match="null or empty"):
        reproject_coords_file(source, tmp_path / "out.gpkg", **WEB)
