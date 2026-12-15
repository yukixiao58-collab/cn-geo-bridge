"""Unit and regression tests for deterministic groundwater pumping test QC."""

import csv
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from cn_geo_bridge.hydrogeo.pumping import pumping_test_check

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_data"


def test_pumping_sample_depth_to_water_and_flagged_export(tmp_path: Path) -> None:
    out = tmp_path / "pumping_flagged.csv"
    report = pumping_test_check(
        SAMPLE_DIR / "pumping_test_sample.csv",
        out,
        level_mode="depth_to_water",
        time_col="time_min",
        level_col="water_depth_m",
        well_id_col="well_id",
        stage_col="stage",
        static_level_col="static_depth_m",
        drawdown_col="drawdown_m",
        discharge_col="discharge_m3h",
    )
    assert report.file_format == "csv"
    assert report.level_mode == "depth_to_water"
    assert report.well_count == 2
    assert report.total_records == 9
    assert report.valid_records == 5  # rows 1, 2, 6, 8, 9 (row 9 has warning only)
    assert report.issue_counts["drawdown_mismatch"] == 1
    assert report.issue_counts["duplicate_time"] == 1
    assert report.issue_counts["non_monotonic_time"] == 1
    assert report.issue_counts["non_positive_discharge"] == 1
    assert report.issue_counts["negative_drawdown"] == 1
    assert report.issue_counts["negative_recorded_drawdown"] == 1
    assert report.issue_counts["suspected_unit_mix"] >= 1
    assert report.max_drawdown == pytest.approx(614.0)

    # Verify exported CSV preserves all columns and appends qc_status & qc_issues.
    with out.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 9
    assert rows[0]["qc_status"] == "ok"
    assert rows[5]["qc_status"] == "ok"  # recovery resets t=0 & permits Q=0
    assert rows[4]["qc_status"] == "error"
    assert "non_monotonic_time" in rows[4]["qc_issues"]
    assert "non_positive_discharge" in rows[4]["qc_issues"]
    assert rows[8]["qc_status"] == "warning"
    assert "suspected_unit_mix" in rows[8]["qc_issues"]


def test_pumping_elevation_mode_and_explicit_static_level(tmp_path: Path) -> None:
    src = tmp_path / "elev.csv"
    src.write_text(
        "ts,stage,head_m,s_m,q\n"
        "2026-06-01 08:00:00,抽水,120.00,0.00,15.0\n"
        "2026-06-01 08:10:00,抽水,118.50,1.50,15.0\n"
        "2026-06-01 08:20:00,恢复,119.20,0.80,0.0\n"
        "2026-06-01 08:30:00,恢复,120.40,-0.40,1.2\n",
        encoding="utf-8",
    )
    report = pumping_test_check(
        src,
        level_mode="elevation",
        time_col="ts",
        level_col="head_m",
        stage_col="stage",
        static_level=120.0,
        drawdown_col="s_m",
        discharge_col="q",
    )
    assert report.total_records == 4
    assert report.valid_records == 3
    assert report.max_drawdown == pytest.approx(1.5)
    assert report.issue_counts["negative_drawdown"] == 1
    assert report.issue_counts["negative_recorded_drawdown"] == 1
    assert report.issue_counts["unexpected_recovery_discharge"] == 1


def test_pumping_never_infers_static_level_from_first_row(tmp_path: Path) -> None:
    src = tmp_path / "no_static.csv"
    src.write_text(
        "t,wl\n0,10.0\n5,8.0\n10,12.0\n",
        encoding="utf-8",
    )
    report = pumping_test_check(
        src,
        level_mode="depth_to_water",
        time_col="t",
        level_col="wl",
    )
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.max_drawdown is None


