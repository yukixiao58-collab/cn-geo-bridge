"""Inspect coordinate patterns before any explicit, always-XY transformation."""

import csv
import math
import re
from collections.abc import Sequence
from contextlib import ExitStack, closing
from functools import lru_cache
from io import BytesIO, StringIO
from pathlib import Path

import geopandas as gpd
import openpyxl
from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError

from ..models import CrsPreflightReport
from ..parsers._qc import (
    _csv_header,
    _merged_table,
    _worksheet,
    validate_header_args,
    worksheet_rows,
)
from ..parsers.cass import read_cass_dat

_WEB_MAPS = (
    "gcj",
    "bd09",
    "bd-09",
    "gaode",
    "amap",
    "baidu",
    "tencent",
    "高德",
    "百度",
    "腾讯",
    "火星",
)
_LEGACY = re.compile(r"(?:beijing|北京|bj)(?:19)?54|(?:xian|西安|xa)(?:19)?80")


@lru_cache(maxsize=64)
def get_cached_transformer(source_crs: str, target_crs: str) -> Transformer:
    """Reuse one transformer per CRS pair in longitude/easting first order."""
    return Transformer.from_crs(source_crs, target_crs, always_xy=True)


def _legacy_code(code: int | None) -> bool:
    return code is not None and (
        code in (4214, 4610)
        or 2401 <= code <= 2442
        or 21413 <= code <= 21483
        or 2327 <= code <= 2390
    )


def _legacy_text(text: str) -> bool:
    compact = re.sub(r"[\s'’_-]", "", text.casefold())
    if _LEGACY.search(compact):
        return True
    return any(
        _legacy_code(int(code))
        for code in re.findall(r"(?i)(?:epsg\s*[:=]?\s*|^\s*)(\d{4,5})\b", text)
    )


def _inspect_crs(value: str | None, field: str, report: CrsPreflightReport) -> CRS | None:
    """Check both user labels and resolved CRS metadata, including aliases."""
    if not value or not value.strip():
        if field != "source_hint":
            report.blocking_issues.append(f"{field} is required before reprojection")
        return None
    value = value.strip()
    if _legacy_text(value):
        report.legacy_datum_out_of_scope = True
    try:
        crs = CRS.from_user_input(value)
    except CRSError:
        if field != "source_hint":
            report.blocking_issues.append(f"Invalid {field}: {value}")
        return None
    datum_name = crs.datum.name if crs.datum else ""
    if _legacy_code(crs.to_epsg()) or _legacy_text(crs.name) or _legacy_text(datum_name):
        report.legacy_datum_out_of_scope = True
    return crs


