"""Validate strata depths, continuity and elevations in metres."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from ..models import BoreholeStrataQcReport, IssueLocation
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


@dataclass
class _Meta:
    elevation: float | None = None
    final: float | None = None


@dataclass
class _Interval:
    row: int
    top: float
    bottom: float


def _metadata(
    row: dict[str, object],
    elevation: str | None,
    final: str | None,
    source: str,
    index: int,
    bh: str,
    findings: Findings,
) -> _Meta:
    meta = _Meta()
    if elevation is not None:
        meta.elevation = number(row[elevation])
        if meta.elevation is None:
            findings.add(
                source,
                index,
                bh,
                "missing_or_invalid_collar_elev",
                f"Check collar elevation in {elevation}.",
                "error" if text(row[elevation]) else "warning",
            )
    if final is not None:
        depth = number(row[final])
        if depth is None or depth <= 0:
            findings.add(
                source,
                index,
                bh,
                "invalid_final_depth",
                f"Supply a positive final depth in {final}.",
            )
        else:
            meta.final = depth
    return meta


def _collars(
    table: Table,
    bh_id: str,
    x: str | None,
    y: str | None,
    elevation: str | None,
    final: str | None,
    strata_ids: set[str],
    findings: Findings,
) -> dict[str, _Meta]:
    table.validate(bh_id, x, y, elevation, final)
    collars = {}
    for i, row in enumerate(table.records(), 1):
        bh = text(row[bh_id])
        if not bh:
            findings.add("collar", i, bh, "missing_bh_id", "Supply a borehole ID.")
        elif bh in collars:
            findings.add(
                "collar",
                i,
                bh,
                "duplicate_borehole_id",
                "Resolve duplicate collars. The first row supplies metadata.",
            )
        elif bh not in strata_ids:
            findings.add(
                "collar",
                i,
                bh,
                "collar_without_strata",
                "Check for absent strata records.",
                "warning",
            )
        if any(number(row[col]) is None for col in (x, y) if col is not None):
            findings.add(
                "collar",
                i,
                bh,
                "missing_or_invalid_collar_coord",
                "Check the mapped collar coordinates.",
            )
        meta = _metadata(row, elevation, final, "collar", i, bh, findings)
        if bh:
            collars.setdefault(bh, meta)
    return collars


def _different(a: float, b: float, tolerance: float) -> bool:
    return a < b - tolerance or a > b + tolerance


def _merge_meta(meta: _Meta, current: _Meta, depth_tol: float, elev_tol: float) -> bool:
    """Keep the first usable value per field, including values supplied on later rows."""
    if meta.elevation is None:
        meta.elevation = current.elevation
    if meta.final is None:
        meta.final = current.final
    return any(
        a is not None and b is not None and _different(a, b, tol)
        for a, b, tol in (
            (current.elevation, meta.elevation, elev_tol),
            (current.final, meta.final, depth_tol),
        )
    )


def _continuity(
    bh: str, intervals: list[_Interval], final: float | None, tol: float, findings: Findings
) -> None:
    """Check source order first, then track the deepest covered boundary in sorted order."""
    for previous, current in pairwise(intervals):
        if (current.top, current.bottom) < (previous.top, previous.bottom):
            findings.add(
                "strata",
                current.row,
                bh,
                "unsorted_strata",
                "Sort by top depth, then bottom depth.",
                "warning",
            )
    intervals.sort(key=lambda interval: (interval.top, interval.bottom))
    deepest = intervals[0]
    if deepest.top > tol:
        findings.add(
            "strata",
            deepest.row,
            bh,
            "nonzero_start_depth",
            f"First interval starts at {deepest.top:g} m. Check the collar.",
            "warning",
        )
    for current in intervals[1:]:
        delta = current.top - deepest.bottom
        if current.top < deepest.bottom - tol:
            overlap = min(deepest.bottom, current.bottom) - current.top
            findings.add(
                "strata",
                current.row,
                bh,
                "strata_overlap",
                f"Overlap of {overlap:g} m with row {deepest.row}. Check boundaries.",
            )
        elif current.top > deepest.bottom + tol:
            findings.add(
                "strata",
                current.row,
                bh,
                "strata_gap",
                f"Gap of {delta:g} m after row {deepest.row}. Check missing layers.",
            )
        if current.bottom > deepest.bottom:
            deepest = current
    if final is not None and deepest.bottom < final - tol:
        findings.add(
            "strata",
            deepest.row,
            bh,
            "incomplete_final_depth",
            f"Strata end at {deepest.bottom} m before final depth {final} m.",
            "warning",
        )


def borehole_strata_check(
    strata_path: str | Path,
    collar_path: str | Path | None = None,
    output_path: str | Path | None = None,
    *,
    strata_sheet_name: str | int = 0,
    collar_sheet_name: str | int = 0,
    source_encoding: str | None = None,
    bh_id_col: str = "bh_id",
    top_depth_col: str = "top_depth",
    bottom_depth_col: str = "bottom_depth",
    thickness_col: str | None = None,
    lithology_col: str | None = None,
    collar_elev_col: str | None = None,
    top_elev_col: str | None = None,
    bottom_elev_col: str | None = None,
    final_depth_col: str | None = None,
    collar_bh_id_col: str | None = None,
    collar_x_col: str | None = None,
    collar_y_col: str | None = None,
    collar_table_elev_col: str | None = None,
    collar_final_depth_col: str | None = None,
    strata_header_row: int = 1,
    strata_header_rows: int = 1,
    collar_header_row: int = 1,
    collar_header_rows: int = 1,
    fill_merged_data: bool = False,
    depth_tolerance: float = 1e-4,
    elev_tolerance: float = 0.01,
    highlight: bool = False,
    overwrite: bool = False,
) -> BoreholeStrataQcReport:
    """Check a strata table alone or join collars by trimmed, case-sensitive borehole ID."""
    path = Path(strata_path)
    require_bool("highlight", highlight)
    collar = Path(collar_path) if collar_path is not None else None
    inputs = (path, collar) if collar else (path,)
    target = export_target(output_path, overwrite, *inputs)
    check_tolerance("depth_tolerance", depth_tolerance)
    check_tolerance("elev_tolerance", elev_tolerance)
    findings = Findings()
    warn_unused_merge_flag(fill_merged_data, findings.warnings, *inputs)
    strata = read_table(
        path,
        strata_sheet_name,
        source_encoding,
        findings.warnings,
        header_row=strata_header_row,
        header_rows=strata_header_rows,
        fill_merged_data=fill_merged_data,
    )
    strata.validate(
        bh_id_col,
        top_depth_col,
        bottom_depth_col,
        thickness_col,
        lithology_col,
        top_elev_col,
        bottom_elev_col,
        None if collar else collar_elev_col,
        None if collar else final_depth_col,
    )
    ids = {text(row[bh_id_col]) for row in strata.records()} - {""}
    metadata: dict[str, _Meta] = {}
    collar_count = 0
    collar_table: Table | None = None
    collar_id_name = collar_bh_id_col or bh_id_col
    collar_elev_name: str | None = collar_elev_col
    collar_final_name: str | None = final_depth_col
    if collar:
        collar_table = read_table(
            collar,
            collar_sheet_name,
            source_encoding,
            findings.warnings,
            header_row=collar_header_row,
            header_rows=collar_header_rows,
            fill_merged_data=fill_merged_data,
        )
        collar_count = len(collar_table.rows)
        elevation = collar_table_elev_col or collar_elev_col
        final = collar_final_depth_col or final_depth_col
        if elevation is None and "collar_elev" in collar_table.header:
            elevation = "collar_elev"
        if final is None and "final_depth" in collar_table.header:
            final = "final_depth"
        collar_elev_name = elevation
        collar_final_name = final
        metadata = _collars(
            collar_table,
            collar_id_name,
            collar_x_col,
            collar_y_col,
            elevation,
            final,
            ids,
            findings,
        )
    elif collar_elev_col is not None or final_depth_col is not None:
        for i, row in enumerate(strata.records(), 1):
            bh = text(row[bh_id_col])
            prior = metadata.get(bh, _Meta())
            elevation, final = collar_elev_col, final_depth_col
            if (
                elevation
                and prior.elevation is not None
                and text(row[elevation]).casefold() in MISSING_MARKERS | {""}
            ):
                elevation = None
            if (
                final
                and prior.final is not None
                and text(row[final]).casefold() in MISSING_MARKERS | {""}
            ):
                final = None
            current = _metadata(row, elevation, final, "strata", i, bh, findings)
            if bh and _merge_meta(
                metadata.setdefault(bh, _Meta()), current, depth_tolerance, elev_tolerance
            ):
                findings.add(
                    "strata",
                    i,
                    bh,
                    "inconsistent_single_table_meta",
                    "Check conflicting collar elevations or final depths for this hole.",
                )

    groups: dict[str, list[_Interval]] = defaultdict(list)
    for i, row in enumerate(strata.records(), 1):
        bh = text(row[bh_id_col])
        if not bh:
            findings.add("strata", i, bh, "missing_bh_id", "Supply a borehole ID.")
        elif collar and bh not in metadata:
            findings.add(
                "strata", i, bh, "orphan_borehole_id", "Check ID against the collar table."
            )
        if lithology_col is not None and not text(row[lithology_col]):
            findings.add("strata", i, bh, "missing_lithology", "Supply lithology.", "warning")
        top, bottom = number(row[top_depth_col]), number(row[bottom_depth_col])
        meta = metadata.get(bh, _Meta())
        for field, depth in ((top_elev_col, top), (bottom_elev_col, bottom)):
            if field is None:
                continue
            value = number(row[field])
            if value is None:
                findings.add(
                    "strata",
                    i,
                    bh,
                    "invalid_elevation_value",
                    f"Supply a finite elevation in {field}.",
                )
            elif meta.elevation is not None and depth is not None:
                expected = meta.elevation - depth
                if _different(value, expected, elev_tolerance):
                    findings.add(
                        "strata",
                        i,
                        bh,
                        "elevation_mismatch",
                        f"Check {field}. Collar minus depth gives {expected:g} m.",
                    )
        if bottom is not None and meta.final is not None and bottom > meta.final + depth_tolerance:
            findings.add(
                "strata",
                i,
                bh,
                "exceeds_final_depth",
                f"Layer bottom exceeds final depth {meta.final:g} m.",
            )
        negative = (top is not None and top < -depth_tolerance) or (
            bottom is not None and bottom < 0
        )
        if negative:
            neg_col = (
                top_depth_col if (top is not None and top < -depth_tolerance) else bottom_depth_col
            )
            findings.add(
                "strata",
                i,
                bh,
                "negative_depth",
                "Check negative depth values.",
                column=neg_col,
            )
        if top is None or bottom is None:
            bad_col = top_depth_col if top is None else bottom_depth_col
            findings.add(
                "strata",
                i,
                bh,
                "invalid_depth_value",
                "Supply finite top and bottom depths.",
                column=bad_col,
            )
            continue
        if bottom <= top:
            findings.add(
                "strata", i, bh, "non_positive_thickness", "Bottom depth must exceed top depth."
            )
        elif bh and not negative:
            groups[bh].append(_Interval(i, top, bottom))
        if thickness_col is not None:
            raw_thick = text(row[thickness_col])
            thick = number(row[thickness_col])
            if thick is None:
                findings.add(
                    "strata",
                    i,
                    bh,
                    "invalid_thickness_value",
                    f"Supply a finite layer thickness in {thickness_col}.",
                    "error" if raw_thick else "warning",
                )
            elif thick <= 0:
                findings.add(
                    "strata",
                    i,
                    bh,
                    "non_positive_recorded_thickness",
                    f"Layer thickness {thick:g} m in {thickness_col} must be positive.",
                )
            elif bottom > top:
                expected_thick = bottom - top
                if _different(thick, expected_thick, depth_tolerance):
                    findings.add(
                        "strata",
                        i,
                        bh,
                        "thickness_mismatch",
                        f"Thickness {thick:g} m in {thickness_col} != bottom - top "
                        f"({expected_thick:g} m).",
                    )

    for bh, intervals in groups.items():
        _continuity(bh, intervals, metadata.get(bh, _Meta()).final, depth_tolerance, findings)
    strata_cols = {
        "missing_bh_id": bh_id_col,
        "orphan_borehole_id": bh_id_col,
        "missing_lithology": lithology_col,
        "exceeds_final_depth": bottom_depth_col,
        "incomplete_final_depth": bottom_depth_col,
        "non_positive_thickness": bottom_depth_col,
        "negative_depth": top_depth_col,
        "invalid_depth_value": top_depth_col,
        "strata_gap": top_depth_col,
        "strata_overlap": top_depth_col,
        "nonzero_start_depth": top_depth_col,
        "unsorted_strata": top_depth_col,
        "invalid_thickness_value": thickness_col,
        "non_positive_recorded_thickness": thickness_col,
        "thickness_mismatch": thickness_col,
        "invalid_final_depth": final_depth_col,
        "missing_or_invalid_collar_elev": collar_elev_col,
    }
    collar_cols = {
        "missing_bh_id": collar_id_name,
        "duplicate_borehole_id": collar_id_name,
        "collar_without_strata": collar_id_name,
        "missing_or_invalid_collar_coord": collar_x_col or collar_y_col,
        "missing_or_invalid_collar_elev": collar_elev_name,
        "invalid_final_depth": collar_final_name,
    }
    for issue in findings.issues:
        is_collar = issue.source == "collar" and collar is not None and collar_table is not None
        src_path = collar if is_collar else path
        src_table = collar_table if is_collar else strata
        src_sheet = collar_sheet_name if is_collar else strata_sheet_name
        col_map = collar_cols if is_collar else strata_cols
        col_name = (
            issue.location.column
            if issue.location is not None and issue.location.column is not None
            else col_map.get(issue.code)
        )
        if col_name is None and issue.code in {"invalid_elevation_value", "elevation_mismatch"}:
            if top_elev_col and top_elev_col in issue.message:
                col_name = top_elev_col
            elif bottom_elev_col and bottom_elev_col in issue.message:
                col_name = bottom_elev_col
        raw_row = issue.row_index
        source_row = src_table.source_row_for(raw_row) if raw_row is not None else None
        data_row = src_table.non_blank_row_for(raw_row) if raw_row is not None else None
        issue.location = IssueLocation(
            source_file=src_path.name,
            sheet=0 if src_path.suffix.lower() == ".csv" else src_sheet,
            source_row=source_row,
            data_row=data_row,
            column=col_name,
            record_id=issue.record_id,
        )
    findings.issues.sort(key=lambda issue: (issue.source != "collar", issue.row_index or 0))
    if target:
        write_flags(strata, findings.issues, "strata", target, overwrite, highlight=highlight)
    return BoreholeStrataQcReport(
        strata_path=str(path),
        collar_path=str(collar) if collar else None,
        output_path=str(target) if target else None,
        borehole_count=len(ids),
        strata_row_count=len(strata.rows),
        collar_row_count=collar_count,
        **findings.summary(),
    )
