"""Shared read-only QC input, issue accounting and staged flagged tables."""

import csv
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from io import StringIO
from itertools import islice, zip_longest
from pathlib import Path
from typing import Literal

import openpyxl
from openpyxl.styles import PatternFill
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet.worksheet import Worksheet

from ..models import QcIssue
from ._output import check_target, staged_output
from .encoding import _detect_source

MISSING_MARKERS = {"/", "-", "--", "—", "–", "na", "n/a", "null", "none", "无"}


def text(value: object) -> str:
    return "" if value is None else str(value).strip()


def number(value: object) -> float | None:
    """Reject booleans, non-numbers and infinities, including Excel booleans."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def check_tolerance(name: str, value: float) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and >= 0")


def read_text(path: Path, encoding: str | None, warnings: list[str]) -> str:
    raw = path.read_bytes()
    codec, _, notes = _detect_source(path, encoding, raw)
    warnings.extend(notes)
    return raw.decode(codec).removeprefix("\ufeff")


@dataclass
class Table:
    """Keep source order and unmapped attributes intact during QC."""

    header: list[str]
    rows: list[tuple[object, ...]]

    def validate(self, *columns: str | None) -> None:
        names = [c for c in columns if c is not None]
        if len(set(names)) != len(names) or any(
            not name.strip() or self.header.count(name) != 1 for name in names
        ):
            raise ValueError(f"Expected distinct, unique columns: {', '.join(names)}")

    def records(self) -> Iterator[dict[str, object]]:
        for row in self.rows:
            yield dict(zip(self.header, row, strict=True))


def validate_header_args(header_row: int, header_rows: int, *, suffix: str = "") -> None:
    """Check the one-based start and height before opening either survey."""
    if isinstance(header_row, bool) or not isinstance(header_row, int) or header_row < 1:
        raise ValueError("header_row must be an integer >= 1")
    if (
        isinstance(header_rows, bool)
        or not isinstance(header_rows, int)
        or not 1 <= header_rows <= 5
    ):
        raise ValueError("header_rows must be an integer between 1 and 5")
    if suffix in {".dat", ".gpkg", ".shp"} and (header_row, header_rows) != (1, 1):
        raise ValueError(f"header_row and header_rows are not supported for {suffix} files")


def _combine_headers(rows: Iterable[Sequence[object]]) -> list[str]:
    """Join labels and units column-wise, collapsing repeated merged labels."""
    header = []
    for column in zip_longest(*rows):
        tokens = []
        for value in column:
            token = text(value)
            if token and (not tokens or token != tokens[-1]):
                tokens.append(token)
        header.append(" ".join(tokens))
    return header


def _csv_header(reader: Iterator[list[str]], header_row: int, header_rows: int) -> list[str]:
    """Consume the banner and header records, leaving the reader at the data."""
    if (header_row, header_rows) == (1, 1):
        return next(reader, [])  # Preserve literal column names for existing mappings.
    for _ in range(header_row - 1):
        if next(reader, None) is None:
            return []
    return _combine_headers(islice(reader, header_rows))


def worksheet_rows(
    ws: ReadOnlyWorksheet, *, first: int = 1, last: int | None = None
) -> Iterator[tuple[object, ...]]:
    """Ignore stale XLSX dimensions and normalize empty rows emitted as lists."""
    ws.reset_dimensions()
    for row in ws.iter_rows(min_row=first, max_row=last, values_only=True):
        yield tuple(row)


def _worksheet(book: openpyxl.Workbook, sheet_name: str | int) -> str:
    """Resolve a real worksheet, excluding chart sheets from numeric indices."""
    titles = [ws.title for ws in book.worksheets]
    if isinstance(sheet_name, int):
        if isinstance(sheet_name, bool) or not 0 <= sheet_name < len(titles):
            raise ValueError(f"Invalid worksheet index: {sheet_name}")
        return titles[sheet_name]
    if sheet_name not in titles:
        raise ValueError(f"Unknown worksheet: {sheet_name}")
    return sheet_name


def _merged_table(
    ws: Worksheet,
    header_row: int,
    header_rows: int,
    *,
    fill_merged_data: bool = False,
    warnings: list[str] | None = None,
) -> Table:
    """Read a header band and keep internal gaps but ignore formatted margins."""
    last_header = header_row + header_rows - 1
    default_header = (header_row, header_rows) == (1, 1)
    width, last_row = 0, last_header
    # Normal-mode iter_rows creates cells even in empty space. Read the sparse
    # cell map directly so a single distant style cannot fill the entire sheet.
    cells = ws._cells
    for (row, col), cell in cells.items():
        if row >= header_row and text(cell.value):
            width = max(width, col)
            last_row = max(last_row, row)

    # Overlay merged values without changing the workbook. Never propagate header
    # anchors into data rows; only merges originating below last_header fill data.
    merged = {}
    boundary_merges: list[str] = []
    for area in ws.merged_cells.ranges:
        if area.min_row <= last_header < area.max_row:
            boundary_merges.append(str(area))
            if default_header or area.max_row < header_row:
                continue
            start, end = max(header_row, area.min_row), last_header
        elif area.min_row <= last_header:
            if default_header or area.max_row < header_row:
                continue
            start, end = max(header_row, area.min_row), min(last_header, area.max_row)
        else:
            if not fill_merged_data:
                continue
            start, end = area.min_row, area.max_row
        if start > end:
            continue
        anchor = ws.cell(area.min_row, area.min_col).value
        if anchor is None or (end <= last_header and not text(anchor)):
            continue
        width = max(width, area.max_col)
        last_row = max(last_row, end)
        for row in range(start, end + 1):
            for col in range(area.min_col, area.max_col + 1):
                merged[row, col] = anchor

    if boundary_merges and warnings is not None:
        refs = ", ".join(boundary_merges[:5])
        warnings.append(
            f"Merged cells cross header/data boundary ({refs}); header values were "
            "not propagated into data rows."
        )

    def value(row: int, col: int) -> object:
        if (row, col) in merged:
            return merged[row, col]
        cell = cells.get((row, col))
        return cell.value if cell is not None else None

    columns = range(1, width + 1)
    if default_header:
        header = ["" if v is None else str(v) for v in (value(1, col) for col in columns)]
    else:
        header = _combine_headers(
            [value(row, col) for col in columns] for row in range(header_row, last_header + 1)
        )
    rows = [
        tuple(value(row, col) for col in columns) for row in range(last_header + 1, last_row + 1)
    ]
    return Table(header, rows)


def warn_unused_merge_flag(
    fill_merged_data: bool, warnings: list[str], *paths: Path | None
) -> None:
    """Warn when fill_merged_data is requested but no participating input is XLSX."""
    if fill_merged_data and not any(p is not None and p.suffix.lower() == ".xlsx" for p in paths):
        warnings.append("fill_merged_data applies only to XLSX files and was ignored.")


def read_table(
    path: Path,
    sheet: str | int,
    encoding: str | None,
    warnings: list[str],
    *,
    header_row: int = 1,
    header_rows: int = 1,
    fill_merged_data: bool = False,
    keep_blank_csv: bool = False,
) -> Table:
    """Read a one-based header band, padding short records and rejecting excess fields.

    Defaults preserve literal labels and the streaming Excel reader. Custom
    headers combine up to five rows. Blank CSV records are excluded by default. Excel
    retains blank records between populated rows for stable issue indices.
    Only explicit Excel merges can propagate values into data cells.
    """
    validate_header_args(header_row, header_rows)
    default_header = (header_row, header_rows) == (1, 1)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        reader = csv.reader(StringIO(read_text(path, encoding, warnings), newline=""), strict=True)
        header = _csv_header(reader, header_row, header_rows)
        rows = [tuple(row) for row in reader if keep_blank_csv or any(map(text, row))]
    elif suffix == ".xlsx":
        stream = default_header and not fill_merged_data
        book = openpyxl.load_workbook(path, read_only=stream, data_only=True)
        try:
            ws = book[_worksheet(book, sheet)]
            if not stream:
                return _merged_table(
                    ws,
                    header_row,
                    header_rows,
                    fill_merged_data=fill_merged_data,
                    warnings=warnings,
                )
            values = worksheet_rows(ws)
            header = ["" if value is None else str(value) for value in next(values, ())]
            rows = list(values)
            width = max(len(header), max(map(len, rows), default=0))
            header.extend([""] * (width - len(header)))
            while rows and not any(map(text, rows[-1])):
                rows.pop()
        finally:
            book.close()
    else:
        raise ValueError("Expected a .csv or .xlsx file")
    for index, row in enumerate(rows):
        if len(row) > len(header):
            raise ValueError(f"Extra fields in data row {index + 1}")
        if len(row) < len(header):
            rows[index] = row + (None,) * (len(header) - len(row))
    return Table(header, rows)


@dataclass
class Findings:
    """Collect row-level issues separately from file-level warnings."""

    issues: list[QcIssue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add(
        self,
        source: str,
        row: int,
        identifier: str,
        code: str,
        message: str,
        severity: Literal["error", "warning"] = "error",
    ) -> None:
        self.issues.append(
            QcIssue(
                source=source,
                row_index=row,
                record_id=identifier or None,
                code=code,
                message=message,
                severity=severity,
            )
        )

    def summary(self) -> dict[str, object]:
        errors = sum(issue.severity == "error" for issue in self.issues)
        return dict(
            error_count=errors,
            warning_count=len(self.issues) - errors,
            issue_counts=dict(Counter(issue.code for issue in self.issues)),
            issues=self.issues,
            warnings=self.warnings,
        )


def export_target(output: str | Path | None, overwrite: bool, *inputs: Path) -> Path | None:
    if output is None:
        return None
    target = Path(output)
    check_target(target, overwrite, *inputs)
    if target.suffix.lower() not in {".csv", ".xlsx"}:
        raise ValueError("Expected a .csv or .xlsx output")
    return target


def write_flags(
    table: Table,
    issues: list[QcIssue],
    source: str,
    target: Path,
    overwrite: bool,
    *,
    highlight: bool = False,
) -> None:
    """Write only the selected table, never attaching collar flags to strata rows."""
    flags = ("qc_status", "qc_issues")
    if any(name.strip().casefold() in flags for name in table.header):
        raise ValueError("Source already contains qc_status or qc_issues")
    by_row = defaultdict(list)
    for issue in issues:
        if issue.source == source:
            by_row[issue.row_index].append(issue)

    def records() -> Iterator[tuple[object, ...]]:
        yield (*table.header, *flags)
        for index, row in enumerate(table.rows, 1):
            items = by_row.get(index, [])
            status = "warning" if items else "ok"
            if any(i.severity == "error" for i in items):
                status = "error"
            yield (*row, status, ";".join(dict.fromkeys(i.code for i in items)))

    with staged_output(target, overwrite) as staged:
        if staged.suffix == ".csv":
            with staged.open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows(records())
        else:
            fills = {
                status: PatternFill(fill_type="solid", start_color=color, end_color=color)
                for status, color in (("error", "FADBD8"), ("warning", "FCF3CF"))
                if highlight
            }
            book = openpyxl.Workbook()
            try:
                sheet = book.active
                for i, row in enumerate(records(), 1):
                    for j, value in enumerate(row, 1):
                        if isinstance(value, int) and abs(value) >= 10**15:
                            value = str(value)
                        if isinstance(value, str) and len(value) > 32767:
                            raise ValueError("Cell exceeds XLSX text limit. Export CSV instead.")
                        cell = sheet.cell(i, j, value)
                        if isinstance(value, str):
                            cell.data_type = "s"  # Keep literal text such as '=1' inert.
                        if j > len(table.header) and row[-2] in fills:
                            cell.fill = fills[row[-2]]
                book.save(staged)
            finally:
                book.close()
