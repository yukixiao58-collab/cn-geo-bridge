"""Single-sheet Chinese engineering drafts. Drawing coordinates are millimetres."""

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from xml.etree import ElementTree as ET

from pydantic import ConfigDict, Field

from ..parsers._qc import text
from ._log_data import read_source
from .project import Source
from .tracks import Tracks, draw_tracks, load_tracks

if TYPE_CHECKING:
    from .log import _Band


class LogCollar(Source):
    elevation_col: str = "collar_elev"
    final_col: str = "final_depth"
    x_col: str | None = "X"
    y_col: str | None = "Y"
    diameter_col: str | None = None
    date_col: str | None = None


Pattern = Literal["dots", "dash", "gravel", "cross", "diagonal", "brick"]


class EngineeringLog(Tracks):
    """Opt in to elevation calculation only for confirmed vertical holes."""

    model_config = ConfigDict(extra="forbid", strict=True)
    project: str = Field(min_length=1)
    number: str = ""
    organization: str = ""
    drawing_no: str = ""
    collar: LogCollar | None = None
    vertical: bool = False
    paper: Literal["A4", "A3"] = "A4"
    landscape: bool = False
    scale: Literal[100, 200, 500] = 200
    code_col: str | None = None
    age_col: str | None = None
    description_col: str | None = None
    legend: dict[str, Pattern] = Field(default_factory=dict)


def _collar(spec: LogCollar, source: Path, hole: str, warnings: list[str]) -> dict[str, str]:
    """Resolve one unambiguous local collar relative to the strata directory."""
    table = read_source(spec, source, warnings)
    cols = dict(
        elev=spec.elevation_col,
        final=spec.final_col,
        x=spec.x_col,
        y=spec.y_col,
        diameter=spec.diameter_col,
        date=spec.date_col,
    )
    table.validate(spec.id_col, *cols.values())
    matches = [row for row in table.records() if text(row[spec.id_col]) == hole]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one collar for {hole}")
    values = {key: text(matches[0][col]) if col else "" for key, col in cols.items()}
    for key in ("elev", "final"):
        raw = values[key]
        try:
            value = Decimal(raw)
        except InvalidOperation:
            value = Decimal("NaN")
        if (
            "_" in raw
            or not value.is_finite()
            or abs(value) > 100000
            or value != value.quantize(Decimal("0.000001"))
            or (key == "final" and value <= 0)
        ):
            raise ValueError(f"Invalid collar {key}")
        values[key] = format(value.normalize(), "f")
    return values


_PATTERNS = {
    "dots": "M1 1h.18 M3 3h.18",
    "dash": "M0 1H3 M2 3H4",
    "gravel": "M.3 2Q.3 .5 2 .6T3.6 2Q3 3.8 1 3Z",
    "cross": "M1 2H3 M2 1V3",
    "diagonal": "M0 4L4 0",
    "brick": "M0 0H4 M0 2H4 M1 0V2 M3 2V4",
    "gap": "M0 0L4 4 M0 4L4 0",
}


