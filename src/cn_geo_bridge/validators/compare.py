"""Compare two surveys by unique textual IDs in their original coordinate units."""

import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from pyproj import CRS

from ..models import CoordCompareReport, IssueLocation, McpCoordCompareReport, QcIssue
from ..parsers._qc import (
    Findings,
    Table,
    check_tolerance,
    export_target,
    number,
    read_table,
    require_bool,
    text,
    validate_header_args,
    warn_unused_merge_flag,
    write_flags,
)
from .crs import _coordinate_columns
from .qc import _dat, _gpkg

__all__ = ["CoordCompareReport", "McpCoordCompareReport", "coord_compare"]


@dataclass(frozen=True)
class _Point:
    row: int
    identifier: str
    x: float | None
    y: float | None
    z: float | None


def _read_points(
    path: Path,
    source: str,
    findings: Findings,
    id_col: str,
    x_col: str,
    y_col: str,
    z_col: str | None,
    sheet: str | int,
    layer: str | None,
    encoding: str | None,
    header_row: int,
    header_rows: int,
    fill_merged_data: bool,
) -> tuple[list[_Point], CRS | None, Table]:
    """Read all source rows, including rows that cannot participate in a match."""
    suffix = path.suffix.lower()
    malformed: set[int] = set()
    coords = crs = None
    if suffix == ".dat":
        table, malformed = _dat(path, encoding, findings.warnings)
        id_col, x_col, y_col = "id", "E", "N"
    elif suffix == ".gpkg":
        table, coords, crs = _gpkg(path, layer, export=False, points_only=True)
    elif suffix in {".csv", ".xlsx"}:
        table = read_table(
            path,
            sheet,
            encoding,
            findings.warnings,
            header_row=header_row,
            header_rows=header_rows,
            fill_merged_data=fill_merged_data,
        )
        x_col, y_col = _coordinate_columns(table.header, x_col, y_col, suffix[1:].upper())
    else:
        raise ValueError("Expected a .csv, .xlsx, .dat or .gpkg file")
    axes = (x_col, y_col) if coords is None else ()
    table.validate(id_col, *axes, z_col)

    points = []
    for i, row in enumerate(table.records(), 1):
        identifier = text(row[id_col])
        if not identifier:
            findings.add(source, i, identifier, "missing_id", "Supply a point ID.", "warning")
        pair = (row[x_col], row[y_col]) if coords is None else coords[i - 1]
        x, y = map(number, pair or (None, None))
        if i in malformed:
            x = y = None
        if x is None or y is None:
            bad_col = None if i in malformed else (x_col if x is None else y_col)
            findings.add(
                source,
                i,
                identifier,
                "missing_or_invalid_coord",
                "Check DAT field count." if i in malformed else "Check finite XY values.",
                column=bad_col,
            )
        z = None
        if z_col is not None:
            z = number(row[z_col])
            if z is None:
                findings.add(
                    source,
                    i,
                    identifier,
                    "missing_or_invalid_elevation",
                    f"Check the elevation in {z_col}.",
                    "error" if text(row[z_col]) else "warning",
                )
        points.append(_Point(i, identifier, x, y, z))
    return points, crs, table


def _check_units(
    base_crs: CRS | None, new_crs: CRS | None, points: Iterator[_Point], warnings: list[str]
) -> None:
    if base_crs is None or new_crs is None:
        warnings.append(
            "Unknown CRS for one or both surveys. Verify that both use the same CRS and "
            "units. Deltas and tolerances use raw source units."
        )
    elif not base_crs.equals(new_crs, ignore_axis_order=True):
        raise ValueError(f"CRS mismatch: {base_crs} and {new_crs}. No reprojection is performed.")
    geographic = any(crs is not None and crs.is_geographic for crs in (base_crs, new_crs))
    if geographic or any(
        p.x is not None and p.y is not None and abs(p.x) <= 180 and abs(p.y) <= 90 for p in points
    ):
        warnings.append(
            "Geographic CRS or coordinates resembling degrees. xy_tolerance, dx, dy, "
            "d_planar and rmse_planar use raw coordinate units (degrees for geographic "
            "coordinates), not metres."
        )


def _duplicates(points: list[_Point], source: str, findings: Findings) -> set[str]:
    """Flag every occurrence on the side where the ID repeats."""
    counts = Counter(p.identifier for p in points if p.identifier)
    repeated = {key for key, count in counts.items() if count > 1}
    for p in points:
        if p.identifier in repeated:
            findings.add(
                source,
                p.row,
                p.identifier,
                f"duplicate_id_{source}",
                f"Resolve the repeated point ID in the {source} survey.",
            )
    return repeated


def _pairs(
    baseline: list[_Point], new: list[_Point], duplicates: set[str]
) -> Iterator[tuple[_Point | None, _Point | None]]:
    """Keep baseline order, then append unpaired new rows in their source order."""
    available = {p.identifier: p for p in new if p.identifier and p.identifier not in duplicates}
    for p in baseline:
        yield p, available.pop(p.identifier, None)
    for p in new:
        if not p.identifier or p.identifier in duplicates or p.identifier in available:
            yield None, p


