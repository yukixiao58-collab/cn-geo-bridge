"""Preflight-gated XY transformations and atomic, same-format exports."""

import csv
import math
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import numpy as np
import openpyxl
from pyproj import CRS
from shapely import transform

from ..models import ReprojectCoordsResult, ReprojectFileReport
from ..parsers._gpkg import _read_gpkg
from ..parsers._output import check_target, staged_output
from ..parsers._qc import _worksheet, validate_header_args
from ..parsers.inspect import _layer_names
from .crs import (
    _csv_table,
    _representatives,
    _reproject_batch,
    _xlsx_table,
    get_cached_transformer,
)


def reproject_pairs(
    coords: Sequence[tuple[float, float]],
    *,
    source_crs: str,
    target_crs: str,
    crs_justification: str | None = None,
    source_hint: str | None = None,
    layer_crs: CRS | None = None,
) -> ReprojectCoordsResult:
    """Validate and measure the maximum Euclidean error after inverse transformation."""
    transformed, check = _reproject_batch(
        coords,
        source_crs=source_crs,
        layer_crs=layer_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
    )
    inverse = get_cached_transformer(target_crs, source_crs)
    maximum = 0.0
    for original, xy in zip(coords, transformed, strict=True):
        restored = inverse.transform(*xy, errcheck=True)
        error = math.dist(original, restored)
        if not math.isfinite(error) or not all(map(math.isfinite, xy)):
            raise ValueError("Non-finite reprojection or round-trip residual")
        maximum = max(maximum, error)

    units = CRS.from_user_input(source_crs).axis_info[0].unit_name
    threshold = 1e-6 if units == "degree" else 1e-3
    notes = list(check.warnings)
    if maximum > threshold:
        notes.append(f"Maximum round-trip error {maximum:g} exceeds {threshold:g} {units}.")
    return ReprojectCoordsResult(
        source_crs=source_crs,
        target_crs=target_crs,
        source_units=units,
        target_units=CRS.from_user_input(target_crs).axis_info[0].unit_name,
        total_records=len(coords),
        transformed_coords=transformed,
        max_roundtrip_error=maximum,
        preflight=check,
        warnings=notes,
    )


def _validate_output_columns(header: Sequence[object], x: str, y: str) -> None:
    if not x.strip() or not y.strip() or x == y:
        raise ValueError("Output columns must be nonblank and distinct")
    if x in header or y in header:
        raise ValueError("Output column already exists in the source header")


def _write_excel(
    data: bytes,
    sheet_name: str | int,
    target: Path,
    overwrite: bool,
    x: str,
    y: str,
    pairs: list[tuple[float, float]],
    header_row: int,
    header_rows: int,
) -> None:
    """Append to an in-memory copy, retaining formulas and other worksheets."""
    book = openpyxl.load_workbook(BytesIO(data))
    try:
        sheet = book[_worksheet(book, sheet_name)]
        start = sheet.max_column + 1
        if start + 1 > 16384:
            raise ValueError("Insufficient free XLSX columns")
        for index, label in enumerate((x, y), start):
            cell = sheet.cell(header_row, index, label)
            cell.data_type = "s"
        for number, (east, north) in enumerate(pairs, header_row + header_rows):
            sheet.cell(number, start, east)
            sheet.cell(number, start + 1, north)
        with staged_output(target, overwrite) as staged:
            book.save(staged)
    finally:
        book.close()


def _transform_layer(frame: gpd.GeoDataFrame, source_crs: str, target_crs: str) -> gpd.GeoDataFrame:
    """Transform every vertex in XY order, retaining any original height."""
    transformer = get_cached_transformer(source_crs, target_crs)

    def project(vertices: np.ndarray) -> np.ndarray:
        xy = vertices.copy()
        xy[:, 0], xy[:, 1] = transformer.transform(
            vertices[:, 0].tolist(), vertices[:, 1].tolist(), errcheck=True
        )
        if not np.isfinite(xy[:, :2]).all():
            raise ValueError("Non-finite projected geometry")
        return xy

    geometries = [
        transform(geometry, project, include_z=geometry.has_z) for geometry in frame.geometry
    ]
    return frame.set_geometry(geometries, crs=target_crs)


def reproject_coords_file(
    input_path: str | Path,
    output_path: str | Path,
    *,
    source_crs: str,
    target_crs: str,
    crs_justification: str | None = None,
    x_col: str = "lon",
    y_col: str = "lat",
    out_x_col: str = "x_reproj",
    out_y_col: str = "y_reproj",
    sheet_name: str | int = 0,
    layer: str | None = None,
    source_hint: str | None = None,
    overwrite: bool = False,
    header_row: int = 1,
    header_rows: int = 1,
) -> ReprojectFileReport:
    """Reproject one table or spatial layer only after all checks succeed."""
    source, target = Path(input_path), Path(output_path)
    suffix = source.suffix.lower()
    validate_header_args(header_row, header_rows, suffix=suffix)
    if suffix not in {".csv", ".xlsx", ".gpkg"} or suffix != target.suffix.lower():
        raise ValueError("Expected matching input and output suffixes (.csv, .xlsx or .gpkg)")
    check_target(target, overwrite, source)

    layer_crs = None
    if suffix == ".csv":
        header, rows, coords = _csv_table(source, x_col, y_col, header_row, header_rows)
        _validate_output_columns(header, out_x_col, out_y_col)
    elif suffix == ".xlsx":
        data = source.read_bytes()
        header, coords = _xlsx_table(
            BytesIO(data), x_col, y_col, sheet_name, header_row, header_rows
        )
        _validate_output_columns(header, out_x_col, out_y_col)
    else:
        _, layer = _layer_names(source, layer)
        frame, options = _read_gpkg(source, layer)
        if not isinstance(frame, gpd.GeoDataFrame):
            raise ValueError("Expected a spatial GeoPackage layer")
        layer_crs = frame.crs
        coords = _representatives(frame)
        if len(coords) != len(frame):
            raise ValueError("Cannot reproject null or empty geometries")

    result = reproject_pairs(
        coords,
        source_crs=source_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
        layer_crs=layer_crs,
    )
    report = ReprojectFileReport(
        **result.model_dump(exclude={"transformed_coords"}),
        input_path=str(source),
        output_path=str(target),
        file_format=suffix[1:],
        transformed_records=len(coords),
        out_x_col=None if suffix == ".gpkg" else out_x_col,
        out_y_col=None if suffix == ".gpkg" else out_y_col,
    )
    pairs = result.transformed_coords
    if suffix == ".csv":
        with staged_output(target, overwrite) as staged:
            with staged.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow([*header, out_x_col, out_y_col])
                for row, xy in zip(rows, pairs, strict=True):
                    writer.writerow([*row, *xy])
    elif suffix == ".xlsx":
        _write_excel(
            data,
            sheet_name,
            target,
            overwrite,
            out_x_col,
            out_y_col,
            pairs,
            header_row,
            header_rows,
        )
    else:
        projected = _transform_layer(frame, source_crs, target_crs)
        if options["FID"]:
            projected[options["FID"]] = projected.index
        with staged_output(target, overwrite) as staged:
            projected.to_file(
                staged,
                layer=layer,
                driver="GPKG",
                engine="pyogrio",
                index=False,
                layer_options=options,
            )
    return report