def draw_engineering(
    cfg: EngineeringLog,
    source: Path,
    hole: str,
    bands: list["_Band"],
    warnings: list[str],
    counts: dict[str, int],
) -> bytes:
    """Draw a fixed-scale column with a separately aligned descriptive table."""
    meta = _collar(cfg.collar, source, hole, warnings) if cfg.collar else {}
    if not cfg.project.strip():
        raise ValueError("Missing project name")
    if not meta:
        warnings.append("No collar supplied. Hole metadata and elevations omitted.")
    elif Decimal(meta["final"]) != bands[-1].bottom:
        raise ValueError("Logged bottom differs from collar final depth")
    elev = Decimal(meta["elev"]) if meta and cfg.vertical else None
    if elev is None:
        warnings.append("No bottom elevations without collar and confirmed vertical hole.")
    if any(b.row and b.name not in cfg.legend for b in bands):
        warnings.append("Unmapped lithologies are left unhatched.")
    width, height = (210, 297) if cfg.paper == "A4" else (297, 420)
    if cfg.landscape:
        width, height = height, width
    right = width - 10
    if cfg.water and not cfg.vertical:
        raise ValueError("Water depth requires a confirmed vertical hole")
    tracks = load_tracks(cfg, source, hole, bands[-1].bottom, warnings)
    counts.update({role: len(items) for role, items in tracks.items()})
    track_width = 38 if width == 420 else 21
    content_right = right - track_width * len(tracks)
    if content_right < 175:
        raise ValueError("Insufficient width. Use A3 landscape or fewer tracks.")
    start = 62
    base = height - 39
    factor = 1000 / cfg.scale
    if float(bands[-1].bottom) * factor > base - start:
        raise ValueError("Log exceeds sheet. Choose larger paper or larger scale denominator.")
    svg = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=f"{width}mm",
        height=f"{height}mm",
        viewBox=f"0 0 {width} {height}",
        fill="#151515",
    )
    svg.set("font-family", "Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif")
    ET.SubElement(svg, "title").text = f"{cfg.project} · {hole} 钻孔柱状图（草稿）"
    defs = ET.SubElement(svg, "defs")
    for name, path in _PATTERNS.items():
        tile = ET.SubElement(
            defs, "pattern", id=name, width="4", height="4", patternUnits="userSpaceOnUse"
        )
        ET.SubElement(
            tile,
            "path",
            d=path,
            fill="none",
            stroke="black",
            **{"stroke-width": ".38" if name == "dots" else ".2", "stroke-linecap": "round"},
        )

    def line(x: float, y: float, u: float, v: float, weight: float = 0.18) -> None:
        ET.SubElement(
            svg, "path", d=f"M{x} {y}L{u} {v}", stroke="black", **{"stroke-width": str(weight)}
        )

    def label(
        x: float, y: float, value: str, space: float, size: float = 3.1, bold: bool = False
    ) -> None:
        value = value.strip() or "—"
        units = sum(0.65 if c.isascii() else 1 for c in value)
        size = min(size, (space - 1) / units)
        if size < 2:
            raise ValueError(f"Label too long for sheet: {value[:40]}")
        node = ET.SubElement(svg, "text", x=str(x), y=str(y + size * 0.34))
        node.attrib.update(
            {
                "text-anchor": "middle",
                "font-size": str(size),
                "font-weight": "700" if bold else "400",
            }
        )
        node.text = value

    ET.SubElement(svg, "rect", width=str(width), height=str(height), fill="white")
    label(width / 2, 14, "钻 孔 柱 状 图", 80, 6, True)
    label(27, 15, "工程草稿  /  " + cfg.paper, 34, 3)
    label(right - 19, 15, f"沿孔比例  1∶{cfg.scale}", 38, 3.2, True)
    for x in (10, right):
        line(x, 22, x, height - 10, 0.45)
    for y in (22, 52, base, height - 10):
        line(10, y, right, y, 0.45)
    for y in (32, 42, base + 10, base + 19):
        line(10, y, right, y)

    def fields(y: float, items: list[tuple[str, str]]) -> None:
        w = (width - 20) / len(items)
        for i, (title, val) in enumerate(items):
            x = 10 + i * w
            if i:
                line(x, y, x, y + 10)
            label(x + 10, y + 5, title, 19, 2.8)
            line(x + 20, y, x + 20, y + 10)
            label(x + 10 + w / 2, y + 5, val, w - 21, 3.1, True)

    fields(22, [("工程名称", cfg.project), ("工程编号", cfg.number)])
    fields(
        32,
        [
            ("孔号", hole),
            ("孔深 m", meta.get("final", "")),
            ("孔口标高 m", meta.get("elev", "")),
            ("孔径 mm", meta.get("diameter", "")),
        ],
    )
    fields(
        42,
        [
            ("X / m", meta.get("x", "")),
            ("Y / m", meta.get("y", "")),
            ("勘探日期", meta.get("date", "")),
        ],
    )
    edges = [10, 23, 45, 54, 67, 85, 104, 124, 141, content_right]
    titles = [
        "孔深 m",
        "岩性柱",
        "索引",
        "层号",
        "年代成因",
        "层底深 m",
        "层底标高 m",
        "层厚 m",
        "岩土名称及描述",
    ]
    for a, b, title in zip(edges[:-1], edges[1:], titles, strict=True):
        line(a, 52, a, base)
        label((a + b) / 2, 57, title, b - a, 2.8, True)
    line(10, start, right, start, 0.35)
    bottom = start + float(bands[-1].bottom) * factor
    tick = cfg.scale // 100
    for i in range(int(bands[-1].bottom / tick) + 1):
        y = start + i * tick * factor
        line(20, y, 23, y)
        if i and y < base - 1.5:
            label(15, y, str(i * tick), 9, 2.5)
    layout = []
    for bed in bands:
        lines = [bed.name or "岩性未填"]
        desc = bed.description
        n = int((content_right - 144) / 3.1)
        while desc:
            split = min(n, len(desc))
            if split < len(desc) and (desc[split] in "。，、；：）" or len(desc) - split < 3):
                split -= 3
            lines.append(desc[:split])
            desc = desc[split:]
        h = max(10, 5 * len(lines) + 3)
        layout.append((lines, h))
    remaining = sum(h for _, h in layout)
    if remaining > base - start:
        raise ValueError("Too many rows or long descriptions for one sheet")
    previous = float(start)
    for bed, (lines, h) in zip(bands, layout, strict=True):
        y = start + float(bed.top) * factor
        end = start + float(bed.bottom) * factor
        pattern = (
            cfg.legend.get(bed.name) if bed.row and bed.name else ("gap" if not bed.row else None)
        )
        ET.SubElement(
            svg,
            "rect",
            x="23",
            y=str(y),
            width="22",
            height=str(end - y),
            fill=f"url(#{pattern})" if pattern else "white",
        )
        line(23, y, 45, y)
        remaining -= h
        edge = min(max(previous + h, end), base - remaining)
        center = (previous + edge) / 2
        previous = edge
        line(45, (y + end) / 2, 54, center)
        line(54, previous, content_right, previous)

        def fmt(v: Decimal) -> str:
            return format(v.normalize(), "f")

        values = [
            bed.code,
            bed.age,
            fmt(bed.bottom),
            fmt(elev - bed.bottom) if elev is not None else "",
            fmt(bed.bottom - bed.top),
        ]
        for a, b, value in zip(edges[3:8], edges[4:9], values, strict=True):
            label((a + b) / 2, center, value, b - a, 2.95)
        for j, part in enumerate(lines):
            label(
                (141 + content_right) / 2,
                center + 5 * (j - (len(lines) - 1) / 2),
                part,
                content_right - 141,
                3.05,
                j == 0,
            )
    line(23, bottom, 45, bottom, 0.35)
    draw_tracks(svg, tracks, content_right, track_width, start, base, factor, line, label)
    label(
        width / 2,
        base + 5,
        "草稿仅供复核   /   空白花纹为未映射，交叉线为缺段   /   项目图例   /   按实际尺寸打印",
        width - 22,
        2.8,
    )
    label(
        width / 2,
        base + 14.5,
        "记录底深 "
        + format(bands[-1].bottom.normalize(), "f")
        + " m     ·     "
        + ("直孔，层底标高按孔口标高减孔深计算" if elev is not None else "未计算层底标高")
        + "     ·     缺失资料以横线表示",
        width - 22,
        2.8,
    )
    fields(
        base + 19,
        [
            ("勘察单位", cfg.organization),
            ("制图", ""),
            ("校核", ""),
            ("审核", ""),
            ("图号", cfg.drawing_no),
        ],
    )
    data = ET.tostring(svg, encoding="utf-8", xml_declaration=True)
    ET.fromstring(data)
    return data
