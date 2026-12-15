"""Unit and regression tests for deterministic geotechnical lab QC."""

import csv
from pathlib import Path

import openpyxl
import pytest

from cn_geo_bridge.hydrogeo.geotech import geotech_lab_check

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_data"


def test_geotech_sample_with_collar_and_flagged_export(tmp_path: Path) -> None:
    out = tmp_path / "geotech_flagged.csv"
    report = geotech_lab_check(
        SAMPLE_DIR / "geotech_lab_sample.csv",
        out,
        ratio_unit="percent",
        sample_id_col="sample_id",
        bh_id_col="bh_id",
        top_depth_col="top_depth",
        bottom_depth_col="bottom_depth",
        moisture_col="w_pct",
        liquid_limit_col="wl_pct",
        plastic_limit_col="wp_pct",
        plasticity_index_col="ip",
        liquidity_index_col="il",
        saturation_col="sr_pct",
        void_ratio_col="e",
        specific_gravity_col="gs",
        wet_density_col="rho",
        dry_density_col="rho_d",
        collar_path=SAMPLE_DIR / "borehole_collar_sample.csv",
    )
    assert report.file_format == "csv"
    assert report.ratio_unit == "percent"
    assert report.total_records == 6
    assert report.valid_records == 2  # S001 (valid clay) and S002 (valid NP sand)
    assert report.issue_counts["plastic_limit_ge_liquid_limit"] == 1
    assert report.issue_counts["non_positive_plasticity_index"] == 1
    assert "liquidity_index_mismatch" not in report.issue_counts  # skipped when IP <= 0
    assert report.issue_counts["saturation_out_of_bounds"] == 1
    assert report.issue_counts["dry_density_exceeds_wet_density"] == 1
    assert report.issue_counts["inverted_sample_depth"] == 1
    assert report.issue_counts["negative_moisture"] == 1
    assert report.issue_counts["non_positive_void_ratio"] == 1
    assert report.issue_counts["sample_exceeds_final_depth"] == 1  # S006 > BH01 10.0m

    with out.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 6
    assert rows[0]["qc_status"] == "ok"
    assert rows[1]["qc_status"] == "ok"  # NP recognized without error
    assert rows[2]["qc_status"] == "error"
    assert rows[5]["qc_status"] == "error"
    assert "sample_exceeds_final_depth" in rows[5]["qc_issues"]


def test_geotech_fraction_unit_and_non_plastic_and_warnings(tmp_path: Path) -> None:
    src = tmp_path / "lab_frac.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "土工试验"
    ws.append(
        [
            "样号",
            "含水率",
            "液限",
            "塑限",
            "塑性指数",
            "液性指数",
            "饱和度",
            "孔隙比",
            "比重",
            "密度",
            "干密度",
        ]
    )
    # Fraction units for w, wL, wP, Sr; IP stays in percentage points (15.0); IL dimensionless (0.5)
    ws.append(["T1", 0.275, 0.35, 0.20, 15.0, 0.50, 0.94, 0.79, 2.70, 1.92, 1.506])
    # Chinese non-plastic marker + extreme moisture, void ratio & Gs -> warnings only
    ws.append(["T2", 2.40, "无塑性", "无塑性", "无", "无", 0.81, 5.5, 1.85, 1.15, 0.34])
    # Mismatched IP, IL, density-moisture, and phase relation
    ws.append(["T3", 0.25, 0.35, 0.20, 18.0, 0.90, 0.50, 0.75, 2.70, 1.95, 1.75])
    wb.save(src)
    wb.close()

    report = geotech_lab_check(
        src,
        ratio_unit="fraction",
        sheet_name="土工试验",
        sample_id_col="样号",
        moisture_col="含水率",
        liquid_limit_col="液限",
        plastic_limit_col="塑限",
        plasticity_index_col="塑性指数",
        liquidity_index_col="液性指数",
        saturation_col="饱和度",
        void_ratio_col="孔隙比",
        specific_gravity_col="比重",
        wet_density_col="密度",
        dry_density_col="干密度",
    )
    assert report.file_format == "xlsx"
    assert report.valid_records == 2  # T1 ok, T2 warnings only
    assert report.issue_counts["extreme_moisture"] == 1
    assert report.issue_counts["extreme_void_ratio"] == 1
    assert report.issue_counts["extreme_specific_gravity"] == 1
    assert report.issue_counts["plasticity_index_mismatch"] == 1
    assert report.issue_counts["liquidity_index_mismatch"] == 1
    assert report.issue_counts["density_moisture_mismatch"] == 1
    assert report.issue_counts["phase_relation_mismatch"] == 1


def test_geotech_validation_guards(tmp_path: Path) -> None:
    src = SAMPLE_DIR / "geotech_lab_sample.csv"
    collar = SAMPLE_DIR / "borehole_collar_sample.csv"
    with pytest.raises(ValueError, match="at least one"):
        geotech_lab_check(src)
    with pytest.raises(ValueError, match="ratio_unit"):
        geotech_lab_check(src, ratio_unit="ppm", moisture_col="w_pct")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="bh_id_col"):
        geotech_lab_check(src, moisture_col="w_pct", collar_path=collar)
    # Must protect BOTH input_path and collar_path from overwrite.
    with pytest.raises(ValueError, match="different files"):
        geotech_lab_check(
            src,
            collar,
            bh_id_col="bh_id",
            moisture_col="w_pct",
            collar_path=collar,
            overwrite=True,
        )


def test_geotech_duplicates_orphans_and_bad_numbers(tmp_path: Path) -> None:
    src = tmp_path / "edge.csv"
    src.write_text(
        "sample_id,bh_id,top,w,gs,rho,rho_d\n"
        "S1,BH99,-1.0,abc,0,-1.8,0\n"
        "S1,,1.0,20.0,2.7,1.9,1.5\n"
        ",BH01,2.0,20.0,2.7,1.9,1.5\n",
        encoding="utf-8",
    )
    report = geotech_lab_check(
        src,
        bh_id_col="bh_id",
        top_depth_col="top",
        moisture_col="w",
        specific_gravity_col="gs",
        wet_density_col="rho",
        dry_density_col="rho_d",
        collar_path=SAMPLE_DIR / "borehole_collar_sample.csv",
    )
    assert report.issue_counts["orphan_borehole_id"] == 1
    assert report.issue_counts["negative_sample_depth"] == 1
    assert report.issue_counts["invalid_numeric_value"] == 1
    assert report.issue_counts["non_positive_specific_gravity"] == 1
    assert report.issue_counts["non_positive_density"] == 2
    assert report.issue_counts["duplicate_sample_id"] == 1
    assert report.issue_counts["missing_bh_id"] == 1
    assert report.issue_counts["missing_sample_id"] == 1
