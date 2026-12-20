"""Deterministic physical-bound quality checks for geotechnical laboratory index tables."""

import math
import re
from pathlib import Path
from typing import Literal

from ..models import GeotechLabQcReport, IssueLocation, McpGeotechLabQcReport
from ..parsers._qc import (
    MISSING_MARKERS,
    Findings,
    Table,
    check_tolerance,
    export_target,
    number,
    read_table,
    require_bool,
    text,
    warn_unused_merge_flag,
    write_flags,
)

RatioUnit = Literal["percent", "fraction"]

_NON_PLASTIC_MARKERS = {
    "np",
    "n.p.",
    "n.p",
    "non-plastic",
    "nonplastic",
    "无塑性",
    "非塑性",
}


_DEPTH_RANGE_RE = re.compile(
    r"^\s*([+-]?\d+(?:\.\d+)?)\s*[-~～–—至]\s*([+-]?\d+(?:\.\d+)?)\s*(?:m|米)?\s*$",
    re.IGNORECASE,
)
_SINGLE_DEPTH_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(?:m|米)?\s*$", re.IGNORECASE)


def _parse_depth_range(value: object) -> tuple[float | None, float | None, bool]:
    """Parse single-column depth interval ('2.0-2.4', '2.0~2.4m', or '3.5').

    Returns (top_depth, bottom_depth, is_invalid).
    """
    if isinstance(value, bool):
        return (None, None, True)
    num = number(value)
    if num is not None:
        return (num, num, False)
    raw = text(value)
    if not raw or raw.casefold() in MISSING_MARKERS:
        return (None, None, False)
    match = _DEPTH_RANGE_RE.match(raw)
    if match:
        top_v, bot_v = float(match.group(1)), float(match.group(2))
        if math.isfinite(top_v) and math.isfinite(bot_v):
            return (top_v, bot_v, False)
        return (None, None, True)
    single = _SINGLE_DEPTH_RE.match(raw)
    if single:
        depth_v = float(single.group(1))
        if math.isfinite(depth_v):
            return (depth_v, depth_v, False)
    return (None, None, True)


__all__ = ["RatioUnit", "GeotechLabQcReport", "McpGeotechLabQcReport", "geotech_lab_check"]


def _is_non_plastic(value: object) -> bool:
    return text(value).casefold() in _NON_PLASTIC_MARKERS


def _parse_optional_number(
    row: dict[str, object],
    col: str | None,
    *,
    allow_non_plastic: bool = False,
) -> tuple[float | None, bool, bool]:
    """Return (parsed_value, is_invalid, is_non_plastic)."""
    if col is None:
        return (None, False, False)
    raw = row[col]
    raw_text = text(raw)
    if not raw_text or raw_text.casefold() in MISSING_MARKERS:
        return (None, False, False)
    if allow_non_plastic and _is_non_plastic(raw):
        return (None, False, True)
    val = number(raw)
    if val is None:
        return (None, True, False)
    return (val, False, False)


def _read_collar_depths(
    collar_table: Table,
    bh_col: str,
    final_col: str,
    findings: Findings,
) -> dict[str, float | None]:
    collar_table.validate(bh_col, final_col)
    collars: dict[str, float | None] = {}
    for i, row in enumerate(collar_table.records(), 1):
        bh = text(row[bh_col])
        if not bh:
            findings.add("collar", i, "", "missing_bh_id", "Supply a borehole ID.")
            continue
        if bh in collars:
            findings.add(
                "collar",
                i,
                bh,
                "duplicate_borehole_id",
                "Resolve duplicate collar records. The first row supplies final depth.",
            )
            continue
        depth = number(row[final_col])
        if depth is None or depth <= 0:
            findings.add(
                "collar",
                i,
                bh,
                "invalid_final_depth",
                f"Supply a positive final depth in {final_col}.",
            )
            collars[bh] = None
        else:
            collars[bh] = depth
    return collars


