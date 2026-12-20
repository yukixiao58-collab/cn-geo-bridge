"""Read-only survey table inspection with bounded previews."""

import csv
import re
from collections.abc import Iterable, Iterator, Sequence
from io import StringIO
from itertools import chain, islice
from pathlib import Path
from xml.etree.ElementTree import iterparse

import geopandas as gpd
import openpyxl
import pandas as pd
from openpyxl.utils import range_boundaries
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.xml.constants import SHEET_MAIN_NS

from ..models import ColumnSummary, TableInspectReport
from ._gpkg import _read_gpkg
from ._qc import (
    _csv_header,
    _merged_table,
    _worksheet,
    check_csv_quotes,
    number,
    text,
    validate_header_args,
    warn_unused_merge_flag,
    worksheet_rows,
)
from .cass import read_cass_dat
from .encoding import _detect_source, _sidecar

_ALIASES = {
    "id_columns": {
        "id",
        "pointid",
        "pointno",
        "bhid",
        "holeid",
        "boreholeid",
        "编号",
        "点号",
        "测点号",
        "孔号",
        "钻孔编号",
        "勘探孔编号",
        "勘探点编号",
        "勘探点号",
        "试样编号",
        "样号",
        "测点编号",
        "点名",
        "井号",
        "holeno",
        "boreholeno",
        "钻孔号",
    },
    "x_or_lon_columns": {
        "x",
        "e",
        "lon",
        "lng",
        "long",
        "longitude",
        "easting",
        "经度",
        "东坐标",
        "x坐标",
    },
    "y_or_lat_columns": {"y", "n", "lat", "latitude", "northing", "纬度", "北坐标", "y坐标"},
    "z_or_elevation_columns": {
        "z",
        "h",
        "elev",
        "elevation",
        "altitude",
        "height",
        "高程",
        "标高",
        "海拔",
        "孔口标高",
        "孔口高程",
        "地面高程",
    },
    "depth_columns": {
        "depth",
        "topdepth",
        "bottomdepth",
        "totaldepth",
        "finaldepth",
        "深度",
        "采样深度",
        "孔深度",
        "终孔孔深",
        "层顶埋深",
        "层底埋深",
        "埋深",
        "孔深",
        "终孔深度",
        "层顶深度",
        "层底深度",
        "取土深度",
        "取样深度",
        "层厚",
        "静水位",
        "动水位",
        "降深",
    },
}


_HEADER_WORDS = set().union(
    *_ALIASES.values(),
    {
        "含水率",
        "界限含水率",
        "液限",
        "塑限",
        "塑性指数",
        "液性指数",
        "孔隙比",
        "抽水量",
        "流量",
        "水位",
        "时间",
        "观测时间",
    },
)


def _token(name: str) -> str:
    """Normalize separators and common unit suffixes for label matching only."""
    token = re.sub(r"[\s_-]", "", name.casefold())
    return re.sub(r"(?:[（(](?:m|米|°|%|％)[）)]|(?<=depth)m)$", "", token)


_SAFE_UNIT_RE = re.compile(
    r"^[(\[（]?(?:kn/m3|kn_per_m3|g/cm3|kg/m3|m3/h|m3h|l/s|mrl|mbd|mbrp|pct|"
    r"min|mins|h|s|mm|cm|m|米|分钟|度|%|％)[)\]）]?$",
    re.I,
)


def _looks_like_data_header(header: Sequence[object], *, merged_rows: int = 1) -> bool:
    """Detect headerless data rows or merged header bands embedding ordinary cell values."""
    non_empty = [text(v) for v in header if text(v)]
    if not non_empty:
        return False
    for v in non_empty:
        if number(v) is not None:
            return True
        if merged_rows > 1:
            parts = v.split()
            if len(parts) >= 2:
                for tok in parts[1:]:
                    if number(tok) is not None:
                        return True
                    if not _SAFE_UNIT_RE.fullmatch(tok) and _token(tok) not in _HEADER_WORDS:
                        return True
    return False


def _extra_header_rows_unsafe(band: Sequence[Sequence[object]]) -> bool:
    """Flag extra rows in header_rows>1 that look like ordinary data values."""
    if len(band) <= 1:
        return False
    first_row = band[0]
    for extra in band[1:]:
        for idx, cell in enumerate(extra):
            val = text(cell)
            if not val:
                continue
            above = text(first_row[idx]) if idx < len(first_row) else ""
            if val == above:
                continue
            if number(val) is not None:
                return True
            if not _SAFE_UNIT_RE.fullmatch(val) and _token(val) not in _HEADER_WORDS:
                return True
    return False


