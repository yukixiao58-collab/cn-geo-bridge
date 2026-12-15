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
        geotech_lab_check(src, ratio_unit="percent", moisture_col="w_pct", collar_path=collar)
    # Must protect BOTH input_path and collar_path from overwrite.
    with pytest.raises(ValueError, match="different files"):
        geotech_lab_check(
            src,
            collar,
            ratio_unit="percent",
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
        ratio_unit="percent",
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


def test_geotech_depth_range_and_unit_weight(tmp_path: Path) -> None:
    src = tmp_path / "cn_lab.csv"
    src.write_text(
        "试样编号,勘探点号,取土深度(m),天然密度,干密度,重度(kN/m3)\n"
        "SY1,BH01,2.0-2.4,1.92,1.50,18.84\n"
        "SY2,BH01,4.5~4.9m,2.00,1.65,19.62\n"
        "SY3,BH01,3.5,1.90,1.55,15.00\n"
        "SY4,BH02,6.0～5.5,1.88,1.70,15.50\n"
        "SY5,BH01,11.0-11.5,1.90,1.50,-5.0\n"
        "SY6,BH01,bad_depth,1.90,1.50,35.0\n",
        encoding="utf-8",
    )
    report = geotech_lab_check(
        src,
        sample_id_col="试样编号",
        bh_id_col="勘探点号",
        depth_range_col="取土深度(m)",
        wet_density_col="天然密度",
        dry_density_col="干密度",
        unit_weight_col="重度(kN/m3)",
        collar_path=SAMPLE_DIR / "borehole_collar_sample.csv",
        collar_bh_id_col="bh_id",
    )
    assert report.valid_records == 3  # SY1, SY2, SY3 (SY3 has warning only)
    assert report.issue_counts["unit_weight_density_mismatch"] == 3  # SY3, SY4, SY6
    assert report.issue_counts["inverted_sample_depth"] == 1  # SY4
    assert report.issue_counts["dry_density_exceeds_unit_weight"] == 1  # SY4 (1.7*9.81=16.68>15.5)
    assert report.issue_counts["sample_exceeds_final_depth"] == 1  # SY5 > BH01 10m
    assert report.issue_counts["non_positive_unit_weight"] == 1  # SY5
    assert report.issue_counts["invalid_sample_depth"] == 1  # SY6
    assert report.issue_counts["extreme_unit_weight"] == 1  # SY6

    with pytest.raises(ValueError, match="not both"):
        geotech_lab_check(src, top_depth_col="取土深度(m)", depth_range_col="取土深度(m)")
    with pytest.raises(ValueError, match="gravity"):
        geotech_lab_check(src, unit_weight_col="重度(kN/m3)", gravity=0)

    # Standard Chinese/R unmeasured sentinels ('/', '-', 'NA') should not error.
    sentinels = tmp_path / "sentinels.csv"
    sentinels.write_text(
        "sample_id,depth,w,wl,wp,sr\nS1,2.0-2.4,18.5,/,—,NA\nS2,-,20.0,32.0,18.0,90.0\n",
        encoding="utf-8",
    )
    rep = geotech_lab_check(
        sentinels,
        ratio_unit="percent",
        depth_range_col="depth",
        moisture_col="w",
        liquid_limit_col="wl",
        plastic_limit_col="wp",
        saturation_col="sr",
    )
    assert rep.error_count == 0
    assert rep.warning_count == 0


def test_lizheng_merged_header_geotech_xlsx_end_to_end(tmp_path: Path) -> None:
    from cn_geo_bridge.parsers.inspect import inspect_table

    xlsx = SAMPLE_DIR / "lizheng_geotech_sample.xlsx"
    # Row 1 is a title banner; inspect_table should suggest header_row=3.
    banner = inspect_table(xlsx)
    assert any("header_row=3" in w for w in banner.warnings)

    # Reading with header_row=3, header_rows=2 merges vertical & unit header rows cleanly.
    inspected = inspect_table(xlsx, header_row=3, header_rows=2)
    col_names = [c.name for c in inspected.columns]
    assert "试样编号" in col_names
    assert "取土深度 (m)" in col_names
    assert "重度 (kN/m3)" in col_names

    out = tmp_path / "lizheng_geotech_qc.xlsx"
    report = geotech_lab_check(
        xlsx,
        out,
        ratio_unit="percent",
        header_row=3,
        header_rows=2,
        sample_id_col="试样编号",
        bh_id_col="勘探点号",
        depth_range_col="取土深度 (m)",
        wet_density_col="天然密度 (g/cm3)",
        unit_weight_col="重度 (kN/m3)",
        moisture_col="含水率 (%)",
        liquid_limit_col="液限 (%)",
        plastic_limit_col="塑限 (%)",
        void_ratio_col="孔隙比",
        saturation_col="饱和度 (%)",
        specific_gravity_col="比重",
        collar_path=SAMPLE_DIR / "borehole_collar_sample.csv",
        collar_bh_id_col="bh_id",
        highlight=True,
    )
    assert report.total_records == 4
    assert report.valid_records == 2  # SY-01 (valid clay) and SY-02 (valid NP sand)
    assert report.issue_counts["inverted_sample_depth"] == 1  # SY-03: 5.5-5.0
    assert report.issue_counts["unit_weight_density_mismatch"] == 1  # SY-03: 15.0 vs 1.9*9.81
    assert report.issue_counts["sample_exceeds_final_depth"] == 1  # SY-04: 11.4 > BH01 10.0m
    assert out.exists()


def test_geotech_optional_sample_id_none_and_cli(tmp_path: Path, capsys) -> None:
    from cn_geo_bridge import cli

    src = tmp_path / "no_sample_id.csv"
    src.write_text(
        "BoreholeID,DepthFrom_m,DepthTo_m,LL,PL,PI\n"
        "BH01,1.5,3.0,43.4,15.9,27.5\n"
        "BH01,3.0,4.5,32.6,32.7,-0.1\n",
        encoding="utf-8",
    )
    rep = geotech_lab_check(
        src,
        ratio_unit="percent",
        sample_id_col=None,
        bh_id_col="BoreholeID",
        top_depth_col="DepthFrom_m",
        bottom_depth_col="DepthTo_m",
        liquid_limit_col="LL",
        plastic_limit_col="PL",
        plasticity_index_col="PI",
    )
    assert rep.total_records == 2
    assert rep.valid_records == 1
    assert rep.issue_counts["plastic_limit_ge_liquid_limit"] == 1
    assert rep.issue_counts["non_positive_plasticity_index"] == 1
    assert rep.issues[0].record_id == "BH01"

    assert (
        cli.main(
            [
                "geotech-check",
                str(src),
                "--ratio-unit",
                "percent",
                "--no-sample-id",
                "--bh-id-col",
                "BoreholeID",
                "--top-depth-col",
                "DepthFrom_m",
                "--bottom-depth-col",
                "DepthTo_m",
                "--liquid-limit-col",
                "LL",
                "--plastic-limit-col",
                "PL",
                "--plasticity-index-col",
                "PI",
            ]
        )
        == 0
    )
    assert '"valid_records": 1' in capsys.readouterr().out

    # Conflicting --sample-id-col and --no-sample-id must fail in BOTH orders, even for "sample_id".
    for bad_args in (
        ["--no-sample-id", "--sample-id-col", "BoreholeID"],
        ["--sample-id-col", "sample_id", "--no-sample-id"],
        ["--no-sample-id", "--sample-id-col", "sample_id"],
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main(["geotech-check", str(src), *bad_args])
        assert exc.value.code == 2

    # Mapping ratio columns without explicit ratio_unit must raise (never silently assume percent).
    sr_csv = tmp_path / "sr.csv"
    sr_csv.write_text("sr\n1.2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ratio_unit.*required"):
        geotech_lab_check(sr_csv, sample_id_col=None, saturation_col="sr")
    frac_rep = geotech_lab_check(
        sr_csv, ratio_unit="fraction", sample_id_col=None, saturation_col="sr"
    )
    assert frac_rep.issue_counts["saturation_out_of_bounds"] == 1
