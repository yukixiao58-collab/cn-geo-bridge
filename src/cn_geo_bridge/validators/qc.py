"""Deterministic point checks in the original coordinate units."""

import math
from pathlib import Path

import geopandas as gpd
import pandas as pd
from pyproj import CRS

from ..models import IssueLocation, SurveyPointQcReport
from ..parsers._gpkg import _read_gpkg
from ..parsers._qc import (
    Findings,
    Table,
    check_tolerance,
    export_target,
    number,
    read_table,
    read_text,
    require_bool,
    text,
    validate_header_args,
    warn_unused_merge_flag,
    write_flags,
)
from ..parsers.inspect import _layer_names
from ._neighbors import Point, different_ids
from .crs import _coordinate_columns, _swapped_geographic, _swapped_projected


def _dat(path: Path, encoding: str | None, warnings: list[str]) -> tuple[Table, set[int]]:
    """Keep malformed rows and any surplus fields for the flagged table."""
    rows = []
    source_rows = []
    for line_no, line in enumerate(read_text(path, encoding, warnings).splitlines(), 1):
        if line.strip():
            rows.append(tuple(line.split(",")))
            source_rows.append(line_no)
    malformed = {i for i, row in enumerate(rows, 1) if len(row) != 5}
    width = max(5, max(map(len, rows), default=0))
    header = ["id", "code", "E", "N", "Z"] + [f"extra_{i + 1}" for i in range(width - 5)]
    return (
        Table(header, [row + (None,) * (width - len(row)) for row in rows], source_rows),
        malformed,
    )


def _gpkg(
    path: Path, layer: str | None, export: bool, *, points_only: bool = False
) -> tuple[Table, list[tuple[float, float] | None], CRS | None]:
    """Read attributes, feature keys and geometry without editing the layer."""
    _, selected = _layer_names(path, layer)
    frame, options = _read_gpkg(path, selected)
    if not isinstance(frame, gpd.GeoDataFrame):
        raise ValueError("Expected a spatial GeoPackage layer")
    if points_only and (frame.geom_type.dropna() != "Point").any():
        raise ValueError(f"GeoPackage layer {selected!r} must contain only Point geometries")
    attributes = frame.drop(columns=frame.geometry.name)
    header = [options["FID"], *attributes.columns, options["GEOMETRY_NAME"]]
    rows, coords = [], []
    for (fid, *values), geom in zip(
        attributes.itertuples(index=True, name=None), frame.geometry, strict=True
    ):
        attrs = []
        for value in values:
            if pd.isna(value):
                value = None
            elif hasattr(value, "item"):
                value = value.item()  # Convert nullable integer scalars without float rounding.
            elif isinstance(value, pd.Timestamp):
                value = value.isoformat()
            elif isinstance(value, bytes):
                value = value.hex()
            attrs.append(value)
        rows.append((fid, *attrs, geom.wkt if export and geom is not None else None))
        if geom is None or geom.is_empty:
            coords.append(None)
        else:
            point = geom if geom.geom_type == "Point" else geom.representative_point()
            coords.append(None if point.is_empty else (point.x, point.y))
    return Table(header, rows), coords, frame.crs


def _outside(value: float, low: float | None, high: float | None) -> bool:
    return (low is not None and value < low) or (high is not None and value > high)


