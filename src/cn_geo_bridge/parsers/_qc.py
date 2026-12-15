"""Shared read-only QC input, issue accounting and staged flagged tables."""

import csv
import math
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Literal

import openpyxl
from openpyxl.styles import PatternFill

from ..models import QcIssue
from ._output import check_target, staged_output
from .encoding import _detect_source
from .inspect import _worksheet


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


def read_table(path: Path, sheet: str | int, encoding: str | None, warnings: list[str]) -> Table:
    """Pad missing trailing values, but never drop excess fields."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        reader = csv.reader(StringIO(read_text(path, encoding, warnings), newline=""), strict=True)
        header = next(reader, [])
        rows = [tuple(row) for row in reader if row]
    elif suffix == ".xlsx":
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            values = book[_worksheet(book, sheet)].iter_rows(values_only=True)
            header = ["" if value is None else str(value) for value in next(values, ())]
            rows = list(values)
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