def _kind(x: float, y: float) -> str:
    if abs(x) <= 180 and abs(y) <= 90:
        return "geographic_degrees"
    if 0 <= y <= 6_500_000:
        zone = int(x // 1_000_000)
        if (13 <= zone <= 23 or 25 <= zone <= 45) and 100_000 <= x % 1_000_000 <= 900_000:
            return "projected_8digit_zone"
        if 100_000 <= x <= 900_000:
            return "projected_6digit_no_zone"
    if abs(x) <= 180 and abs(y) <= 180:
        return "mixed_or_unknown"
    return "projected_other"


def _swapped_geographic(x: float, y: float) -> bool:
    return 3 <= x <= 54 and 73 <= y <= 136


def _swapped_projected(x: float, y: float) -> bool:
    return _kind(x, y) == "projected_other" and _kind(y, x) in {
        "projected_8digit_zone",
        "projected_6digit_no_zone",
    }


def _check_declared(crs: CRS, report: CrsPreflightReport) -> None:
    kind = report.coordinate_kind
    issues = report.blocking_issues
    if crs.is_geographic and kind.startswith("projected"):
        issues.append("Geographic declared_crs conflicts with projected coordinates")
    if not crs.is_projected:
        return
    if kind == "geographic_degrees":
        issues.append("Projected declared_crs conflicts with geographic coordinates")
        return
    operation = crs.coordinate_operation
    if operation is None:
        return
    easting = next((p.value for p in operation.params if p.name == "False easting"), None)
    if easting is None:
        return
    if kind == "projected_8digit_zone":
        zone = int(easting // 1_000_000)
        if easting < 1_000_000:
            issues.append("Zone prefix mismatch: declared_crs expects unprefixed Eastings")
        elif report.detected_zone_numbers != [zone]:
            issues.append(
                f"Wrong zone: declared_crs zone {zone}, detected {report.detected_zone_numbers}"
            )
    elif kind == "projected_6digit_no_zone" and easting >= 1_000_000:
        issues.append("Missing zone prefix: declared_crs expects prefixed Eastings")


def crs_preflight_check(
    coords: Sequence[tuple[float, float]],
    *,
    declared_crs: str | None = None,
    target_crs: str | None = None,
    crs_justification: str | None = None,
    source_hint: str | None = None,
) -> CrsPreflightReport:
    """Classify input patterns and report every missing or conflicting prerequisite."""
    if len(coords) == 0:
        raise ValueError("At least one coordinate pair is required")
    try:
        for x, y in coords:
            if (
                isinstance(x, bool)
                or isinstance(y, bool)
                or not (math.isfinite(x) and math.isfinite(y))
            ):
                raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Expected finite numeric (x, y) pairs") from exc

    # Resolve metadata before interpreting digit counts as Chinese zone prefixes.
    try:
        source = CRS.from_user_input(declared_crs.strip()) if declared_crs else None
    except CRSError:
        source = None
    operation = source.coordinate_operation if source else None
    web_mercator = bool(source and source.to_epsg() == 3857)
    other_projection = bool(
        source
        and source.is_projected
        and operation
        and operation.method_name != "Transverse Mercator"
    )
    xs, ys = zip(*coords, strict=True)
    kinds = {_kind(x, y) for x, y in coords}
    kind = next(iter(kinds)) if len(kinds) == 1 else "mixed_or_unknown"
    if other_projection and all(k.startswith("projected") for k in kinds):
        kind = "projected_other"
    prefixed = kind == "projected_8digit_zone"
    geographic = kind == "geographic_degrees"
    china = geographic and any(73 <= x <= 136 and 3 <= y <= 54 for x, y in coords)
    web_map = any(token in (source_hint or "").casefold() for token in _WEB_MAPS)
    report = CrsPreflightReport(
        sample_count=len(coords),
        x_range=(min(xs), max(xs)),
        y_range=(min(ys), max(ys)),
        coordinate_kind=kind,
        has_zone_prefix=prefixed,
        in_china_bounds=china or prefixed or kind == "projected_6digit_no_zone",
        gcj02_bd09_risk=china or web_map,
        legacy_datum_out_of_scope=False,
        requires_explicit_justification=not bool(crs_justification and crs_justification.strip()),
        ready_for_reprojection=False,
    )
    if china:
        report.suggested_epsg_candidates.append("EPSG:4490")
    if any(_swapped_geographic(x, y) for x, y in coords):
        report.warnings.append("Possibly swapped latitude/longitude. Check (lon, lat) order.")
    if report.gcj02_bd09_risk:
        report.warnings.append("GCJ-02 / BD-09 may have a ~100m–700m offset from CGCS2000/WGS84.")
    if not other_projection and any(_swapped_projected(x, y) for x, y in coords):
        report.warnings.append("Possibly swapped projected axes. Check (E, N) order.")
    if prefixed:
        zones = sorted({int(x // 1_000_000) for x in xs})
        report.detected_zone_numbers = zones
        report.suggested_epsg_candidates = [
            f"EPSG:{(4488 if zone >= 25 else 4478) + zone}" for zone in zones
        ]
        if len(zones) > 1:
            report.warnings.append("Coordinates span multiple Gauss-Kruger zones.")
    elif kind == "projected_6digit_no_zone":
        report.warnings.append(
            "6-digit Easting has no zone prefix. Confirm the central meridian and zone EPSG "
            "from project metadata (e.g. CGCS2000 3-degree CM EPSG:4534–EPSG:4554)."
        )
    elif kind == "projected_other" and web_mercator:
        area = CRS.from_epsg(3857).area_of_use
        bounds = get_cached_transformer("EPSG:4326", "EPSG:3857").transform_bounds(*area.bounds)
        west, south, east, north = bounds
        if any(not (west <= x <= east and south <= y <= north) for x, y in coords):
            report.blocking_issues.append("Outside Web Mercator bounds")
    elif kind == "projected_other":
        report.blocking_issues.append("Unrecognized projected coordinates. Verify axes and units.")
        report.warnings.append("Unrecognized projected pattern. Confirm units and projection.")
    elif kind == "mixed_or_unknown":
        report.warnings.append("Mixed or unknown coordinate patterns. Verify axes and units.")
        report.blocking_issues.append("Resolve mixed or unknown coordinates before reprojection")

    declared = _inspect_crs(declared_crs, "declared_crs", report)
    target = _inspect_crs(target_crs, "target_crs", report)
    for label, crs in (("declared_crs", declared), ("target_crs", target)):
        if crs and (not (crs.is_geographic or crs.is_projected) or len(crs.axis_info) != 2):
            report.blocking_issues.append(f"{label} must be a 2D geographic or projected CRS")
    _inspect_crs(source_hint, "source_hint", report)
    if report.legacy_datum_out_of_scope:
        report.blocking_issues.append(
            "Beijing54/Xi'an80 7-parameter transforms are out of scope in MVP"
        )
    if declared is not None:
        _check_declared(declared, report)
    if report.requires_explicit_justification:
        report.blocking_issues.append("Explicit CRS justification is required before reprojection")
    report.ready_for_reprojection = not report.blocking_issues
    return report


def _coordinate_columns(
    fields: Sequence[object], x_col: str, y_col: str, kind: str
) -> tuple[str, str]:
    """Prefer the requested pair, falling back only for default lon/lat headers."""
    missing_defaults = (x_col, y_col) == ("lon", "lat") and not {"lon", "lat"}.issubset(fields)
    if missing_defaults and {"E", "N"}.issubset(fields):
        x_col, y_col = "E", "N"
    if x_col == y_col or fields.count(x_col) != 1 or fields.count(y_col) != 1:
        raise ValueError(f"Expected distinct, unique {kind} columns {x_col}, {y_col}")
    return x_col, y_col


def _csv_table(
    path: Path, x_col: str, y_col: str, header_row: int = 1, header_rows: int = 1
) -> tuple[list[str], list[list[str]], list[tuple[float, float]]]:
    """Parse by position to retain all attributes, including repeated non-axis names."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030")
    reader = csv.reader(StringIO(text, newline=""), strict=True)
    header = _csv_header(reader, header_row, header_rows)
    x_col, y_col = _coordinate_columns(header, x_col, y_col, "CSV")
    x_index, y_index = header.index(x_col), header.index(y_col)
    rows, coords = [], []
    for row in reader:
        if len(row) != len(header):
            raise ValueError(f"Wrong field count at CSV line {reader.line_num}")
        try:
            coords.append((float(row[x_index]), float(row[y_index])))
        except ValueError as exc:
            raise ValueError(f"Invalid coordinates at CSV line {reader.line_num}") from exc
        rows.append(row)
    return header, rows, coords


def _xlsx_table(
    path: Path | BytesIO,
    x_col: str,
    y_col: str,
    sheet_name: str | int,
    header_row: int = 1,
    header_rows: int = 1,
) -> tuple[Sequence[object], list[tuple[float, float]]]:
    """Read the mapped header and finite pairs, including cached formula results only."""
    default_header = (header_row, header_rows) == (1, 1)
    wb = openpyxl.load_workbook(path, read_only=default_header, data_only=True)
    try:
        sheet = wb[_worksheet(wb, sheet_name)]
        coords = []
        with ExitStack() as stack:
            if default_header:
                rows = stack.enter_context(closing(worksheet_rows(sheet)))
                header = next(rows, ())
            else:
                table = _merged_table(sheet, header_row, header_rows)
                header, rows = table.header, table.rows
            x_col, y_col = _coordinate_columns(header, x_col, y_col, "XLSX")
            x_index, y_index = header.index(x_col), header.index(y_col)
            for number, row in enumerate(rows, start=header_row + header_rows):
                try:
                    x, y = row[x_index], row[y_index]
                    if isinstance(x, bool) or isinstance(y, bool):
                        raise ValueError
                    pair = float(x), float(y)
                    if not all(map(math.isfinite, pair)):
                        raise ValueError
                except (IndexError, TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(
                        f"Invalid coordinates at XLSX row {number}: "
                        f"expected finite numbers in {x_col}, {y_col}"
                    ) from exc
                coords.append(pair)
        return header, coords
    finally:
        wb.close()


def _representatives(frame: gpd.GeoDataFrame) -> list[tuple[float, float]]:
    """Sample one XY pair per nonempty feature for preflight and round trips."""
    coords = []
    for geometry in frame.geometry:
        if geometry is None or geometry.is_empty:
            continue
        point = geometry if geometry.geom_type == "Point" else geometry.representative_point()
        coords.append((point.x, point.y))
    return coords


def _check_layer_crs(
    report: CrsPreflightReport, layer_crs: CRS | None, declared_crs: str | None
) -> None:
    """Block an explicit declaration that conflicts with embedded metadata."""
    if layer_crs is not None and declared_crs:
        try:
            matches = layer_crs.equals(
                CRS.from_user_input(declared_crs.strip()), ignore_axis_order=True
            )
        except CRSError:
            matches = False
        if not matches:
            report.blocking_issues.append(
                f"File CRS {layer_crs.to_string()} conflicts with declared_crs {declared_crs}"
            )
            report.ready_for_reprojection = False


def crs_preflight_check_file(
    input_path: str | Path,
    *,
    x_col: str = "lon",
    y_col: str = "lat",
    sheet_name: str | int = 0,
    declared_crs: str | None = None,
    target_crs: str | None = None,
    crs_justification: str | None = None,
    source_hint: str | None = None,
    header_row: int = 1,
    header_rows: int = 1,
) -> CrsPreflightReport:
    """Inspect a survey table or one representative point per nonempty geometry."""
    path = Path(input_path)
    layer_crs = None
    suffix = path.suffix.lower()
    validate_header_args(header_row, header_rows, suffix=suffix)
    if suffix == ".csv":
        _, _, coords = _csv_table(path, x_col, y_col, header_row, header_rows)
    elif suffix == ".xlsx":
        _, coords = _xlsx_table(path, x_col, y_col, sheet_name, header_row, header_rows)
    elif suffix == ".dat":
        points, errors = read_cass_dat(path)
        if errors:
            raise ValueError(errors[0].error)
        coords = [(p.easting, p.northing) for p in points]
    elif suffix in (".gpkg", ".shp"):
        frame = gpd.read_file(path)
        layer_crs = frame.crs
        if declared_crs is None and frame.crs is not None:
            declared_crs = frame.crs.to_string()
        coords = _representatives(frame)
    else:
        raise ValueError("Expected a .csv, .xlsx, .dat, .gpkg or .shp file")
    report = crs_preflight_check(
        coords,
        declared_crs=declared_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
    )

    _check_layer_crs(report, layer_crs, declared_crs)
    return report


def reproject_coords(
    coords: Sequence[tuple[float, float]],
    *,
    source_crs: str,
    target_crs: str,
    crs_justification: str | None = None,
    source_hint: str | None = None,
) -> tuple[list[tuple[float, float]], CrsPreflightReport]:
    """Transform a validated batch without changing the original coordinates."""
    return _reproject_batch(
        coords,
        source_crs=source_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
        layer_crs=None,
    )


def _reproject_batch(
    coords: Sequence[tuple[float, float]],
    *,
    source_crs: str,
    target_crs: str,
    crs_justification: str | None,
    source_hint: str | None,
    layer_crs: CRS | None,
) -> tuple[list[tuple[float, float]], CrsPreflightReport]:
    """Share the forward transform and all preflight gates, including vector metadata."""
    report = crs_preflight_check(
        coords,
        declared_crs=source_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
    )
    _check_layer_crs(report, layer_crs, source_crs)
    if not report.ready_for_reprojection:
        raise ValueError("; ".join(report.blocking_issues))
    transformer = get_cached_transformer(source_crs, target_crs)
    return [transformer.transform(x, y, errcheck=True) for x, y in coords], report
