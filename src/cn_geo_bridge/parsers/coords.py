"""Deterministic coordinate conversion and UTF-8 CSV cleaning."""

import csv
import re
from fractions import Fraction
from pathlib import Path
from typing import Literal

from ..models import CoordParseResult, CsvCleanReport, CsvCleanRow

_LABELS = {"东经": "E", "西经": "W", "北纬": "N", "南纬": "S"}
_SYMBOLS = str.maketrans(
    "０１２３４５６７８９．－＋＇＂　′″‘’“”º˚度分秒",
    "0123456789.-+'\" '\"''\"\"°°°'\"",
)
_COORD = re.compile(
    r"""(?P<prefix>[EWNS])?\s*(?P<sign>[+-]?)\s*
    (?:
        (?P<deg>[0-9]+)\s*°\s*
        (?:
            (?P<min>[0-9]+)\s*'\s*(?P<sec>[0-9]+(?:\.[0-9]+)?)\s*"
          | (?P<dm>[0-9]+(?:\.[0-9]+)?)\s*'
        )
      | (?P<dd>[0-9]+(?:\.[0-9]+)?)\s*°?
    )
    \s*(?P<suffix>[EWNS])?""",
    re.VERBOSE,
)
_OUTPUT_COLUMNS = ["lon_dd", "lat_dd", "parse_status", "parse_error"]


def clean_dirty_coords(raw: str) -> CoordParseResult:
    """Convert one DD, DM or DMS coordinate to signed decimal degrees."""
    return _parse_coord(raw, None)


def _parse_coord(raw: str, axis: Literal["lon", "lat"] | None) -> CoordParseResult:
    """Apply optional CSV axis constraints before rounding."""
    def fail(message: str) -> CoordParseResult:
        return CoordParseResult(
            raw=raw, decimal_degrees=None, format_detected="unparseable",
            success=False, error=message,
        )

    value = raw.translate(_SYMBOLS).strip().upper()
    if not value:
        return fail("Empty coordinate")
    for label, direction in _LABELS.items():
        value = value.replace(label, direction)
    match = _COORD.fullmatch(value)
    if not match:
        return fail("Expected a DD, DM or DMS coordinate")
    if match["prefix"] and match["suffix"]:
        return fail("Specify only one hemisphere")
    hemisphere = match["prefix"] or match["suffix"]
    if hemisphere and match["sign"] == "-":
        return fail("A minus sign cannot be combined with a hemisphere")
    if axis == "lon" and hemisphere in ("N", "S"):
        return fail("Longitude cannot use N or S")
    if axis == "lat" and hemisphere in ("E", "W"):
        return fail("Latitude cannot use E or W")

    try:
        degrees = Fraction(match["dd"] or match["deg"])
        minutes = Fraction(match["min"] or match["dm"] or "0")
        seconds = Fraction(match["sec"] or "0")
    except ValueError:
        return fail("Coordinate number is too long")
    if minutes >= 60:
        return fail("Minutes must be below 60")
    if seconds >= 60:
        return fail("Seconds must be below 60")

    magnitude = degrees + minutes / 60 + seconds / 3600
    limit = 90 if axis == "lat" or hemisphere in ("N", "S") else 180
    if magnitude > limit:
        return fail(f"Coordinate magnitude exceeds {limit} degrees")
    if match["sign"] == "-" or hemisphere in ("W", "S"):
        magnitude = -magnitude
    return CoordParseResult(
        raw=raw,
        decimal_degrees=float(round(magnitude, 8)),
        format_detected="dd" if match["dd"] else "dm" if match["dm"] else "dms",
        hemisphere=hemisphere,
        success=True,
    )


def clean_coords_csv(
    input_path: str | Path,
    output_path: str | Path,
    *,
    lon_col: str = "lon",
    lat_col: str = "lat",
    id_col: str = "id",
    overwrite: bool = False,
) -> CsvCleanReport:
    """Append converted coordinates and diagnostics to a separate UTF-8 CSV."""
    source, target = Path(input_path), Path(output_path)
    if source.resolve() == target.resolve() or (target.exists() and target.samefile(source)):
        raise ValueError("Input and output must be different files")
    if target.exists() and not overwrite:
        raise FileExistsError(target)

    rows: list[CsvCleanRow] = []
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, restval="")
        header = reader.fieldnames or []
        if lon_col not in header or lat_col not in header:
            raise ValueError(f"Required coordinate columns: {lon_col}, {lat_col}")
        if len(set(header)) != len(header) or set(header).intersection(_OUTPUT_COLUMNS):
            raise ValueError("Duplicate header or output column already present")

        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w" if overwrite else "x", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=[*header, *_OUTPUT_COLUMNS])
            writer.writeheader()
            for index, record in enumerate(reader, start=1):
                lon = _parse_coord(record[lon_col], "lon")
                lat = _parse_coord(record[lat_col], "lat")
                errors = [
                    f"{column}: {result.error}"
                    for column, result in ((lon_col, lon), (lat_col, lat))
                    if not result.success
                ]
                row = CsvCleanRow(
                    row_index=index,
                    point_id=record.get(id_col, ""),
                    raw_lon=lon.raw,
                    raw_lat=lat.raw,
                    lon_dd=lon.decimal_degrees,
                    lat_dd=lat.decimal_degrees,
                    status="error" if errors else "ok",
                    error="; ".join(errors) or None,
                )
                rows.append(row)
                writer.writerow({
                    **record, "lon_dd": row.lon_dd, "lat_dd": row.lat_dd,
                    "parse_status": row.status, "parse_error": row.error,
                })

    failed = sum(row.status == "error" for row in rows)
    return CsvCleanReport(
        input_path=str(source), output_path=str(target), total_rows=len(rows),
        cleaned_rows=len(rows) - failed, failed_rows=failed, rows=rows,
    )
