"""Draw a single measured-depth log as self-contained vector artwork."""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict

from ..parsers._output import check_target, staged_output
from ..parsers._qc import read_table, text
from .engineering import EngineeringLog, draw_engineering


class LogReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output_path: str
    bh_id: str
    layer_count: int
    gap_count: int
    logged_bottom_m: float
    warnings: list[str]


@dataclass(frozen=True)
class _Band:
    top: Decimal
    bottom: Decimal
    name: str
    row: int
    code: str = ""
    age: str = ""
    description: str = ""


def _depth(value: object, row: int) -> Decimal:
    """Retain decimal boundaries without rounding near-adjacent beds together."""
    raw = text(value)
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?", raw):
        raise ValueError(f"Row {row}: invalid decimal depth")
    try:
        depth = Decimal(raw)
    except InvalidOperation:
        depth = Decimal("NaN")
    if (
        not depth.is_finite()
        or not 0 <= depth <= 100000
        or depth != depth.quantize(Decimal("0.000001"))
    ):
        raise ValueError(f"Row {row}: expected depth in metres (0–100000, up to six decimals)")
    return depth.quantize(Decimal("0.000001")) or Decimal(0)


def _fmt(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _bands(records: list[_Band]) -> list[_Band]:
    """Insert explicit unknown intervals, never extrapolate beyond the last bed."""
    bands: list[_Band] = []
    end = Decimal(0)
    for bed in sorted(records, key=lambda item: item.top):
        if bed.bottom <= bed.top:
            raise ValueError(f"Row {bed.row}: bottom must exceed top")
        if bed.top < end:
            raise ValueError(f"Row {bed.row}: overlap with row {bands[-1].row}")
        if bed.top > end:
            bands.append(_Band(end, bed.top, "缺段 / GAP", 0))
        bands.append(bed)
        end = bed.bottom
    return bands


_STYLE = (
    ("#efd099", "M3 3h1 M9 9h1"),
    ("#98c4bf", "M0 3H8 M5 9H12"),
    ("#bbc9de", "M0 12L12 0"),
    ("#e9b294", "M0 6H12 M6 0V12"),
    ("#b9cda1", "M0 0L12 12"),
    ("#cbb4d5", "M2 6L6 2L10 6L6 10Z"),
)


def _draw(hole: str, bands: list[_Band]) -> bytes:
    """Keep the column linear while spacing label centres independently."""
    height = max(620, 40 * len(bands))
    width = max(840, 620 + 16 * max(len(b.name) for b in bands), 370 + 23 * len(hole))
    start = 150
    bottom = bands[-1].bottom
    ink, accent = "#17384a", "#07796f"
    svg = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=str(width),
        height=str(height + 232),
        viewBox=f"0 0 {width} {height + 232}",
        fill=ink,
    )
    svg.set("font-family", "Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif")
    ET.SubElement(svg, "title").text = f"钻孔柱状图 · {hole}"

    def rect(x: int, y: float, w: int, h: float, color: str) -> None:
        ET.SubElement(svg, "rect", x=str(x), y=str(y), width=str(w), height=str(h), fill=color)

    def label(
        x: int,
        y: float,
        value: str,
        size: int = 15,
        color: str = ink,
        anchor: str = "start",
        weight: str = "400",
    ) -> None:
        node = ET.SubElement(svg, "text", x=str(x), y=str(y), fill=color)
        node.attrib.update({"font-size": str(size), "text-anchor": anchor, "font-weight": weight})
        node.text = value

    def pos(d: Decimal) -> float:
        return start + float(d / bottom) * height

    defs = ET.SubElement(svg, "defs")
    for n, (_, path) in enumerate(_STYLE):
        tile = ET.SubElement(
            defs, "pattern", id=f"p{n}", width="12", height="12", patternUnits="userSpaceOnUse"
        )
        ET.SubElement(
            tile,
            "path",
            d=path,
            stroke=ink,
            opacity="0.5",
            fill="none",
            **{"stroke-width": "1.3", "stroke-linecap": "round"},
        )
    rect(0, 0, width, height + 232, "white")
    rect(0, 0, width, 7, accent)
    label(36, 40, "ENGINEERING GEOLOGY    /    BOREHOLE LOG", 12, accent, weight="700")
    label(36, 78, f"钻孔柱状图    {hole}", 23, weight="700")
    label(width - 36, 77, f"记录底深   {_fmt(bottom)} m", 17, accent, "end", "700")
    rect(32, 99, width - 64, 38, ink)
    for x, title in [
        (48, "深度 m"),
        (138, "岩性柱"),
        (308, "起深 m"),
        (434, "止深 m"),
        (560, "厚度 m"),
        (576, "岩性 / Lithology"),
    ]:
        label(x, 124, title, 14, "white", "end" if 308 <= x <= 560 else "start")
    rect(105, start, 1, height, ink)
    step = next(
        Decimal(n).scaleb(e)
        for e in range(-8, 6)
        for n in (1, 2, 5)
        if Decimal(n).scaleb(e) * 12 >= bottom
    )
    for i in range(61):
        tick = step * i / 5
        if tick > bottom:
            break
        y = pos(tick)
        rect(94 if i % 5 == 0 else 100, y, 12 if i % 5 == 0 else 6, 1, ink)
        if i % 5 == 0:
            label(87, y + 5, _fmt(tick), 13, anchor="end")
    styles: dict[str, int] = {}
    previous = start - 17
    for i, band in enumerate(bands):
        y, end = pos(band.top), pos(band.bottom)
        mid = (y + end) / 2
        center = min(max(mid, previous + 34), start + height - 17 - 34 * (len(bands) - 1 - i))
        previous = center
        if band.row and band.name:
            style = styles.setdefault(band.name, len(styles) % len(_STYLE))
            rect(120, y, 88, end - y, _STYLE[style][0])
            rect(120, y, 88, end - y, f"url(#p{style})")
        else:
            rect(120, y, 88, end - y, "#ffebe4" if not band.row else "#e6ecee")
        rect(120, y, 88, min(1, end - y), ink)
        ET.SubElement(
            svg, "path", d=f"M208 {mid} L236 {center} H246", stroke="#75959a", fill="none"
        )
        rect(246, center + 16, width - 278, 1, "#dce6e7")
        for x, value in [(308, band.top), (434, band.bottom), (560, band.bottom - band.top)]:
            label(
                x,
                center + 5,
                _fmt(value),
                10 if x == 308 and len(_fmt(value)) > 8 else 14,
                anchor="end",
            )
        label(
            576,
            center + 5,
            band.name or "岩性未填",
            15,
            ink if band.row else "#aa3921",
            weight="600",
        )
    rect(120, start + height, 88, 1, ink)
    rect(32, start + height + 28, width - 64, 1, accent)
    label(
        36,
        start + height + 55,
        "沿孔深度 / MD (m)     ·     花纹仅区分岩性，非标准地质图例",
        13,
        accent,
    )
    label(width - 36, start + height + 55, "CN-GEO-BRIDGE", 12, accent, "end", "700")
    data = ET.tostring(svg, encoding="utf-8", xml_declaration=True)
    ET.fromstring(data)
    return data


