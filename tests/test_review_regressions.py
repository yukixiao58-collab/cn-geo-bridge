"""Regression cases for field tables and exclusive exports."""

import ctypes
import errno
import sys
from pathlib import Path

import geopandas as gpd
import openpyxl
import pandas as pd
import pytest
from shapely.geometry import Point

from cn_geo_bridge import clean_coords_csv, clean_coords_excel, clean_dirty_coords
from cn_geo_bridge.hydrogeo import borehole_strata_check, geotech_lab_check, pumping_test_check
from cn_geo_bridge.parsers import (
    _output,
    cass_dat_bridge,
    detect_chinese_encoding,
    encoding,
    fix_cn_encoding,
)

DATA = Path(__file__).resolve().parents[1] / "sample_data"


def test_partial_np_keeps_independent_checks() -> None:
    report = geotech_lab_check(
        DATA / "review_lab.csv",
        ratio_unit="percent",
        liquid_limit_col="wl",
        plastic_limit_col="wp",
        plasticity_index_col="ip",
        liquidity_index_col="il",
        void_ratio_col="e",
        specific_gravity_col="gs",
        dry_density_col="rho_d",
    )
    assert report.issue_counts == {
        "plastic_limit_ge_liquid_limit": 2,
        "non_positive_plasticity_index": 1,
        "void_ratio_density_mismatch": 1,
        "plasticity_index_mismatch": 1,
    }


def test_time_and_static_per_well() -> None:
    report = pumping_test_check(
        DATA / "review_water.csv",
        level_mode="depth_to_water",
        well_id_col="well",
        time_col="t",
        static_level_col="d0",
        level_col="d",
    )
    assert report.issue_counts == {"mixed_timezones": 1, "non_monotonic_time": 1}
    assert report.total_records == 4 and report.max_drawdown == 3


def test_sparse_hole_metadata(tmp_path: Path) -> None:
    src = tmp_path / "holes.csv"
    src.write_text(
        "bh_id,top_depth,bottom_depth,final,elev\nA,0,2,5,100\nA,2,5,,\nB,0,1,,\n", encoding="utf8"
    )
    report = borehole_strata_check(src, final_depth_col="final", collar_elev_col="elev")
    assert [(i.row_index, i.code) for i in report.issues] == [
        (3, "missing_or_invalid_collar_elev"),
        (3, "invalid_final_depth"),
    ]


def test_excel_formatting(tmp_path: Path) -> None:
    src = tmp_path / "coords.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["id", "lon", "lat"])
    sheet.append(["A", 0, 30])
    sheet["F10"].number_format = "0.00"
    book.save(src)
    book.close()
    out = tmp_path / "points.csv"
    result = clean_coords_excel(src, out)
    assert result.total_rows == result.cleaned_rows == 1
    assert out.read_text().splitlines()[0].startswith("id,lon,lat,lon_dd")


def test_gbk_and_transcription_marker(tmp_path: Path) -> None:
    src = tmp_path / "coords.csv"
    src.write_bytes("id,lon,lat\n测01,104,30\n,,\n测02,abc,30\n".encode("gbk"))
    out = tmp_path / "points.csv"
    report = clean_coords_csv(src, out, normalize=lambda raw: "105")
    assert [r.via_llm for r in report.rows] == [False, True]
    assert report.rows[0].point_id == "测01"
    assert out.read_text(encoding="utf8").splitlines()[-1].endswith(",True")
    assert clean_dirty_coords("104°23'45''Ｅ").success
    assert clean_dirty_coords("−104.5").decimal_degrees == -104.5


def test_big5(tmp_path: Path) -> None:
    src = DATA / "review_big5.csv"
    out = tmp_path / "decoded.csv"
    result = fix_cn_encoding(src, out)
    assert result.warnings and out.read_text(encoding="utf8") == src.read_bytes().decode("big5")


def test_bounded_detector(monkeypatch: pytest.MonkeyPatch) -> None:
    def guess(raw: bytes) -> dict[str, str]:
        assert len(raw) == 1024**2
        return {"encoding": "GB2312"}

    monkeypatch.setattr(encoding.chardet, "detect", guess)
    assert detect_chinese_encoding(("岩" * 524288 + "𠀀").encode("gb18030"))[0] == "gb18030"


def test_exact_cass_ids(tmp_path: Path) -> None:
    src = tmp_path / "points.gpkg"
    target = tmp_path / "points.dat"
    frame = gpd.GeoDataFrame(
        {"id": pd.array([2**60 + 1, None], dtype="Int64")},
        geometry=[Point(1, 2, 3), Point(4, 5, 6)],
        crs="EPSG:4326",
    )
    frame.to_file(src)
    cass_dat_bridge(src, target, strict=False)
    assert target.read_text().startswith(f"{2**60 + 1},")


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_no_replace_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str
) -> None:
    def unsupported(*args: object) -> None:
        raise OSError(errno.ENOTSUP, "unsupported")

    class Lib:
        def renameat2(self, src_fd: int, src: bytes, dst_fd: int, dst: bytes, flags: int) -> int:
            assert flags == 1
            ctypes.set_errno(errno.EEXIST)
            return -1

        def renamex_np(self, src: bytes, dst: bytes, flags: int) -> int:
            assert flags == 4
            ctypes.set_errno(errno.EEXIST)
            return -1

    monkeypatch.setattr(_output.os, "link", unsupported)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **kw: Lib())
    with pytest.raises(FileExistsError):
        _output._publish_exclusive(tmp_path / "src", tmp_path / "dst")