def _deltas(a: _Point, b: _Point) -> tuple[float | None, float | None, float | None, float | None]:
    """Evaluate XY and Z independently, rejecting overflow before publishing a report."""
    dx = dy = planar = dz = None
    if a.x is not None and a.y is not None and b.x is not None and b.y is not None:
        dx, dy = b.x - a.x, b.y - a.y
        planar = math.hypot(dx, dy)
    if a.z is not None and b.z is not None:
        dz = b.z - a.z
    if any(d is not None and not math.isfinite(d) for d in (planar, dz)):
        raise ValueError(f"Difference exceeds the finite numeric range for ID {a.identifier!r}")
    return dx, dy, planar, dz


def _joined_flags(table: Table, issues: list[QcIssue]) -> list[QcIssue]:
    """Map findings to export rows without changing the original report locations."""
    locations = {}
    ambiguous = {}
    for index, (identifier, status, base_row, new_row, *_) in enumerate(table.rows, 1):
        if base_row is not None:
            locations["baseline", base_row] = index
        if new_row is not None:
            locations["new", new_row] = index
        if status == "duplicate_id":
            ambiguous[index] = identifier
    flags = []
    repeated = {}
    for issue in issues:
        row = locations[issue.source, issue.row_index]
        flags.append(issue.model_copy(update={"source": "joined", "row_index": row}))
        if issue.code.startswith("duplicate_id_"):
            repeated[issue.record_id] = issue
            ambiguous.pop(row)
    # A unique counterpart is also unmatchable. Show the other side's error in the export.
    for row, identifier in ambiguous.items():
        flags.append(repeated[identifier].model_copy(update={"source": "joined", "row_index": row}))
    return flags