def _looks_like_banner_row(header: Sequence[object]) -> bool:
    """Detect sparse or merged title/metadata banners such as '项目名称：SECRET-SITE'."""
    labels = [text(v) for v in header if text(v)]
    distinct = set(labels)
    if not distinct or len(distinct) > 2:
        return False
    cues = ("工程名称", "项目名称", "工程编号", "记录表", "成果表", "一览表", "汇总表")
    return any(
        (":" in label or "：" in label or any(cue in label for cue in cues)) for label in distinct
    )


def _check_banner(
    report: TableInspectReport,
    header: Sequence[object],
    rows: Iterator[Sequence[object]],
) -> tuple[Iterable[Sequence[object]], bool]:
    """Suggest a stronger header within the first 15 rows without consuming data."""
    labels = [label for label in map(text, header) if label]
    cues = ("工程名称", "项目名称", "记录表", "成果表")
    if len(labels) > 2 and not any(cue in label for label in labels for cue in cues):
        return rows, False
    best = len(_HEADER_WORDS.intersection(map(_token, labels)))
    probable = None
    sample = list(islice(rows, 14))
    for index, row in enumerate(sample, 2):
        names = {v.strip() for v in row if isinstance(v, str) and v.strip()}
        if len(names) < 3:
            continue
        score = len(_HEADER_WORDS.intersection(map(_token, names)))
        if score > best:
            best, probable = score, index
    if probable is not None:
        report.warnings.append(
            "Row 1 looks like a title/metadata banner; detected probable table header "
            f"at row {probable}. Re-run with header_row={probable}."
        )
    return chain(sample, rows), probable is not None or _looks_like_banner_row(header)


def _layer_names(path: Path, layer: str | None) -> tuple[list[str], str]:
    """Select a layer explicitly so GDAL never silently switches layers."""
    names = gpd.list_layers(path)["name"].tolist()
    if not names:
        raise ValueError("No layers found")
    if layer is None:
        layer = names[0]
    if layer not in names:
        raise ValueError(f"Unknown layer: {layer}")
    return names, layer


def _headers(header: Sequence[object], report: TableInspectReport, max_columns: int) -> int:
    """Give every preview field a distinct key and match common survey names."""
    names = ["" if h is None else str(h) for h in header]
    report.total_columns = len(names)
    kept = min(len(names), max_columns)
    report.omitted_columns = len(names) - kept
    if report.omitted_columns:
        report.warnings.append(
            f"Table has {len(names)} columns; showing first {kept} "
            f"({report.omitted_columns} omitted). Raise max_columns to inspect more."
        )
    reserved = set(names[:kept])
    used = set()
    generic = explicit = False
    for index, name in enumerate(names[:kept], 1):
        blank = not name.strip()
        base = f"column_{index}" if blank else name
        key = base
        number = 2
        while key in used or (key != name and key in reserved):
            key = f"{base}_{number}"
            number += 1
        if blank or key != name:
            reason = "Blank" if blank else "Duplicate"
            report.warnings.append(f"{reason} header at column {index}. Preview uses {key}.")
        used.add(key)
        report.columns.append(ColumnSummary(name=key))
        token = _token(name)
        for field, aliases in _ALIASES.items():
            if token in aliases:
                getattr(report.candidate_columns, field).append(key)
                if field in ("x_or_lon_columns", "y_or_lat_columns"):
                    if token in {"x", "y", "x坐标", "y坐标"}:
                        generic = True
                    else:
                        explicit = True
    if generic and not explicit:
        report.warnings.append(
            "Chinese surveying often uses X=Northing, Y=Easting. Verify axis order."
        )
    return kept


