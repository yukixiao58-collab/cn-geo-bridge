import codecs
import csv
from pathlib import Path

import chardet
import geopandas as gpd
import pytest
from shapely.geometry import Point

from cn_geo_bridge import EncodingFixReport, detect_chinese_encoding, fix_cn_encoding
from cn_geo_bridge.parsers.encoding import _extract_dbf_text_bytes

SAMPLE = Path(__file__).parents[1] / "sample_data" / "gbk_survey_points.csv"


@pytest.mark.parametrize("raw", [b"", b"ascii", "岩性".encode()])
def test_utf8(raw: bytes) -> None:
    assert detect_chinese_encoding(raw) == ("utf-8", 1.0)
    assert detect_chinese_encoding(codecs.BOM_UTF8 + raw) == ("utf-8-sig", 1.0)


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        ("泥岩", "gb2312"),
        ("岩性镕", "gbk"),
        ("砂岩𠀀", "gb18030"),
    ],
)
def test_gb_text(text: str, encoding: str) -> None:
    raw = text.encode(encoding)
    name, confidence = detect_chinese_encoding(raw)
    assert name in {"gb2312", "gbk", "gb18030"}
    assert raw.decode(name) == text
    assert 0 <= confidence <= 1


@pytest.mark.parametrize("guess", ["ISO-8859-1", "Windows-1252", "MacRoman", None])
def test_short_fallback(monkeypatch: pytest.MonkeyPatch, guess: str | None) -> None:
    monkeypatch.setattr(chardet, "detect", lambda raw: {"encoding": guess})
    assert detect_chinese_encoding("岩".encode("gbk")) == ("gb18030", 0.85)


def test_detector_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    def guess(name: str | None) -> None:
        monkeypatch.setattr(chardet, "detect", lambda raw: {"encoding": name, "confidence": 0.7})

    guess("GB2312")
    assert detect_chinese_encoding("泥岩".encode("gb2312")) == ("gb2312", 0.7)
    assert detect_chinese_encoding("岩𠀀".encode("gb18030")) == ("gb18030", 0.7)
    guess("Windows-1252")
    assert detect_chinese_encoding(b"\xff") == ("windows-1252", 0.7)
    guess(None)
    with pytest.raises(ValueError, match="Unable to detect"):
        detect_chinese_encoding(b"\xff")


def test_gbk_sample(tmp_path: Path) -> None:
    source = tmp_path / "survey.CSV"
    original = SAMPLE.read_bytes()
    source.write_bytes(original)
    expected = original.decode("gbk").replace("\r\n", "\n")
    assert "浅灰色花岗岩" in expected
    report = fix_cn_encoding(source)
    assert isinstance(report, EncodingFixReport)
    assert report.column_names == ["勘探孔编号", "岩性描述", "采样深度", "备注"]
    assert report.row_count == 5 and report.output_encoding == "utf-8"
    target = tmp_path / "survey_utf8.csv"
    assert report.output_path == str(target)
    assert target.read_bytes() == expected.encode()
    other = tmp_path / "new" / "points.csv"
    manual = fix_cn_encoding(source, other, source_encoding="gbk")
    assert (manual.detected_encoding, manual.confidence) == ("gbk", 1.0)
    assert other.read_bytes() == target.read_bytes()
    assert source.read_bytes() == original


def test_csv_quotes_and_bom(tmp_path: Path) -> None:
    source = tmp_path / "points.csv"
    source.write_bytes(codecs.BOM_UTF8 + b'a,b\r\n001,"x,y\nz"\r\n')
    report = fix_cn_encoding(source)
    assert report.row_count == 1
    assert Path(report.output_path).read_bytes() == b'a,b\n001,"x,y\nz"\n'


@pytest.fixture
def survey(tmp_path: Path) -> Path:
    source = tmp_path / "survey.shp"
    frame = gpd.GeoDataFrame(
        {"岩性描述": ["花岗岩", "砂岩"], "depth": [12, 31], "abcdefghij": ["甲", "乙"]},
        geometry=[Point(104, 30), Point(105, 31)],
        crs=4326,
    )
    frame.to_file(source, engine="pyogrio", encoding="GBK", index=False)
    source.with_suffix(".cpg").unlink()
    # Exercise all 11 DBF descriptor bytes, beyond the SHP writer's 10-byte limit.
    dbf = source.with_suffix(".dbf")
    dbf.write_bytes(dbf.read_bytes().replace(b"abcdefghij\x00", b"abcdefghijk", 1))
    return source