def survey_point_qc(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    id_col: str = "id",
    x_col: str = "lon",
    y_col: str = "lat",
    z_col: str | None = None,
    sheet_name: str | int = 0,
    header_row: int = 1,
    header_rows: int = 1,
    fill_merged_data: bool = False,
    layer: str | None = None,
    source_encoding: str | None = None,
    coord_tolerance: float = 1e-6,
    min_x: float | None = None,
    max_x: float | None = None,
    min_y: float | None = None,
    max_y: float | None = None,
    min_z: float | None = None,
    max_z: float | None = None,
    highlight: bool = False,
    overwrite: bool = False,
) -> SurveyPointQcReport:
    """Check identifiers, XY patterns and optional heights without transforming points.

    For CSV and XLSX, map columns by their combined header labels. Issue
    indices start at one for the first data record after the header band.
    """
    path = Path(input_path)
    require_bool("highlight", highlight)
    validate_header_args(header_row, header_rows, suffix=path.suffix.lower())
    target = export_target(output_path, overwrite, path)
    check_tolerance("coord_tolerance", coord_tolerance)
    for axis, low, high in (("x", min_x, max_x), ("y", min_y, max_y), ("z", min_z, max_z)):
        if any(v is not None and not math.isfinite(v) for v in (low, high)):
            raise ValueError(f"Expected finite {axis} bounds")
        if low is not None and high is not None and low > high:
            raise ValueError(f"min_{axis} must be <= max_{axis}")
    findings = Findings()
    warn_unused_merge_flag(fill_merged_data, findings.warnings, path)
    fmt = path.suffix.lower()[1:]
    malformed: set[int] = set()
    coords = None
    if fmt == "dat":
        table, malformed = _dat(path, source_encoding, findings.warnings)
        id_col, x_col, y_col, z_col = "id", "E", "N", "Z"
    elif fmt == "gpkg":
        table, coords, _ = _gpkg(path, layer, target is not None)
    elif fmt in {"csv", "xlsx"}:
        table = read_table(
            path,
            sheet_name,
            source_encoding,
            findings.warnings,
            header_row=header_row,
            header_rows=header_rows,
            fill_merged_data=fill_merged_data,
        )
        x_col, y_col = _coordinate_columns(table.header, x_col, y_col, fmt.upper())
    else:
        raise ValueError("Expected a .csv, .xlsx, .dat or .gpkg file")
    id_field = None if id_col == "id" and id_col not in table.header else id_col
    axes = () if coords is not None else (x_col, y_col)
    table.validate(id_field, *axes, z_col)
    if z_col is None and (min_z is not None or max_z is not None):
        raise ValueError("Set z_col to check elevation bounds")

    first: dict[str, tuple[Point, float | None]] = {}
    points = []
    for i, row in enumerate(table.records(), 1):
        identifier = text(row.get(id_col))
        if not identifier:
            findings.add("survey", i, identifier, "missing_id", "Supply a point ID.", "warning")
        z = None
        if z_col is not None:
            z = number(row[z_col])
            if z is None:
                findings.add(
                    "survey",
                    i,
                    identifier,
                    "missing_or_invalid_elevation",
                    f"Check the elevation in {z_col}.",
                    "error" if text(row[z_col]) else "warning",
                )
            elif _outside(z, min_z, max_z):
                findings.add(
                    "survey",
                    i,
                    identifier,
                    "out_of_bounds_z",
                    f"Elevation {z} is outside the supplied range.",
                )
        pair = (row[x_col], row[y_col]) if coords is None else coords[i - 1]
        x, y = map(number, pair or (None, None))
        if x is None or y is None or i in malformed:
            bad_col = None if i in malformed else (x_col if x is None else y_col)
            findings.add(
                "survey",
                i,
                identifier,
                "missing_or_invalid_coord",
                "Check DAT field count." if i in malformed else "Check finite XY values.",
                column=bad_col,
            )
            continue
        if x == y == 0:
            findings.add("survey", i, identifier, "zero_coord", "Verify the origin (0, 0).")
        if _swapped_geographic(x, y) or _swapped_projected(x, y):
            findings.add(
                "survey",
                i,
                identifier,
                "suspected_axis_swap",
                "Verify longitude/Easting first, latitude/Northing second.",
                "warning",
            )
        if _outside(x, min_x, max_x) or _outside(y, min_y, max_y):
            findings.add(
                "survey",
                i,
                identifier,
                "out_of_bounds_xy",
                f"Check ({x}, {y}) against the supplied bounds.",
            )
        if not identifier:
            continue
        point = Point(i, identifier, x, y)
        points.append(point)
        if identifier not in first:
            first[identifier] = point, z
            continue
        original, height = first[identifier]
        if point.distance(original) > coord_tolerance:
            findings.add(
                "survey",
                i,
                identifier,
                "duplicate_id_conflict",
                f"XY conflicts with row {original.row}. Verify the point ID.",
            )
        elif height is None or z is None or height == z:
            findings.add(
                "survey",
                i,
                identifier,
                "duplicate_id_exact",
                f"Check for a repeated point from row {original.row}.",
                "warning",
            )

    matches = different_ids(points, coord_tolerance)
    for point in points:
        if point.row in matches:
            findings.add(
                "survey",
                point.row,
                point.identifier,
                "same_coord_different_id",
                f"Check the different ID near this XY in row {matches[point.row]}.",
                "warning",
            )
    col_map = {
        "missing_id": id_col,
        "duplicate_id_conflict": id_col,
        "duplicate_id_exact": id_col,
        "same_coord_different_id": id_col,
        "missing_or_invalid_elevation": z_col,
        "out_of_bounds_z": z_col,
        "missing_or_invalid_coord": x_col,
        "zero_coord": x_col,
        "out_of_bounds_xy": x_col,
        "suspected_swapped_axes": x_col,
    }
    for issue in findings.issues:
        raw_row = issue.row_index
        col_name = (
            issue.location.column
            if issue.location is not None and issue.location.column is not None
            else col_map.get(issue.code)
        )
        issue.location = IssueLocation(
            source_file=path.name,
            sheet=sheet_name if fmt == "xlsx" else (0 if fmt == "csv" else None),
            source_row=table.source_row_for(raw_row) if raw_row is not None else None,
            data_row=table.non_blank_row_for(raw_row) if raw_row is not None else None,
            column=col_name,
            record_id=issue.record_id,
        )
    findings.issues.sort(key=lambda issue: issue.row_index or 0)
    invalid = {issue.row_index for issue in findings.issues if issue.severity == "error"}
    if target:
        write_flags(table, findings.issues, "survey", target, overwrite, highlight=highlight)
    return SurveyPointQcReport(
        input_path=str(path),
        output_path=str(target) if target else None,
        file_format=fmt,
        total_records=len(table.rows),
        valid_records=len(table.rows) - len(invalid),
        **findings.summary(),
    )
