"""Deterministic coordinate conversion and CSV/Excel cleaning."""

import csv
import re
from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction
from io import StringIO
from pathlib import Path
from typing import Literal

import openpyxl

from ..models import CoordParseResult, CsvCleanReport, CsvCleanRow
from ._output import check_target, staged_output
from ._qc import (
    _csv_header,
    _merged_table,
    _worksheet,
    read_text,
    text,
    validate_header_args,
    worksheet_rows,
)

_LABELS = {"东经": "E", "西经": "W", "北纬": "N", "南纬": "S"}
_SYMBOLS = str.maketrans(
    "０１２３４５６７８９．－＋＇＂　′″‘’“”º˚度分秒−ＥＷＮＳｅｗｎｓ",
    "0123456789.-+'\" '\"''\"\"°°°'\"-EWNSEWNS",
)
_COORD = re.compile(
    r"""(?P<prefix>[EWNS])?\s*(?P<sign>[+-]?)\s*
    (?:
        (?P<deg>[0-9]+)\s*°\s*
        (?:
            (?P<min>[0-9]+)\s*'\s*(?P<sec>[0-9]+(?:\.[0-9]+)?)\s*(?:"|'')
          | (?P<dm>[0-9]+(?:\.[0-9]+)?)\s*'
        )
      | (?P<dd>[0-9]+(?:\.[0-9]+)?)\s*°?
    )
    \s*(?P<suffix>[EWNS])?""",
    re.VERBOSE,
)
_OUTPUT_COLUMNS = ["lon_dd", "lat_dd", "parse_status", "parse_error"]
SYNTAX_ERROR = "Expected a DD, DM or DMS coordinate"
Normalizer = Callable[[str], str]


def clean_dirty_coords(raw: str) -> CoordParseResult:
    """Convert one DD, DM or DMS coordinate to signed decimal degrees."""
    return _parse_coord(raw, None)


def _parse_coord(raw: str, axis: Literal["lon", "lat"] | None) -> CoordParseResult:
    """Apply optional CSV axis constraints before rounding."""

    def fail(message: str) -> CoordParseResult:
        return CoordParseResult(
            raw=raw,
            decimal_degrees=None,
            format_detected="unparseable",
            success=False,
            error=message,
        )

    value = raw.translate(_SYMBOLS).strip().upper()
    if not value:
        return fail("Empty coordinate")
    for label, direction in _LABELS.items():
        value = value.replace(label, direction)
    match = _COORD.fullmatch(value)
    if not match:
        return fail(SYNTAX_ERROR)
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


def _clean_row(
    index: int,
    record: dict[str, str],
    lon_col: str,
    lat_col: str,
    id_col: str,
    normalize: Normalizer | None = None,
) -> CsvCleanRow:
    def parse(raw: str, axis: Literal["lon", "lat"]) -> CoordParseResult:
        result = _parse_coord(raw, axis)
        if normalize and result.error == SYNTAX_ERROR:
            result = _parse_coord(normalize(raw), axis).model_copy(
                update={"raw": raw, "via_llm": True}
            )
        return result

    lon = parse(record[lon_col], "lon")
    lat = parse(record[lat_col], "lat")
    errors = [
        f"{column}: {result.error}"
        for column, result in ((lon_col, lon), (lat_col, lat))
        if not result.success
    ]
    return CsvCleanRow(
        row_index=index,
        point_id=record.get(id_col, ""),
        via_llm=lon.via_llm or lat.via_llm,
        raw_lon=lon.raw,
        raw_lat=lat.raw,
        lon_dd=lon.decimal_degrees,
        lat_dd=lat.decimal_degrees,
        status="error" if errors else "ok",
        error="; ".join(errors) or None,
    )


def _check_header(header: list[str], lon_col: str, lat_col: str, columns: list[str]) -> None:
    if lon_col == lat_col:
        raise ValueError("Longitude and latitude require distinct columns")
    if lon_col not in header or lat_col not in header:
        raise ValueError(f"Required coordinate columns: {lon_col}, {lat_col}")
    if len(set(header)) != len(header) or set(header).intersection(columns):
        raise ValueError("Duplicate header or output column already present")