def _summarize(
    report: TableInspectReport,
    header: Sequence[object],
    rows: Iterable[Sequence[object]],
    limit: int,
    *,
    include_samples: bool = True,
    max_columns: int = 100,
) -> None:
    """Count all records, padding short rows without shifting any columns."""
    _headers(header, report, max_columns)
    effective_limit = limit if include_samples else 0
    ragged = 0
    for row in rows:
        ragged += len(row) != len(header)
        preview = {}
        for index, column in enumerate(report.columns):
            value = row[index] if index < len(row) else None
            cell_text = None if pd.isna(value) else str(value)
            if cell_text is None or not cell_text.strip():
                column.null_count += 1
                cell_text = None
            else:
                column.non_null_count += 1
                if include_samples:
                    cell_text = cell_text[:80]
                    if len(column.sample_values) < 3:
                        column.sample_values.append(cell_text)
            if report.row_count < effective_limit:
                preview[column.name] = cell_text
        if report.row_count < effective_limit:
            report.preview_rows.append(preview)
        report.row_count += 1
    report.omitted_rows = report.row_count - len(report.preview_rows)
    if ragged:
        report.warnings.append(
            f"{ragged} ragged row(s). Missing fields count as null, extra fields are ignored."
        )


def _has_data_merges(ws: Worksheet | ReadOnlyWorksheet, first_data_row: int) -> bool:
    """Check for merges strictly inside data rows without loading a second workbook."""
    if isinstance(ws, Worksheet):
        return any(area.min_row >= first_data_row for area in ws.merged_cells.ranges)
    # ReadOnlyWorksheet omits merge metadata. Scan just its XML, discarding cell data.
    merge_tag = f"{{{SHEET_MAIN_NS}}}mergeCell"
    with ws._get_source() as source:
        for _, element in iterparse(source):
            if element.tag == merge_tag:
                _, start_row, _, _ = range_boundaries(element.attrib["ref"])
                if start_row >= first_data_row:
                    return True
            element.clear()
    return False