@pytest.mark.parametrize("wrong_cpg", [False, True])
def test_shp_gpkg(survey: Path, wrong_cpg: bool) -> None:
    if wrong_cpg:
        survey.with_suffix(".cpg").write_bytes(b"UTF-8")
    before = {p: p.read_bytes() for p in survey.parent.glob("survey.*")}
    report = fix_cn_encoding(survey)
    target = survey.with_name("survey_fixed.gpkg")
    assert report.output_path == str(target)
    assert report.row_count == 2 and report.column_names == ["岩性描述", "depth", "abcdefghijk"]
    assert bool(report.warnings) == wrong_cpg
    if wrong_cpg:
        assert ".cpg" in report.warnings[0] and "UTF-8" in report.warnings[0]
    frame = gpd.read_file(target, layer="survey")
    assert frame["岩性描述"].tolist() == ["花岗岩", "砂岩"]
    assert frame["abcdefghijk"].tolist() == ["甲", "乙"]
    assert frame.geometry.tolist() == [Point(104, 30), Point(105, 31)]
    assert frame.crs.to_epsg() == 4326
    assert {p: p.read_bytes() for p in survey.parent.glob("survey.*")} == before


def test_shp_attributes(survey: Path) -> None:
    target = survey.with_suffix(".csv")
    fix_cn_encoding(survey, target, source_encoding="gbk")
    with target.open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["岩性描述", "depth", "abcdefghijk"],
            ["花岗岩", "12", "甲"],
            ["砂岩", "31", "乙"],
        ]
    with pytest.raises(ValueError, match="10-character"):
        fix_cn_encoding(survey, survey.with_name("copy.shp"))
    alias = survey.with_name("alias.csv")
    alias.hardlink_to(survey.with_suffix(".dbf"))
    with pytest.raises(ValueError, match="different"):
        fix_cn_encoding(survey, alias, overwrite=True)


def test_unknown_crs(survey: Path) -> None:
    survey.with_suffix(".prj").unlink()
    report = fix_cn_encoding(survey, layer="geology")
    assert gpd.read_file(report.output_path, layer="geology").crs is None


def test_dbf_payload(survey: Path) -> None:
    dbf = survey.with_suffix(".dbf")
    data = bytearray(dbf.read_bytes())
    data[int.from_bytes(data[8:10], "little")] = 0x2A
    dbf.write_bytes(data)
    assert _extract_dbf_text_bytes(dbf).decode("gbk") == "岩性描述\ndepth\nabcdefghijk\n砂岩\n乙"
    dbf.write_bytes(data[:40])
    with pytest.raises(ValueError, match="DBF"):
        fix_cn_encoding(survey)
    dbf.unlink()
    with pytest.raises(FileNotFoundError):
        fix_cn_encoding(survey)


def test_protection(tmp_path: Path) -> None:
    source = tmp_path / "input.csv"
    source.write_bytes(SAMPLE.read_bytes())
    alias = tmp_path / "alias.csv"
    alias.hardlink_to(source)
    for path in (source, alias, tmp_path / "bad.gpkg"):
        with pytest.raises(ValueError):
            fix_cn_encoding(source, path, overwrite=True)
    assert source.read_bytes() == SAMPLE.read_bytes()
    with pytest.raises(ValueError):
        fix_cn_encoding(tmp_path / "input.txt")
    target = tmp_path / "existing.csv"
    target.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        fix_cn_encoding(source, target)
    bad = tmp_path / "empty.csv"
    bad.write_bytes(b",\n")
    with pytest.raises(ValueError):
        fix_cn_encoding(bad, target, overwrite=True)
    assert target.read_bytes() == b"keep"
    fix_cn_encoding(source, target, overwrite=True)
    assert target.read_bytes() == SAMPLE.read_text(encoding="gbk").encode()


def test_gpkg_reserved_columns_and_failed_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "reserved.shp"
    frame = gpd.GeoDataFrame(
        {"FID": [123], "geom": ["test"]},
        geometry=[Point(1, 1)],
        crs=4326,
    )
    frame.to_file(source, engine="pyogrio", index=False)
    target = Path(fix_cn_encoding(source).output_path)
    saved = gpd.read_file(target)
    assert saved["FID"].tolist() == [123] and saved["geom"].tolist() == ["test"]
    before = target.read_bytes()

    def fail(self: gpd.GeoDataFrame, path: Path, **kwargs: object) -> None:
        path.write_bytes(b"partial")
        raise OSError("write failed")

    monkeypatch.setattr(gpd.GeoDataFrame, "to_file", fail)
    with pytest.raises(OSError, match="write failed"):
        fix_cn_encoding(source, target, overwrite=True)
    assert target.read_bytes() == before
    assert not any(p.is_dir() for p in tmp_path.iterdir())
