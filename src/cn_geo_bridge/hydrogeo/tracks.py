"""Optional depth-aligned observation columns for engineering SVG drafts."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

from ..parsers._qc import text
from ._log_data import _depth, _fmt, read_source
from .project import Interval, Source, Water


class Level(Water):
    kind_col: str = "kind"
    date_col: str | None = None


class Sample(Interval):
    sample_col: str = "sample_id"


class TestPoint(Source):
    depth_col: str = "depth_m"
    blows_col: str = "blows"


class DynamicPoint(TestPoint):
    method: str = Field(min_length=1)


class Quality(Interval):
    percent_col: str = "rqd_pct"
    unit: Literal["percent", "fraction"] | None = Field(
        default=None,
        description="Required for XLSX. Use fraction for Excel percent cells, percent for 0–100.",
    )


class Tracks(BaseModel):
    water: Level | None = None
    samples: Sample | None = None
    spt: TestPoint | None = None
    dpt: DynamicPoint | None = None
    rqd: Quality | None = None


@dataclass(frozen=True)
class Observation:
    top: Decimal
    bottom: Decimal
    result: str
    date: str = ""
    row: int = 0


def _columns(spec: Source) -> tuple[str, ...]:
    if isinstance(spec, Level):
        return (spec.depth_col, spec.kind_col) + (
            (spec.date_col,) if spec.date_col is not None else ()
        )
    if isinstance(spec, TestPoint):
        return spec.depth_col, spec.blows_col
    if isinstance(spec, Sample):
        return spec.top_col, spec.bottom_col, spec.sample_col
    assert isinstance(spec, Quality)
    return spec.top_col, spec.bottom_col, spec.percent_col


def _observation(spec: Source, values: list[str], i: int, limit: Decimal) -> Observation:
    """Preserve reported point values and interval bounds without deriving results."""
    top = _depth(values[0], i, places=12)
    bottom = top
    if isinstance(spec, Interval):
        bottom = _depth(values[1], i, places=12)
        if bottom <= top:
            raise ValueError("Expected top < bottom")
    if bottom > limit:
        raise ValueError("Depth exceeds logged bottom")
    value = values[2] if isinstance(spec, Interval) else values[1]
    if not value:
        raise ValueError("Missing observation")
    if isinstance(spec, Quality):
        if not re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", value) or Decimal(value) > 100:
            raise ValueError("RQD must be a percentage from 0 to 100")
        if spec.unit == "fraction":
            if Decimal(value) > 1:
                raise ValueError("RQD fraction must be from 0 to 1")
            value = _fmt(Decimal(value) * 100)
        value += "%"
    if isinstance(spec, TestPoint):
        if not re.fullmatch(r"[0-9]+(?:[.]0+)?", value):
            raise ValueError("Expected nonnegative integer blow count")
        value = value.split(".")[0] + " 击"
        if isinstance(spec, DynamicPoint):
            if not spec.method.strip():
                raise ValueError("Missing DPT method")
            value = spec.method + " " + value
    date = values[2] if isinstance(spec, Level) and len(values) == 3 else ""
    return Observation(top, bottom, value, date, i)


def load_tracks(
    cfg: Tracks, source: Path, hole: str, limit: Decimal, warnings: list[str]
) -> dict[str, list[Observation]]:
    """Join by case-sensitive text ID. Reject invalid or ambiguous intervals."""
    tracks = {}
    for role, spec in (
        ("water", cfg.water),
        ("samples", cfg.samples),
        ("spt", cfg.spt),
        ("dpt", cfg.dpt),
        ("rqd", cfg.rqd),
    ):
        if spec is None:
            continue
        if isinstance(spec, Quality) and spec.path.lower().endswith(".xlsx") and spec.unit is None:
            raise ValueError(
                "Set RQD unit to fraction for Excel percent cells or percent for 0–100"
            )
        table = read_source(spec, source, warnings)
        cols = _columns(spec)
        table.validate(spec.id_col, *cols)
        items = []
        for i, row in enumerate(table.records(), spec.header_row + spec.header_rows):
            identifier = text(row[spec.id_col])
            if not identifier and any(text(row[c]) for c in cols):
                raise ValueError(f"{role} row {i}: missing borehole ID")
            if identifier != hole:
                continue
            try:
                items.append(_observation(spec, [text(row[c]) for c in cols], i, limit))
            except ValueError as exc:
                raise ValueError(f"{role} row {i}: {exc}") from exc
        if not items:
            warnings.append(f"{role}: no observations for {hole}")
        items.sort(key=lambda obs: (obs.top, obs.bottom))
        for prev, item in zip(items, items[1:], strict=False):
            if item.top < prev.bottom:
                raise ValueError(f"{role} row {item.row}: overlap with row {prev.row}")
        tracks[role] = items
    return tracks


_TITLES = {"water": "水位", "samples": "取样", "spt": "标贯", "dpt": "动探", "rqd": "RQD"}


def draw_tracks(
    svg: ET.Element,
    tracks: dict[str, list[Observation]],
    left: int,
    width: int,
    start: int,
    base: int,
    factor: float,
    line: Callable[..., None],
    label: Callable[..., None],
) -> None:
    """Keep markers at true depths. Move only label blocks to prevent collisions."""
    for index, (role, items) in enumerate(tracks.items()):
        x = left + index * width
        line(x, 52, x, base, 0.3)
        label(x + width / 2, 55, _TITLES[role], 20, 3, True)
        label(x + width / 2, 59.5, "深度 / m", 20, 2.35)
        if not items:
            label(x + width / 2, start + 8, "无记录", 20, 2.6)
        blocks = []
        for item in items:
            lines = [item.result, _fmt(item.top)]
            if item.bottom != item.top:
                if width >= 38 and len(lines[-1]) + len(_fmt(item.bottom)) <= 16:
                    lines[-1] += " – " + _fmt(item.bottom)
                else:
                    lines.append("至 " + _fmt(item.bottom))
            if item.date:
                match = re.fullmatch(
                    r"([0-9]{4}-[0-9]{2}-[0-9]{2})[ T]([0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]+)?)",
                    item.date,
                )
                if match:
                    lines.append(match[1])
                    if match[2] != "00:00:00":
                        lines.append(match[2])
                else:
                    lines.append(item.date)
            blocks.append(lines)
        remaining = sum(4 * len(lines) + 2 for lines in blocks)
        if remaining > base - start:
            raise ValueError(f"{role}: too many observations for one sheet")
        # Average forward and reverse placements to centre dense clusters.
        reverse = []
        boundary = float(base)
        for item, lines in reversed(list(zip(items, blocks, strict=True))):
            h = 4 * len(lines) + 2
            mid = start + float(item.top + item.bottom) * factor / 2
            center = max(min(boundary - h / 2, mid), start + remaining - h / 2)
            reverse.append(center)
            boundary = center - h / 2
            remaining -= h
        remaining = sum(4 * len(lines) + 2 for lines in blocks)
        previous = float(start)
        for item, lines in zip(items, blocks, strict=True):
            y = start + float(item.top) * factor
            end = start + float(item.bottom) * factor
            mid = (y + end) / 2
            h = len(lines) * 4 + 2
            center = min(max(previous + h / 2, mid), base - remaining + h / 2)
            previous = center + h / 2
            remaining -= h
            center = (center + reverse.pop()) / 2
            if item.bottom != item.top:
                line(x + 1.5, y, x + 1.5, end, 0.55)
                for bound in (y, end):
                    line(x + 0.4, bound, x + 2.6, bound, 0.35)
            elif role == "water":
                ET.SubElement(svg, "path", d=f"M{x + 0.25} {y - 1.6}h2.5L{x + 1.5} {y}Z")
                line(x + 0.2, y, x + 2.8, y, 0.3)
            else:
                ET.SubElement(svg, "circle", cx=str(x + 1.5), cy=str(y), r=".24")
            line(x + 1.5, mid, x + width * 0.23, center)
            for j, part in enumerate(lines):
                label(
                    x + width * 0.615,
                    center + 4 * (j - (len(lines) - 1) / 2),
                    part,
                    width * 0.76,
                    (3.25 if j == 0 else 2.9) if width >= 38 else (2.65 if j == 0 else 2.4),
                    j == 0,
                )