def coord_compare(
    baseline_path: str | Path,
    new_path: str | Path,
    output_path: str | Path | None = None,
    *,
    id_col: str = "id",
    x_col: str = "lon",
    y_col: str = "lat",
    z_col: str | None = None,
    new_id_col: str | None = None,
    new_x_col: str | None = None,
    new_y_col: str | None = None,
    new_z_col: str | None = None,
    baseline_sheet_name: str | int = 0,
    new_sheet_name: str | int = 0,
    baseline_header_row: int = 1,
    baseline_header_rows: int = 1,
    new_header_row: int = 1,
    new_header_rows: int = 1,
    fill_merged_data: bool = False,
    baseline_layer: str | None = None,
    new_layer: str | None = None,
    source_encoding: str | None = None,
    xy_tolerance: float = 0.05,
    z_tolerance: float | None = 0.05,
    highlight: bool = False,
    overwrite: bool = False,
) -> CoordCompareReport:
    """Compute new minus baseline for unique IDs, with optional joined CSV/XLSX export.

    CSV and XLSX header positions and heights are independent for each survey.
    New columns inherit the baseline mappings unless overridden. CASS DAT has a
    fixed Z field. Other formats need an explicit elevation column to compare Z.
    Setting z_tolerance=None retains Z statistics without applying a threshold.
    """
    base_path, new_path = Path(baseline_path), Path(new_path)
    require_bool("highlight", highlight)
    validate_header_args(baseline_header_row, baseline_header_rows, suffix=base_path.suffix.lower())
    validate_header_args(new_header_row, new_header_rows, suffix=new_path.suffix.lower())
    target = export_target(output_path, overwrite, base_path, new_path)
    check_tolerance("xy_tolerance", xy_tolerance)
    if z_tolerance is not None:
        check_tolerance("z_tolerance", z_tolerance)
    base_format, new_format = base_path.suffix.lower()[1:], new_path.suffix.lower()[1:]
    base_z = "Z" if base_format == "dat" else z_col
    new_z = z_col if new_z_col is None else new_z_col
    if new_format == "dat":
        new_z = "Z"
    compare_z = base_z is not None and new_z is not None
    if not compare_z and new_z_col is not None:
        raise ValueError("Set z_col for the baseline when supplying new_z_col")

    findings = Findings()
    warn_unused_merge_flag(fill_merged_data, findings.warnings, base_path, new_path)
    baseline, base_crs, base_table = _read_points(
        base_path,
        "baseline",
        findings,
        id_col,
        x_col,
        y_col,
        base_z if compare_z else None,
        baseline_sheet_name,
        baseline_layer,
        source_encoding,
        baseline_header_row,
        baseline_header_rows,
        fill_merged_data,
    )
    new, new_crs, new_table = _read_points(
        new_path,
        "new",
        findings,
        id_col if new_id_col is None else new_id_col,
        x_col if new_x_col is None else new_x_col,
        y_col if new_y_col is None else new_y_col,
        new_z if compare_z else None,
        new_sheet_name,
        new_layer,
        source_encoding,
        new_header_row,
        new_header_rows,
        fill_merged_data,
    )
    _check_units(base_crs, new_crs, chain(baseline, new), findings.warnings)
    duplicates = _duplicates(baseline, "baseline", findings) | _duplicates(new, "new", findings)
    joined = Table(
        [
            "point_id",
            "compare_status",
            "baseline_row",
            "new_row",
            "base_x",
            "base_y",
            "base_z",
            "new_x",
            "new_y",
            "new_z",
            "dx",
            "dy",
            "d_planar",
            "dz",
        ],
        [],
    )
    matched = added = removed = exceeding = 0
    distances: list[float] = []
    heights: list[float] = []
    for a, b in _pairs(baseline, new, duplicates):
        point = a or b
        assert point is not None  # Each joined row has at least one source.
        identifier = point.identifier
        dx = dy = planar = dz = None
        if not identifier:
            status = "invalid"
        elif identifier in duplicates:
            status = "duplicate_id"
        elif a is None:
            status = "added"
            added += 1
            findings.add("new", point.row, identifier, "added_point", "New point ID.", "warning")
        elif b is None:
            status = "removed"
            removed += 1
            findings.add(
                "baseline",
                a.row,
                identifier,
                "removed_point",
                "Point ID absent from new survey.",
                "warning",
            )
        else:
            matched += 1
            dx, dy, planar, dz = _deltas(a, b)
            if planar is not None:
                distances.append(planar)
            if dz is not None:
                heights.append(abs(dz))
            xy_over = planar is not None and planar > xy_tolerance
            z_over = dz is not None and z_tolerance is not None and abs(dz) > z_tolerance
            if xy_over:
                findings.add(
                    "new",
                    b.row,
                    identifier,
                    "xy_exceeds_tolerance",
                    f"Planar difference {planar} exceeds {xy_tolerance}.",
                )
            if z_over:
                findings.add(
                    "new",
                    b.row,
                    identifier,
                    "z_exceeds_tolerance",
                    f"Elevation change {dz} exceeds ±{z_tolerance}.",
                )
            if xy_over or z_over:
                status = "exceeds_tolerance"
                exceeding += 1
            elif planar is None or (compare_z and dz is None):
                status = "invalid"
            else:
                status = "matched_ok"
        if target:
            joined.rows.append(
                (
                    identifier,
                    status,
                    a.row if a else None,
                    b.row if b else None,
                    a.x if a else None,
                    a.y if a else None,
                    a.z if a else None,
                    b.x if b else None,
                    b.y if b else None,
                    b.z if b else None,
                    dx,
                    dy,
                    planar,
                    dz,
                )
            )

    maximum = max(distances, default=None)
    rmse = maximum
    if maximum:
        # Scale before squaring to avoid overflow for large finite differences.
        rmse = maximum * math.sqrt(
            math.fsum((d / maximum) ** 2 for d in distances) / len(distances)
        )
    base_id_name = "id" if base_format == "dat" else id_col
    new_id_name = "id" if new_format == "dat" else (id_col if new_id_col is None else new_id_col)
    for issue in findings.issues:
        is_new = issue.source == "new"
        src_path = new_path if is_new else base_path
        src_fmt = new_format if is_new else base_format
        src_sheet = new_sheet_name if is_new else baseline_sheet_name
        src_table = new_table if is_new else base_table
        data_row = issue.row_index
        col_name = (
            issue.location.column
            if issue.location is not None and issue.location.column is not None
            else None
        )
        if col_name is None:
            if issue.code in {
                "missing_id",
                "duplicate_id",
                "duplicate_id_baseline",
                "duplicate_id_new",
                "added_point",
                "removed_point",
            }:
                col_name = new_id_name if is_new else base_id_name
            elif issue.code in {"missing_or_invalid_elevation", "z_exceeds_tolerance"}:
                col_name = new_z if is_new else base_z
            elif issue.code in {"missing_or_invalid_coord", "xy_exceeds_tolerance"}:
                col_name = (x_col if new_x_col is None else new_x_col) if is_new else x_col
        issue.location = IssueLocation(
            source_file=src_path.name,
            sheet=src_sheet if src_fmt == "xlsx" else (0 if src_fmt == "csv" else None),
            source_row=src_table.source_row_for(data_row) if data_row is not None else None,
            data_row=src_table.non_blank_row_for(data_row) if data_row is not None else None,
            column=col_name,
            record_id=issue.record_id,
        )
    if target:
        flags = _joined_flags(joined, findings.issues)
        write_flags(joined, flags, "joined", target, overwrite, highlight=highlight)
    return CoordCompareReport(
        baseline_path=str(base_path),
        new_path=str(new_path),
        output_path=str(target) if target else None,
        baseline_format=base_format,
        new_format=new_format,
        baseline_records=len(baseline),
        new_records=len(new),
        matched_count=matched,
        xy_compared_count=len(distances),
        z_compared_count=len(heights),
        added_count=added,
        removed_count=removed,
        exceeding_tolerance_count=exceeding,
        max_planar_diff=maximum,
        rmse_planar=rmse,
        max_z_diff=max(heights, default=None),
        **findings.summary(),
    )
