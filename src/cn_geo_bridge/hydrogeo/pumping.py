"""Deterministic quality checks for groundwater pumping, recovery and water-level tables."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ..models import IssueLocation, McpPumpingTestQcReport, PumpingTestQcReport
from ..parsers._qc import (
    MISSING_MARKERS,
    Findings,
    check_tolerance,
    export_target,
    number,
    read_table,
    require_bool,
    text,
    warn_unused_merge_flag,
    write_flags,
)

LevelMode = Literal["elevation", "depth_to_water"]

_STAGE_ALIASES: dict[str, str] = {
    "pumping": "pumping",
    "pump": "pumping",
    "drawdown": "pumping",
    "抽水": "pumping",
    "抽水阶段": "pumping",
    "降深": "pumping",
    "recovery": "recovery",
    "recover": "recovery",
    "rebound": "recovery",
    "恢复": "recovery",
    "水位恢复": "recovery",
    "恢复阶段": "recovery",
    "monitoring": "monitoring",
    "monitor": "monitoring",
    "static": "monitoring",
    "observation": "monitoring",
    "obs": "monitoring",
    "监测": "monitoring",
    "观测": "monitoring",
    "静水位": "monitoring",
}


_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
)


__all__ = ["LevelMode", "PumpingTestQcReport", "McpPumpingTestQcReport", "pumping_test_check"]


TimeKey = tuple[Literal["numeric", "naive", "aware"], float]


def _datetime_key(value: datetime) -> TimeKey:
    if value.utcoffset() is None:
        return "naive", value.replace(tzinfo=UTC).timestamp()
    return "aware", value.timestamp()


def _parse_time(value: object) -> TimeKey | None:
    """Parse elapsed numeric time or standard datetime into a comparable float key."""
    if isinstance(value, datetime):
        return _datetime_key(value)
    num = number(value)
    if num is not None:
        return ("numeric", num)
    raw = text(value)
    if not raw:
        return None
    try:
        iso = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        return _datetime_key(datetime.fromisoformat(iso))
    except ValueError:
        pass
    for fmt in _DATETIME_FORMATS:
        try:
            return _datetime_key(datetime.strptime(raw, fmt))
        except ValueError:
            continue
    return None


def _normalize_stage(raw_stage: str) -> tuple[str, bool]:
    """Normalize known stage labels; return (normalized_stage, is_known)."""
    key = raw_stage.strip().casefold()
    if not key:
        return ("", False)
    if key in _STAGE_ALIASES:
        return (_STAGE_ALIASES[key], True)
    return (key, False)


def pumping_test_check(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    level_mode: LevelMode,
    time_col: str = "time_min",
    level_col: str = "water_level",
    well_id_col: str | None = None,
    stage_col: str | None = None,
    static_level: float | None = None,
    static_level_col: str | None = None,
    drawdown_col: str | None = None,
    discharge_col: str | None = None,
    sheet_name: str | int = 0,
    header_row: int = 1,
    header_rows: int = 1,
    fill_merged_data: bool = False,
    source_encoding: str | None = None,
    drawdown_tolerance: float = 0.01,
    unit_jump_threshold: float = 100.0,
    highlight: bool = False,
    overwrite: bool = False,
) -> PumpingTestQcReport:
    """Check time monotonicity, drawdown consistency, discharge and unit-mix risks.

    Requires explicit `level_mode` ("elevation" for s = H0 - H, or "depth_to_water"
    for s = D - D0) and never infers static water level from the first reading.
    """
    if level_mode not in ("elevation", "depth_to_water"):
        raise ValueError("level_mode must be 'elevation' or 'depth_to_water'")
    check_tolerance("drawdown_tolerance", drawdown_tolerance)
    check_tolerance("unit_jump_threshold", unit_jump_threshold)
    if static_level is not None and static_level_col is not None:
        raise ValueError("Supply at most one of static_level or static_level_col")
    if static_level is not None and number(static_level) is None:
        raise ValueError("static_level must be a finite number")

    path = Path(input_path)
    require_bool("highlight", highlight)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise ValueError("Expected a .csv or .xlsx file")
    target = export_target(output_path, overwrite, path)

    findings = Findings()
    warn_unused_merge_flag(fill_merged_data, findings.warnings, path)
    table = read_table(
        path,
        sheet_name,
        source_encoding,
        findings.warnings,
        header_row=header_row,
        header_rows=header_rows,
        fill_merged_data=fill_merged_data,
    )
    table.validate(
        time_col,
        level_col,
        well_id_col,
        stage_col,
        static_level_col,
        drawdown_col,
        discharge_col,
    )
    if not table.rows:
        findings.warnings.append("Pumping test table contains no data rows.")

    # Track per-(well, stage) state in original row order.
    last_time: dict[tuple[str, str], TimeKey] = {}
    last_level: dict[tuple[str, str], float] = {}
    well_static: dict[str, float] = {}
    wells: set[str] = set()
    max_drawdown: float | None = None

    for i, row in enumerate(table.records(), 1):
        well = text(row[well_id_col]) if well_id_col is not None else "DEFAULT"
        if well_id_col is not None and not well:
            findings.add("pumping", i, "", "missing_well_id", "Supply a well ID.")
        if well:
            wells.add(well)

        if stage_col is not None:
            raw_stage = text(row[stage_col])
            stage, known = _normalize_stage(raw_stage)
            if not raw_stage:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "missing_stage",
                    f"Missing test stage in {stage_col}.",
                    "warning",
                )
                stage = "unspecified"
            elif not known:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "unknown_stage",
                    f"Unrecognized stage '{raw_stage}' in {stage_col}. "
                    "Expected pumping, recovery, or monitoring.",
                    "warning",
                )
        else:
            stage = "unspecified"

        series_key = (well, stage)

        # 1. Time checks in original order per well and stage.
        parsed_time = _parse_time(row[time_col])
        if parsed_time is None:
            findings.add(
                "pumping",
                i,
                well,
                "invalid_time",
                f"Expected finite elapsed time or ISO datetime in {time_col}.",
            )
        else:
            time_kind, time_val = parsed_time
            if time_kind == "numeric" and time_val < 0:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "negative_time",
                    f"Negative elapsed time {time_val} in {time_col}.",
                )
            elif series_key in last_time:
                prev_kind, prev_val = last_time[series_key]
                if {prev_kind, time_kind} == {"naive", "aware"}:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "mixed_timezones",
                        "Mixed timezone-aware and naive timestamps. Naive timestamps use UTC.",
                        "warning",
                    )
                if (prev_kind == "numeric") != (time_kind == "numeric"):
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "mixed_time_format",
                        f"Mixed numeric and datetime values in {time_col}.",
                    )
                elif time_val == prev_val:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "duplicate_time",
                        f"Duplicate time {text(row[time_col])} in {time_col}.",
                    )
                elif time_val < prev_val:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "non_monotonic_time",
                        f"Time {text(row[time_col])} goes backwards in {time_col}.",
                    )
            if time_kind != "numeric" or time_val >= 0:
                last_time[series_key] = parsed_time

        # 2. Static level resolution (explicit only; never inferred from row 1).
        h0: float | None = float(static_level) if static_level is not None else None
        if static_level_col is not None:
            raw_h0 = text(row[static_level_col])
            is_blank_h0 = not raw_h0 or raw_h0.casefold() in MISSING_MARKERS
            parsed_h0 = None if is_blank_h0 else number(row[static_level_col])
            if is_blank_h0 and well in well_static:
                h0 = well_static[well]
            elif parsed_h0 is None:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "invalid_static_level",
                    f"Check static water level in {static_level_col}.",
                    "warning" if is_blank_h0 else "error",
                )
            else:
                h0 = parsed_h0
                if well and well in well_static:
                    if abs(h0 - well_static[well]) > drawdown_tolerance:
                        findings.add(
                            "pumping",
                            i,
                            well,
                            "inconsistent_static_level",
                            f"Static level {h0} conflicts with {well_static[well]} for '{well}'.",
                        )
                elif well:
                    well_static[well] = h0

        # 3. Water level & unit-mix checks.
        level = number(row[level_col])
        if level is None:
            findings.add(
                "pumping",
                i,
                well,
                "invalid_water_level",
                f"Expected finite water level in {level_col}.",
            )
        else:
            if level_mode == "depth_to_water" and level < 0:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "negative_water_depth",
                    f"Negative depth-to-water {level} in {level_col}. "
                    "Verify artesian head or sign convention.",
                    "warning",
                )
            if level_mode == "depth_to_water" and abs(level) > 1000.0:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "suspected_unit_mix",
                    f"Depth-to-water {level} exceeds 1000 m; verify metre vs cm/mm units.",
                    "warning",
                )
            if series_key in last_level and unit_jump_threshold > 0:
                jump = abs(level - last_level[series_key])
                if jump > unit_jump_threshold:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "suspected_unit_mix",
                        f"Water level jumped by {jump:.4g} (> {unit_jump_threshold}); "
                        "verify units (m vs cm/mm) or reading error.",
                        "warning",
                    )
            last_level[series_key] = level

        # 4. Drawdown computation & cross-check.
        s_calc: float | None = None
        if level is not None and h0 is not None:
            s_calc = (h0 - level) if level_mode == "elevation" else (level - h0)
            if s_calc < -drawdown_tolerance:
                formula = "H0 - H" if level_mode == "elevation" else "D - D0"
                findings.add(
                    "pumping",
                    i,
                    well,
                    "negative_drawdown",
                    f"Computed drawdown {s_calc:.4g} ({formula}) is negative.",
                )
            elif abs(s_calc) > 500.0:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "suspected_unit_mix",
                    f"Computed drawdown {s_calc:.4g} exceeds 500 m; verify units.",
                    "warning",
                )
            if max_drawdown is None or s_calc > max_drawdown:
                max_drawdown = s_calc

        if drawdown_col is not None:
            raw_dd = text(row[drawdown_col])
            is_blank_dd = not raw_dd or raw_dd.casefold() in MISSING_MARKERS
            s_rec = None if is_blank_dd else number(row[drawdown_col])
            if s_rec is None:
                findings.add(
                    "pumping",
                    i,
                    well,
                    "invalid_drawdown",
                    f"Check recorded drawdown in {drawdown_col}.",
                    "warning" if is_blank_dd else "error",
                )
            else:
                if s_rec < -drawdown_tolerance:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "negative_recorded_drawdown",
                        f"Recorded drawdown {s_rec} in {drawdown_col} is negative.",
                    )
                if s_calc is not None and abs(s_rec - s_calc) > drawdown_tolerance:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "drawdown_mismatch",
                        f"Recorded drawdown {s_rec:.4g} differs from computed {s_calc:.4g} "
                        f"by more than {drawdown_tolerance}.",
                    )
                if s_calc is None and (max_drawdown is None or s_rec > max_drawdown):
                    max_drawdown = s_rec

        # 5. Discharge rate checks (stage-aware).
        if discharge_col is not None:
            raw_q = text(row[discharge_col])
            is_blank_q = not raw_q or raw_q.casefold() in MISSING_MARKERS
            q = None if is_blank_q else number(row[discharge_col])
            if q is None:
                if not is_blank_q:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "invalid_discharge",
                        f"Expected finite discharge in {discharge_col}.",
                    )
                elif stage == "pumping":
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "missing_discharge",
                        f"Missing discharge rate during pumping in {discharge_col}.",
                        "warning",
                    )
            else:
                if q < 0:
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "negative_discharge",
                        f"Negative discharge {q} in {discharge_col}.",
                    )
                elif q == 0:
                    if stage == "pumping":
                        findings.add(
                            "pumping",
                            i,
                            well,
                            "non_positive_discharge",
                            f"Discharge must be positive during pumping in {discharge_col}.",
                        )
                    elif stage == "unspecified":
                        findings.add(
                            "pumping",
                            i,
                            well,
                            "zero_discharge_unspecified_stage",
                            f"Zero discharge in {discharge_col} without stage_col; "
                            "specify stage_col for recovery or monitoring rows.",
                            "warning",
                        )
                elif stage == "recovery":
                    findings.add(
                        "pumping",
                        i,
                        well,
                        "unexpected_recovery_discharge",
                        f"Positive discharge {q} recorded during recovery stage.",
                        "warning",
                    )

    pumping_cols = {
        "missing_well_id": well_id_col,
        "missing_stage": stage_col,
        "unknown_stage": stage_col,
        "invalid_time": time_col,
        "negative_time": time_col,
        "mixed_time_format": time_col,
        "duplicate_time": time_col,
        "non_monotonic_time": time_col,
        "invalid_static_level": static_level_col,
        "inconsistent_static_level": static_level_col,
        "invalid_water_level": level_col,
        "negative_water_depth": level_col,
        "extreme_water_depth": level_col,
        "suspected_unit_mix": level_col,
        "negative_drawdown": level_col,
        "extreme_drawdown": level_col,
        "invalid_drawdown": drawdown_col,
        "negative_recorded_drawdown": drawdown_col,
        "drawdown_mismatch": drawdown_col,
        "invalid_discharge": discharge_col,
        "missing_discharge": discharge_col,
        "negative_discharge": discharge_col,
        "non_positive_discharge": discharge_col,
        "non_positive_pumping_discharge": discharge_col,
        "zero_discharge_unspecified_stage": discharge_col,
        "unexpected_recovery_discharge": discharge_col,
    }
    for issue in findings.issues:
        raw_row = issue.row_index
        issue.location = IssueLocation(
            source_file=path.name,
            sheet=0 if suffix == ".csv" else sheet_name,
            source_row=table.source_row_for(raw_row) if raw_row is not None else None,
            data_row=table.non_blank_row_for(raw_row) if raw_row is not None else None,
            column=pumping_cols.get(issue.code),
            record_id=issue.record_id,
        )
    if target is not None:
        write_flags(table, findings.issues, "pumping", target, overwrite, highlight=highlight)

    error_rows = {
        issue.row_index
        for issue in findings.issues
        if issue.severity == "error" and issue.row_index is not None
    }
    well_count = len(wells) if well_id_col is not None else (1 if table.rows else 0)
    return PumpingTestQcReport(
        input_path=str(path),
        output_path=str(target) if target is not None else None,
        file_format="csv" if suffix == ".csv" else "xlsx",
        level_mode=level_mode,
        well_count=well_count,
        total_records=len(table.rows),
        valid_records=len(table.rows) - len(error_rows),
        max_drawdown=round(max_drawdown, 6) if max_drawdown is not None else None,
        **findings.summary(),
    )