def test_pumping_xlsx_datetime_and_mixed_time_and_inconsistent_static(tmp_path: Path) -> None:
    src = tmp_path / "pump.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "抽水试验"
    ws.append(["井号", "时间", "静水位", "水位", "流量"])
    ws.append(["J1", datetime(2026, 6, 1, 9, 0), 100.0, 99.0, 5.0])
    ws.append(["J1", 10, 100.5, 98.5, -1.0])  # mixed time + inconsistent static + negative Q
    ws.append(["J1", -5, 100.0, "bad", 0.0])  # negative time + invalid level + zero Q unspecified
    wb.save(src)
    wb.close()

    report = pumping_test_check(
        src,
        level_mode="elevation",
        sheet_name="抽水试验",
        well_id_col="井号",
        time_col="时间",
        static_level_col="静水位",
        level_col="水位",
        discharge_col="流量",
    )
    assert report.file_format == "xlsx"
    assert report.issue_counts["mixed_time_format"] == 1
    assert report.issue_counts["inconsistent_static_level"] == 1
    assert report.issue_counts["negative_discharge"] == 1
    assert report.issue_counts["negative_time"] == 1
    assert report.issue_counts["invalid_water_level"] == 1
    assert report.issue_counts["zero_discharge_unspecified_stage"] == 1


def test_pumping_validation_guards(tmp_path: Path) -> None:
    src = SAMPLE_DIR / "pumping_test_sample.csv"
    with pytest.raises(ValueError, match="level_mode"):
        pumping_test_check(src, level_mode="unknown")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at most one"):
        pumping_test_check(
            src,
            level_mode="depth_to_water",
            static_level=5.0,
            static_level_col="static_depth_m",
        )
    with pytest.raises(ValueError, match="different files"):
        pumping_test_check(
            src,
            src,
            level_mode="depth_to_water",
            time_col="time_min",
            level_col="water_depth_m",
            overwrite=True,
        )


def test_pumping_monitoring_artesian_and_empty_table(tmp_path: Path) -> None:
    src = tmp_path / "mon.csv"
    src.write_text(
        "well,stage,t,d,q\nM1,监测,0,-0.5,0\nM1,custom_phase,10,1200,0\n",
        encoding="utf-8",
    )
    report = pumping_test_check(
        src,
        level_mode="depth_to_water",
        well_id_col="well",
        stage_col="stage",
        time_col="t",
        level_col="d",
        discharge_col="q",
    )
    assert report.error_count == 0
    assert report.issue_counts["negative_water_depth"] == 1
    assert report.issue_counts["unknown_stage"] == 1
    assert report.issue_counts["suspected_unit_mix"] == 1

    empty = tmp_path / "empty.csv"
    empty.write_text("time_min,water_level\n", encoding="utf-8")
    empty_report = pumping_test_check(empty, level_mode="elevation")
    assert empty_report.total_records == 0
    assert empty_report.well_count == 0
    assert empty_report.warnings


def test_pumping_utc_iso_z_timestamps(tmp_path: Path) -> None:
    src = tmp_path / "utc.csv"
    src.write_text(
        "ts,wl,q\n"
        "2024-03-10T08:00:00Z,12.10,4.5\n"
        "2024-03-10T08:05:00Z,13.40,4.5\n"
        "2024-03-10T08:10:00Z,14.00,4.5\n",
        encoding="utf-8",
    )
    report = pumping_test_check(
        src,
        level_mode="depth_to_water",
        time_col="ts",
        level_col="wl",
        discharge_col="q",
        static_level=12.10,
    )
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.max_drawdown == pytest.approx(1.9)

    # 'NA' / '/' in optional discharge during recovery should be treated as blank, not error.
    na_src = tmp_path / "na.csv"
    na_src.write_text(
        "stage,t,wl,q\nrecovery,0,14.0,NA\nrecovery,5,13.0,/\n",
        encoding="utf-8",
    )
    na_report = pumping_test_check(
        na_src,
        level_mode="depth_to_water",
        stage_col="stage",
        time_col="t",
        level_col="wl",
        discharge_col="q",
    )
    assert na_report.error_count == 0
    assert na_report.warning_count == 0