def borehole_log(
    input_path: str | Path,
    output_path: str | Path,
    bh_id: str,
    *,
    bh_id_col: str = "bh_id",
    top_depth_col: str = "top_depth",
    bottom_depth_col: str = "bottom_depth",
    lithology_col: str = "lithology",
    sheet_name: str | int = 0,
    header_row: int = 1,
    header_rows: int = 1,
    source_encoding: str | None = None,
    fill_merged_data: bool = False,
    engineering: EngineeringLog | None = None,
) -> LogReport:
    """Export one explicitly selected borehole to a new SVG without editing inputs."""
    source, target = Path(input_path), Path(output_path)
    check_target(target, False, source)
    hole = bh_id.strip()
    if not hole or target.suffix.lower() != ".svg":
        raise ValueError("Supply a nonempty borehole ID and a new .svg destination")
    if source.suffix.lower() == ".csv" and sheet_name != 0:
        raise ValueError("CSV files have no worksheets")
    warnings: list[str] = []
    table = read_table(
        source,
        sheet_name,
        source_encoding,
        warnings,
        header_row=header_row,
        header_rows=header_rows,
        keep_blank_csv=True,
        fill_merged_data=fill_merged_data,
    )
    extra = (
        (engineering.code_col, engineering.age_col, engineering.description_col)
        if engineering
        else (None, None, None)
    )
    table.validate(bh_id_col, top_depth_col, bottom_depth_col, lithology_col, *extra)
    records: list[_Band] = []
    for i, row in enumerate(table.records(), header_row + header_rows):
        if not text(row[bh_id_col]) and any(
            text(row[c]) for c in (top_depth_col, bottom_depth_col, lithology_col)
        ):
            raise ValueError(f"Row {i}: missing borehole ID. Check merged cells or formula caches.")
        if text(row[bh_id_col]) != hole:
            continue
        records.append(
            _Band(
                _depth(row[top_depth_col], i),
                _depth(row[bottom_depth_col], i),
                text(row[lithology_col]),
                i,
                *(text(row[c]) if c else "" for c in extra),
            )
        )
    if not records:
        raise ValueError(f"No matching strata for {hole!r}")
    bands = _bands(records)
    gaps = len(bands) - len(records)
    if gaps:
        warnings.append(f"{gaps} unlogged intervals are marked GAP.")
    if any(not bed.name for bed in records):
        warnings.append("Blank lithology is marked separately from missing intervals.")
    if not engineering and len({bed.name for bed in records if bed.name}) > len(_STYLE):
        warnings.append("More than six lithologies. Patterns repeat. Read the labels.")
    data = (
        draw_engineering(engineering, source, hole, bands, warnings)
        if engineering
        else _draw(hole, bands)
    )
    with staged_output(target, False) as staged:
        staged.write_bytes(data)
    return LogReport(
        output_path=str(target),
        bh_id=hole,
        layer_count=len(records),
        gap_count=gaps,
        logged_bottom_m=float(bands[-1].bottom),
        warnings=warnings,
    )