def clean_coords_csv(
    input_path: str | Path,
    output_path: str | Path,
    *,
    lon_col: str = "lon",
    lat_col: str = "lat",
    id_col: str = "id",
    overwrite: bool = False,
    normalize: Normalizer | None = None,
    row_limit: int | None = None,
    header_row: int = 1,
    header_rows: int = 1,
) -> CsvCleanReport:
    """Append converted coordinates and diagnostics to a separate UTF-8 CSV."""
    validate_header_args(header_row, header_rows)
    source, target = Path(input_path), Path(output_path)
    check_target(target, overwrite, source)
    columns = [*_OUTPUT_COLUMNS, "via_llm"] if normalize else _OUTPUT_COLUMNS

    rows: list[CsvCleanRow] = []
    total = failed = 0
    warnings: list[str] = []
    with StringIO(read_text(source, None, warnings), newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = _csv_header(reader, header_row, header_rows)
        _check_header(header, lon_col, lat_col, columns)

        with (
            staged_output(target, overwrite) as staged,
            staged.open("w", encoding="utf-8", newline="") as out,
        ):
            writer = csv.writer(out)
            writer.writerow([*header, *columns])
            for fields in reader:
                if not any(map(text, fields)):
                    continue
                if len(fields) != len(header):
                    raise ValueError(f"Wrong field count at CSV line {reader.line_num}")
                record = dict(zip(header, fields, strict=True))
                total += 1
                row = _clean_row(total, record, lon_col, lat_col, id_col, normalize)
                failed += row.status == "error"
                if row_limit is None or total <= row_limit:
                    rows.append(row)
                writer.writerow(
                    [
                        *fields,
                        row.lon_dd,
                        row.lat_dd,
                        row.status,
                        row.error,
                        *([row.via_llm] if normalize else []),
                    ]
                )

    return CsvCleanReport(
        input_path=str(source),
        output_path=str(target),
        total_rows=total,
        cleaned_rows=total - failed,
        failed_rows=failed,
        rows=rows,
        warnings=warnings,
    )


def _cell_text(value: object) -> str:
    """Expand finite numbers without accepting booleans as coordinates."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = Decimal(str(value))
        if number.is_finite():
            return format(number, "f")
    return str(value)


def clean_coords_excel(
    input_path: str | Path,
    output_path: str | Path,
    *,
    sheet_name: str | int = 0,
    lon_col: str = "lon",
    lat_col: str = "lat",
    id_col: str = "id",
    overwrite: bool = False,
    normalize: Normalizer | None = None,
    row_limit: int | None = None,
    header_row: int = 1,
    header_rows: int = 1,
) -> CsvCleanReport:
    """Export one values-only sheet with a single header, omitting any banner."""
    validate_header_args(header_row, header_rows)
    source, target = Path(input_path), Path(output_path)
    dst = target.suffix.lower()
    if source.suffix.lower() != ".xlsx" or dst not in {".xlsx", ".csv"}:
        raise ValueError("Expected .xlsx input and .xlsx or .csv output")
    check_target(target, overwrite, source)
    columns = [*_OUTPUT_COLUMNS, "via_llm"] if normalize else _OUTPUT_COLUMNS
    default_header = (header_row, header_rows) == (1, 1)
    book = openpyxl.load_workbook(source, read_only=default_header, data_only=True)
    try:
        sheet = book[_worksheet(book, sheet_name)]
        title = sheet.title
        if default_header:
            values = list(worksheet_rows(sheet))
            width = max(map(len, values), default=0)
            values = [row + (None,) * (width - len(row)) for row in values]
            header = [_cell_text(cell) for cell in values.pop(0)] if values else []
            while (
                header
                and not header[-1].strip()
                and not any(row[len(header) - 1] is not None for row in values)
            ):
                header.pop()
            values = [row[: len(header)] for row in values]
        else:
            table = _merged_table(sheet, header_row, header_rows)
            header, values = table.header, table.rows
    finally:
        book.close()

    _check_header(header, lon_col, lat_col, columns)
    rows: list[CsvCleanRow] = []
    output: list[list[object]] = [[*header, *columns]]
    values = [row for row in values if any(map(text, row))]
    total = len(values)
    failed = 0
    for index, cells in enumerate(values, 1):
        strings = [_cell_text(cell) for cell in cells]
        row = _clean_row(
            index, dict(zip(header, strings, strict=True)), lon_col, lat_col, id_col, normalize
        )
        failed += row.status == "error"
        if row_limit is None or index <= row_limit:
            rows.append(row)
        original = cells if dst == ".xlsx" else strings
        output.append(
            [
                *original,
                row.lon_dd,
                row.lat_dd,
                row.status,
                row.error,
                *([row.via_llm] if normalize else []),
            ]
        )

    report = CsvCleanReport(
        input_path=str(source),
        output_path=str(target),
        total_rows=total,
        cleaned_rows=total - failed,
        failed_rows=failed,
        rows=rows,
    )
    with staged_output(target, overwrite) as staged:
        if dst == ".csv":
            with staged.open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream, lineterminator="\n").writerows(output)
        else:
            result = openpyxl.Workbook()
            try:
                worksheet = result.active
                worksheet.title = title
                for i, fields in enumerate(output, 1):
                    for j, value in enumerate(fields, 1):
                        cell = worksheet.cell(i, j, value)
                        if isinstance(value, str):
                            cell.data_type = "s"  # Keep literal text beginning with "=".
                result.save(staged)
            finally:
                result.close()
    return report
