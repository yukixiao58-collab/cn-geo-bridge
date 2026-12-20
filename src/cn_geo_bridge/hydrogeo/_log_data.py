"""Shared log sources and measured-depth validation."""

import re
from decimal import Decimal, InvalidOperation
from pathlib import Path, PureWindowsPath

from ..parsers._qc import Table, read_table, text
from .project import Source


def _depth(value: object, row: int, *, places: int = 6) -> Decimal:
    """Retain decimal boundaries without rounding near-adjacent beds together."""
    quantum = Decimal(1).scaleb(-places)
    raw = text(value)
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?", raw):
        raise ValueError(f"Row {row}: invalid decimal depth")
    try:
        depth = Decimal(raw)
    except InvalidOperation:
        depth = Decimal("NaN")
    if not depth.is_finite() or not 0 <= depth <= 100000 or depth != depth.quantize(quantum):
        raise ValueError(f"Row {row}: expected depth in metres (0–100000, up to {places} decimals)")
    return depth.quantize(quantum) or Decimal(0)


def _fmt(value: Decimal) -> str:
    return format(value.normalize(), "f")


def read_source(spec: Source, source: Path, warnings: list[str]) -> Table:
    """Only read auxiliary tables under the strata folder."""
    path = Path(spec.path)
    if path.anchor or PureWindowsPath(spec.path).anchor or ".." in path.parts:
        raise ValueError("Expected relative table path")
    root = source.resolve().parent
    path = (root / path).resolve()
    if not path.is_relative_to(root) or (path.suffix.lower() == ".csv" and spec.sheet != 0):
        raise ValueError("Invalid table path or worksheet")
    return read_table(
        path,
        spec.sheet,
        spec.encoding,
        warnings,
        header_row=spec.header_row,
        header_rows=spec.header_rows,
        keep_blank_csv=True,
    )