def inspect_table(
    input_path: str | Path,
    *,
    sheet_name: str | int = 0,
    source_encoding: str | None = None,
    layer: str | None = None,
    preview_rows: int = 5,
    header_row: int = 1,
    header_rows: int = 1,
    fill_merged_data: bool = False,
    include_samples: bool = True,
    max_columns: int = 100,
) -> TableInspectReport:
    """Inspect a table, one worksheet or one vector layer without writing files.

    For CSV and XLSX, header_row starts at one and header_rows spans one to
    five rows. Set include_samples=False to omit both preview_rows and per-column
    sample values for confidential datasets.
    """
    path = Path(input_path)
    fmt = path.suffix.lower()[1:]
    if fmt not in {"csv", "xlsx", "dat", "gpkg", "shp"}:
        raise ValueError("Expected a .csv, .xlsx, .dat, .gpkg or .shp file")
    validate_header_args(header_row, header_rows, suffix=path.suffix.lower())
    if type(include_samples) is not bool:
        raise ValueError("include_samples must be a strict boolean (true or false)")
    if type(max_columns) is not int or not 1 <= max_columns <= 500:
        raise ValueError("max_columns must be an integer between 1 and 500")
    default_header = (header_row, header_rows) == (1, 1)
    if type(preview_rows) is not int or not 0 <= preview_rows <= 50:
        raise ValueError("preview_rows must be between 0 and 50")
    report = TableInspectReport(
        input_path=str(path), file_format=fmt, samples_included=include_samples
    )
    warn_unused_merge_flag(fill_merged_data, report.warnings, path)
    if fmt in {"csv", "dat", "shp"}:
        if fmt == "shp":
            for ext in (".dbf", ".shx"):
                if not _sidecar(path, ext).is_file():
                    raise FileNotFoundError(_sidecar(path, ext))
            for ext in (".cpg", ".prj"):
                if not _sidecar(path, ext).is_file():
                    report.warnings.append(f"Missing {ext} sidecar.")
            raw = None
        else:
            raw = path.read_bytes()
        encoding, confidence, notes = _detect_source(path, source_encoding, raw)
        report.detected_encoding = encoding
        report.encoding_confidence = confidence
        report.warnings.extend(notes)

    if fmt == "csv":
        decoded = raw.decode(encoding).removeprefix("\ufeff")
        if not include_samples:
            check_csv_quotes(decoded)
        reader = csv.reader(StringIO(decoded, newline=""), strict=not include_samples)
        unsafe_band = False
        if not include_samples and header_rows > 1:
            band_reader = csv.reader(StringIO(decoded, newline=""), strict=True)
            for _ in range(header_row - 1):
                if next(band_reader, None) is None:
                    break
            unsafe_band = _extra_header_rows_unsafe(list(islice(band_reader, header_rows)))
        header = _csv_header(reader, header_row, header_rows)
        is_banner = False
        if default_header:
            rows, is_banner = _check_banner(report, header, reader)
        else:
            rows = (row for row in reader if any(map(text, row)))
        if not include_samples and (
            is_banner
            or unsafe_band
            or _looks_like_banner_row(header)
            or _looks_like_data_header(header, merged_rows=header_rows)
        ):
            header = [f"redacted_column_{i}" for i in range(1, len(header) + 1)]
            report.warnings.append(
                "Header row looked like a banner or data record and was redacted "
                "because include_samples=false."
            )
        _summarize(
            report,
            header,
            rows,
            preview_rows,
            include_samples=include_samples,
            max_columns=max_columns,
        )
    elif fmt == "xlsx":
        stream = default_header and not fill_merged_data
        try:
            book = openpyxl.load_workbook(path, read_only=stream, data_only=True)
            try:
                report.sheet_names = book.sheetnames
                report.active_sheet = _worksheet(book, sheet_name)
                ws = book[report.active_sheet]
                if not fill_merged_data and _has_data_merges(ws, header_row + header_rows):
                    report.warnings.append(
                        "Detected merged cells in XLSX data rows; re-run with "
                        "fill_merged_data=true to propagate merged anchor values."
                    )
                if stream:
                    raw_rows = worksheet_rows(ws)
                    header = next(raw_rows, ())
                    values = (row + (None,) * (len(header) - len(row)) for row in raw_rows)
                else:
                    table = _merged_table(
                        ws,
                        header_row,
                        header_rows,
                        fill_merged_data=fill_merged_data,
                        warnings=report.warnings,
                    )
                    header, values = table.header, iter(table.rows)
                is_banner = False
                unsafe_band = False
                if not include_samples and header_rows > 1 and not stream:
                    raw_band = [
                        [ws.cell(r, c).value for c in range(1, max(1, len(header)) + 1)]
                        for r in range(header_row, header_row + header_rows)
                    ]
                    unsafe_band = _extra_header_rows_unsafe(raw_band)
                if default_header:
                    rows, is_banner = _check_banner(report, header, values)
                else:
                    rows = values
                if not include_samples and (
                    is_banner
                    or unsafe_band
                    or _looks_like_banner_row(header)
                    or _looks_like_data_header(header, merged_rows=header_rows)
                ):
                    header = [f"redacted_column_{i}" for i in range(1, len(header) + 1)]
                    report.warnings.append(
                        "Header row looked like a banner or data record and was redacted "
                        "because include_samples=false."
                    )
                _summarize(
                    report,
                    header,
                    rows,
                    preview_rows,
                    include_samples=include_samples,
                    max_columns=max_columns,
                )
            finally:
                book.close()
        except (ValueError, TypeError) as exc:
            if not include_samples and not str(exc).startswith(
                ("Invalid worksheet", "Unknown worksheet", "header_row", "header_rows")
            ):
                raise ValueError(
                    "Malformed spreadsheet cell encountered (details redacted when "
                    "include_samples=false)."
                ) from None
            raise
    elif fmt == "dat":
        points, errors = read_cass_dat(path, encoding=encoding)
        if errors:
            report.warnings.append(f"Skipped {len(errors)} malformed CASS line(s).")
        records = ((p.point_id, p.code, p.easting, p.northing, p.elevation) for p in points)
        _summarize(
            report,
            ["id", "code", "E", "N", "Z"],
            records,
            preview_rows,
            include_samples=include_samples,
            max_columns=max_columns,
        )
    else:
        if fmt == "gpkg":
            report.layer_names, report.active_layer = _layer_names(path, layer)
            frame, _ = _read_gpkg(path, report.active_layer)
        else:
            frame = gpd.read_file(path, engine="pyogrio", encoding=encoding)
        if isinstance(frame, gpd.GeoDataFrame):
            report.crs = frame.crs.to_string() if frame.crs else None
            report.geometry_types = sorted(frame.geom_type.dropna().unique())
            frame = frame.drop(columns=frame.geometry.name)
        _summarize(
            report,
            list(frame.columns),
            frame.itertuples(index=False, name=None)
            if len(frame.columns)
            else (() for _ in frame.index),
            preview_rows,
            include_samples=include_samples,
            max_columns=max_columns,
        )
    return report