def geotech_lab_check(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    ratio_unit: RatioUnit | None = None,
    sample_id_col: str | None = "sample_id",
    bh_id_col: str | None = None,
    top_depth_col: str | None = None,
    bottom_depth_col: str | None = None,
    depth_range_col: str | None = None,
    moisture_col: str | None = None,
    liquid_limit_col: str | None = None,
    plastic_limit_col: str | None = None,
    plasticity_index_col: str | None = None,
    liquidity_index_col: str | None = None,
    saturation_col: str | None = None,
    void_ratio_col: str | None = None,
    specific_gravity_col: str | None = None,
    wet_density_col: str | None = None,
    dry_density_col: str | None = None,
    unit_weight_col: str | None = None,
    collar_path: str | Path | None = None,
    collar_bh_id_col: str | None = None,
    collar_final_depth_col: str | None = None,
    sheet_name: str | int = 0,
    collar_sheet_name: str | int = 0,
    header_row: int = 1,
    header_rows: int = 1,
    collar_header_row: int = 1,
    collar_header_rows: int = 1,
    fill_merged_data: bool = False,
    source_encoding: str | None = None,
    index_tolerance: float = 0.2,
    liquidity_tolerance: float = 0.05,
    saturation_tolerance: float = 0.5,
    density_tolerance: float = 0.01,
    unit_weight_tolerance: float = 0.5,
    gravity: float = 9.81,
    depth_tolerance: float = 1e-4,
    highlight: bool = False,
    overwrite: bool = False,
) -> GeotechLabQcReport:
    """Validate physical bounds and phase relations in soil/rock lab index tables.

    Requires explicit `ratio_unit` ("percent" for 0-100%, or "fraction" for 0-1)
    for moisture, Atterberg limits and saturation, and at least one mapped
    measurement column. Plasticity index (IP) is evaluated in percentage points
    and liquidity index (IL) is dimensionless. Non-plastic markers (e.g. NP) are
    recognized and excluded from plasticity formulas.
    """
    if ratio_unit is not None and ratio_unit not in ("percent", "fraction"):
        raise ValueError("ratio_unit must be 'percent' or 'fraction'")
    ratio_cols = (moisture_col, liquid_limit_col, plastic_limit_col, saturation_col)
    if any(col is not None for col in ratio_cols) and ratio_unit is None:
        raise ValueError(
            "ratio_unit ('percent' or 'fraction') is required when mapping moisture, "
            "liquid limit, plastic limit or saturation columns"
        )
    check_tolerance("index_tolerance", index_tolerance)
    check_tolerance("liquidity_tolerance", liquidity_tolerance)
    check_tolerance("saturation_tolerance", saturation_tolerance)
    check_tolerance("density_tolerance", density_tolerance)
    check_tolerance("unit_weight_tolerance", unit_weight_tolerance)
    check_tolerance("depth_tolerance", depth_tolerance)
    if isinstance(gravity, bool) or not math.isfinite(gravity) or gravity <= 0:
        raise ValueError("gravity must be finite and > 0")
    if depth_range_col is not None and (top_depth_col is not None or bottom_depth_col is not None):
        raise ValueError(
            "Supply either depth_range_col or top_depth_col/bottom_depth_col, not both"
        )

    if sample_id_col == "":
        sample_id_col = None

    measurement_cols = [
        col
        for col in (
            top_depth_col,
            bottom_depth_col,
            depth_range_col,
            moisture_col,
            liquid_limit_col,
            plastic_limit_col,
            plasticity_index_col,
            liquidity_index_col,
            saturation_col,
            void_ratio_col,
            specific_gravity_col,
            wet_density_col,
            dry_density_col,
            unit_weight_col,
        )
        if col is not None
    ]
    if not measurement_cols:
        raise ValueError("Map at least one geotechnical measurement or depth column")

    path = Path(input_path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise ValueError("Expected a .csv or .xlsx file")

    collar_file = Path(collar_path) if collar_path is not None else None
    if collar_file is not None and bh_id_col is None:
        raise ValueError("bh_id_col is required when collar_path is supplied")

    inputs = (path, collar_file) if collar_file is not None else (path,)
    require_bool("highlight", highlight)
    target = export_target(output_path, overwrite, *inputs)

    findings = Findings()
    warn_unused_merge_flag(fill_merged_data, findings.warnings, *inputs)
    table = read_table(
        path,
        sheet_name,
        source_encoding,
        findings.warnings,
        header_row=header_row,
        header_rows=header_rows,
        fill_merged_data=fill_merged_data,
    )
    table.validate(sample_id_col, bh_id_col, *measurement_cols)
    if not table.rows:
        findings.warnings.append("Geotechnical lab table contains no data rows.")

    collars: dict[str, float | None] | None = None
    collar_table = None
    if collar_file is not None:
        collar_table = read_table(
            collar_file,
            collar_sheet_name,
            source_encoding,
            findings.warnings,
            header_row=collar_header_row,
            header_rows=collar_header_rows,
            fill_merged_data=fill_merged_data,
        )
        c_bh = collar_bh_id_col or bh_id_col
        assert c_bh is not None
        c_final = collar_final_depth_col or "final_depth"
        collars = _read_collar_depths(collar_table, c_bh, c_final, findings)

    pct_scale = 100.0 if ratio_unit == "fraction" else 1.0
    seen_samples: set[str] = set()

    for i, row in enumerate(table.records(), 1):
        if sample_id_col is not None:
            sid = text(row[sample_id_col])
            if not sid:
                findings.add(
                    "geotech", i, "", "missing_sample_id", "Supply a sample ID.", "warning"
                )
            elif sid in seen_samples:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "duplicate_sample_id",
                    f"Duplicate sample ID '{sid}' in {sample_id_col}.",
                )
            else:
                seen_samples.add(sid)
        else:
            sid = text(row[bh_id_col]) if bh_id_col is not None else ""

        # 1. Sample depth & borehole collar consistency.
        if depth_range_col is not None:
            top_d, bot_d, bad_range = _parse_depth_range(row[depth_range_col])
            if bad_range:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "invalid_sample_depth",
                    f"Invalid depth interval in {depth_range_col}.",
                )
        else:
            top_d, bad_top, _ = _parse_optional_number(row, top_depth_col)
            bot_d, bad_bot, _ = _parse_optional_number(row, bottom_depth_col)
            if bad_top:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "invalid_sample_depth",
                    f"Invalid number in {top_depth_col}.",
                    column=top_depth_col,
                )
            if bad_bot:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "invalid_sample_depth",
                    f"Invalid number in {bottom_depth_col}.",
                    column=bottom_depth_col,
                )
        if top_d is not None and top_d < -depth_tolerance:
            findings.add(
                "geotech",
                i,
                sid,
                "negative_sample_depth",
                f"Negative depth {top_d} in {depth_range_col or top_depth_col}.",
                column=depth_range_col or top_depth_col,
            )
        if bot_d is not None and bot_d < -depth_tolerance:
            findings.add(
                "geotech",
                i,
                sid,
                "negative_sample_depth",
                f"Negative depth {bot_d} in {depth_range_col or bottom_depth_col}.",
                column=depth_range_col or bottom_depth_col,
            )
        if top_d is not None and bot_d is not None and bot_d < top_d - depth_tolerance:
            findings.add(
                "geotech",
                i,
                sid,
                "inverted_sample_depth",
                f"Sample bottom depth {bot_d} is shallower than top depth {top_d}.",
            )

        if collars is not None and bh_id_col is not None:
            bh = text(row[bh_id_col])
            if not bh:
                findings.add(
                    "geotech", i, sid, "missing_bh_id", f"Missing borehole ID in {bh_id_col}."
                )
            elif bh not in collars:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "orphan_borehole_id",
                    f"Borehole '{bh}' is not present in collar table.",
                )
            else:
                final_depth = collars[bh]
                deepest = (
                    max(d for d in (top_d, bot_d) if d is not None)
                    if (top_d is not None or bot_d is not None)
                    else None
                )
                if (
                    final_depth is not None
                    and deepest is not None
                    and deepest > final_depth + depth_tolerance
                ):
                    findings.add(
                        "geotech",
                        i,
                        sid,
                        "sample_exceeds_final_depth",
                        f"Sample depth {deepest} exceeds '{bh}' final depth {final_depth}.",
                    )

        # 2. Moisture content w.
        w_val, bad_w, _ = _parse_optional_number(row, moisture_col)
        w_pct: float | None = None
        if bad_w:
            findings.add(
                "geotech", i, sid, "invalid_numeric_value", f"Invalid moisture in {moisture_col}."
            )
        elif w_val is not None:
            w_pct = w_val * pct_scale
            if w_pct < 0:
                findings.add(
                    "geotech", i, sid, "negative_moisture", f"Negative moisture content {w_val}."
                )
            elif w_pct > 200.0:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "extreme_moisture",
                    f"Moisture {w_pct:.2f}% exceeds 200%; verify organic/peat soil or unit.",
                    "warning",
                )

        # 3. Atterberg limits (wL, wP, IP in percentage points, IL dimensionless).
        wl_val, bad_wl, _ = _parse_optional_number(row, liquid_limit_col, allow_non_plastic=True)
        wp_val, bad_wp, _ = _parse_optional_number(row, plastic_limit_col, allow_non_plastic=True)
        ip_val, bad_ip, _ = _parse_optional_number(
            row, plasticity_index_col, allow_non_plastic=True
        )
        il_val, bad_il, _ = _parse_optional_number(row, liquidity_index_col, allow_non_plastic=True)
        for col_name, bad in (
            (liquid_limit_col, bad_wl),
            (plastic_limit_col, bad_wp),
            (plasticity_index_col, bad_ip),
            (liquidity_index_col, bad_il),
        ):
            if bad:
                findings.add(
                    "geotech", i, sid, "invalid_numeric_value", f"Invalid value in {col_name}."
                )

        wl_pct = wl_val * pct_scale if wl_val is not None else None
        wp_pct = wp_val * pct_scale if wp_val is not None else None
        if wl_pct is not None and wl_pct < 0:
            findings.add(
                "geotech",
                i,
                sid,
                "negative_atterberg_limit",
                f"Negative liquid limit {wl_val}.",
                column=liquid_limit_col,
            )
        if wp_pct is not None and wp_pct < 0:
            findings.add(
                "geotech",
                i,
                sid,
                "negative_atterberg_limit",
                f"Negative plastic limit {wp_val}.",
                column=plastic_limit_col,
            )
        if ip_val is not None and ip_val <= 0:
            findings.add(
                "geotech",
                i,
                sid,
                "non_positive_plasticity_index",
                f"Plasticity index {ip_val} must be positive for plastic soils.",
            )

        if wl_pct is not None and wp_pct is not None and wl_pct >= 0 and wp_pct >= 0:
            ip_calc = wl_pct - wp_pct
            if ip_calc <= 0:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "plastic_limit_ge_liquid_limit",
                    f"Plastic limit ({wp_pct:.2f}%) >= liquid limit ({wl_pct:.2f}%).",
                )
            else:
                if ip_val is not None and ip_val > 0 and abs(ip_val - ip_calc) > index_tolerance:
                    findings.add(
                        "geotech",
                        i,
                        sid,
                        "plasticity_index_mismatch",
                        f"Recorded IP ({ip_val:.2f} percentage points, even in fraction mode) "
                        f"differs from wL - wP ({ip_calc:.2f}).",
                    )
                if (
                    (ip_val is None or ip_val > 0)
                    and il_val is not None
                    and w_pct is not None
                    and w_pct >= 0
                ):
                    il_calc = (w_pct - wp_pct) / ip_calc
                    if abs(il_val - il_calc) > liquidity_tolerance:
                        findings.add(
                            "geotech",
                            i,
                            sid,
                            "liquidity_index_mismatch",
                            f"Recorded IL ({il_val:.3f}) != (w - wP)/IP ({il_calc:.3f}).",
                        )

        # 4. Saturation Sr (%).
        sr_val, bad_sr, _ = _parse_optional_number(row, saturation_col)
        sr_pct: float | None = None
        if bad_sr:
            findings.add(
                "geotech",
                i,
                sid,
                "invalid_numeric_value",
                f"Invalid saturation in {saturation_col}.",
            )
        elif sr_val is not None:
            sr_pct = sr_val * pct_scale
            if sr_pct < 0 or sr_pct > 100.0 + saturation_tolerance:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "saturation_out_of_bounds",
                    f"Saturation {sr_pct:.2f}% outside [0, {100.0 + saturation_tolerance:.2f}%].",
                )

        # 5. Void ratio e.
        e_val, bad_e, _ = _parse_optional_number(row, void_ratio_col)
        if bad_e:
            findings.add(
                "geotech",
                i,
                sid,
                "invalid_numeric_value",
                f"Invalid void ratio in {void_ratio_col}.",
            )
        elif e_val is not None:
            if e_val <= 0:
                findings.add(
                    "geotech", i, sid, "non_positive_void_ratio", f"Void ratio {e_val} must be > 0."
                )
            elif e_val > 5.0:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "extreme_void_ratio",
                    f"Void ratio {e_val} exceeds 5.0; verify soft organic/peat soil.",
                    "warning",
                )

        # 6. Specific gravity Gs.
        gs_val, bad_gs, _ = _parse_optional_number(row, specific_gravity_col)
        if bad_gs:
            findings.add(
                "geotech",
                i,
                sid,
                "invalid_numeric_value",
                f"Invalid specific gravity in {specific_gravity_col}.",
            )
        elif gs_val is not None:
            if gs_val <= 0:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "non_positive_specific_gravity",
                    f"Specific gravity {gs_val} must be > 0.",
                )
            elif gs_val < 2.0 or gs_val > 3.5:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "extreme_specific_gravity",
                    f"Specific gravity {gs_val} is outside typical mineral range [2.0, 3.5].",
                    "warning",
                )

        # 7. Wet & dry densities, unit weight (kN/m3) and moisture cross-checks.
        rho_val, bad_rho, _ = _parse_optional_number(row, wet_density_col)
        rhod_val, bad_rhod, _ = _parse_optional_number(row, dry_density_col)
        gamma_val, bad_gamma, _ = _parse_optional_number(row, unit_weight_col)
        if bad_rho:
            findings.add(
                "geotech",
                i,
                sid,
                "invalid_numeric_value",
                f"Invalid wet density in {wet_density_col}.",
            )
        if bad_rhod:
            findings.add(
                "geotech",
                i,
                sid,
                "invalid_numeric_value",
                f"Invalid dry density in {dry_density_col}.",
            )
        if bad_gamma:
            findings.add(
                "geotech",
                i,
                sid,
                "invalid_numeric_value",
                f"Invalid unit weight in {unit_weight_col}.",
            )
        if rho_val is not None and rho_val <= 0:
            findings.add(
                "geotech",
                i,
                sid,
                "non_positive_density",
                f"Wet density {rho_val} must be > 0.",
                column=wet_density_col,
            )
        if rhod_val is not None and rhod_val <= 0:
            findings.add(
                "geotech",
                i,
                sid,
                "non_positive_density",
                f"Dry density {rhod_val} must be > 0.",
                column=dry_density_col,
            )
        if gamma_val is not None:
            if gamma_val <= 0:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "non_positive_unit_weight",
                    f"Unit weight {gamma_val} must be > 0.",
                )
            elif gamma_val < 10.0 or gamma_val > 30.0:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "extreme_unit_weight",
                    f"Unit weight {gamma_val} kN/m3 outside typical [10, 30] range.",
                    "warning",
                )
            if rho_val is not None and rho_val > 0 and gamma_val > 0:
                expected_gamma = rho_val * gravity
                if abs(gamma_val - expected_gamma) > unit_weight_tolerance:
                    findings.add(
                        "geotech",
                        i,
                        sid,
                        "unit_weight_density_mismatch",
                        f"Unit weight ({gamma_val:.2f}) != rho*g ({expected_gamma:.2f} kN/m3).",
                        "warning",
                    )
            if rhod_val is not None and rhod_val > 0 and gamma_val > 0:
                if gamma_val < rhod_val * gravity - unit_weight_tolerance:
                    findings.add(
                        "geotech",
                        i,
                        sid,
                        "dry_density_exceeds_unit_weight",
                        f"Dry density*g ({rhod_val * gravity:.2f}) > unit weight "
                        f"({gamma_val:.2f} kN/m3).",
                    )
        if rho_val is not None and rhod_val is not None and rho_val > 0 and rhod_val > 0:
            if rhod_val > rho_val + density_tolerance:
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "dry_density_exceeds_wet_density",
                    f"Dry density ({rhod_val}) exceeds wet density ({rho_val}).",
                )
            elif w_pct is not None and w_pct >= 0:
                expected_rhod = rho_val / (1.0 + w_pct / 100.0)
                if abs(rhod_val - expected_rhod) > max(density_tolerance, 0.03):
                    findings.add(
                        "geotech",
                        i,
                        sid,
                        "density_moisture_mismatch",
                        f"Dry density ({rhod_val:.3f}) != rho/(1+w) ({expected_rhod:.3f}).",
                        "warning",
                    )

        # 8. Three-phase consistency checks.
        if (
            gs_val is not None
            and gs_val > 0
            and e_val is not None
            and e_val > 0
            and rhod_val is not None
            and rhod_val > 0
        ):
            # Water density is 1 g/cm³. Compare in density units to reuse the tolerance.
            phase_density = gs_val / (1 + e_val)
            if abs(rhod_val - phase_density) > max(density_tolerance, 0.03):
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "void_ratio_density_mismatch",
                    f"Dry density ({rhod_val:.3f}) != Gs/(1+e) ({phase_density:.3f} g/cm³).",
                    "warning",
                )

        if (
            sr_pct is not None
            and 0 <= sr_pct <= 100.0 + saturation_tolerance
            and e_val is not None
            and e_val > 0
            and w_pct is not None
            and w_pct >= 0
            and gs_val is not None
            and gs_val > 0
        ):
            sr_calc = (w_pct * gs_val) / e_val
            if abs(sr_pct - sr_calc) > max(2.0, saturation_tolerance):
                findings.add(
                    "geotech",
                    i,
                    sid,
                    "phase_relation_mismatch",
                    f"Recorded Sr ({sr_pct:.2f}%) differs from (w*Gs)/e ({sr_calc:.2f}%).",
                    "warning",
                )

    geotech_cols = {
        "missing_sample_id": sample_id_col,
        "duplicate_sample_id": sample_id_col,
        "missing_bh_id": bh_id_col,
        "orphan_borehole_id": bh_id_col,
        "invalid_sample_depth": depth_range_col or top_depth_col or bottom_depth_col,
        "negative_sample_depth": depth_range_col or top_depth_col or bottom_depth_col,
        "inverted_sample_depth": bottom_depth_col or depth_range_col,
        "sample_exceeds_final_depth": bottom_depth_col or depth_range_col or top_depth_col,
        "negative_moisture": moisture_col,
        "extreme_moisture": moisture_col,
        "negative_atterberg_limit": liquid_limit_col or plastic_limit_col,
        "non_positive_plasticity_index": plasticity_index_col,
        "plastic_limit_ge_liquid_limit": plastic_limit_col or liquid_limit_col,
        "plasticity_index_mismatch": plasticity_index_col,
        "liquidity_index_mismatch": liquidity_index_col,
        "saturation_out_of_bounds": saturation_col,
        "non_positive_void_ratio": void_ratio_col,
        "extreme_void_ratio": void_ratio_col,
        "non_positive_specific_gravity": specific_gravity_col,
        "extreme_specific_gravity": specific_gravity_col,
        "non_positive_density": wet_density_col or dry_density_col,
        "extreme_density": wet_density_col or dry_density_col,
        "dry_density_gt_wet_density": dry_density_col,
        "dry_density_moisture_mismatch": dry_density_col,
        "non_positive_unit_weight": unit_weight_col,
        "unit_weight_density_mismatch": unit_weight_col,
        "void_ratio_density_mismatch": dry_density_col or void_ratio_col,
        "phase_relation_mismatch": saturation_col,
    }
    collar_cols = {
        "missing_bh_id": collar_bh_id_col or bh_id_col,
        "duplicate_borehole_id": collar_bh_id_col or bh_id_col,
        "invalid_final_depth": collar_final_depth_col or "final_depth",
    }
    for issue in findings.issues:
        is_collar = (
            issue.source == "collar" and collar_file is not None and collar_table is not None
        )
        src_path = collar_file if is_collar else path
        src_table = collar_table if is_collar else table
        src_sheet = collar_sheet_name if is_collar else sheet_name
        raw_row = issue.row_index
        col_name = (
            issue.location.column
            if issue.location is not None and issue.location.column is not None
            else (collar_cols if is_collar else geotech_cols).get(issue.code)
        )
        if col_name is None and not is_collar:
            for candidate in measurement_cols:
                if candidate in issue.message:
                    col_name = candidate
                    break
        issue.location = IssueLocation(
            source_file=src_path.name,
            sheet=0 if src_path.suffix.lower() == ".csv" else src_sheet,
            source_row=src_table.source_row_for(raw_row) if raw_row is not None else None,
            data_row=src_table.non_blank_row_for(raw_row) if raw_row is not None else None,
            column=col_name,
            record_id=issue.record_id,
        )
    if target is not None:
        write_flags(table, findings.issues, "geotech", target, overwrite, highlight=highlight)

    error_rows = {
        issue.row_index
        for issue in findings.issues
        if issue.source == "geotech" and issue.severity == "error" and issue.row_index is not None
    }
    return GeotechLabQcReport(
        input_path=str(path),
        collar_path=str(collar_file) if collar_file is not None else None,
        file_format="csv" if suffix == ".csv" else "xlsx",
        ratio_unit=ratio_unit,
        total_records=len(table.rows),
        valid_records=len(table.rows) - len(error_rows),
        checked_parameters=measurement_cols,
        **findings.summary(),
    )
