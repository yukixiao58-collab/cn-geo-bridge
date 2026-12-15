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
import pyogrio
from openpyxl.utils import range_boundaries
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.xml.constants import SHEET_MAIN_NS

from ..models import ColumnSummary, TableInspectReport
from ._qc import (
    _csv_header,
    _merged_table,
    _worksheet,
    text,
    validate_header_args,
    warn_unused_merge_flag,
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


def _check_banner(
    report: TableInspectReport, header: Sequence[object], rows: Iterator[Sequence[object]]
) -> Iterable[Sequence[object]]:
    """Suggest a stronger header within the first 15 rows without consuming data."""
    labels = [label for label in map(text, header) if label]
    cues = ("工程名称", "项目名称", "记录表", "成果表")
    if len(labels) > 2 and not any(cue in label for label in labels for cue in cues):
        return rows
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
    return chain(sample, rows)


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


def _read_gpkg(path: Path, layer: str) -> tuple[pd.DataFrame, dict[str, str]]:
    """Retain feature keys and exact nullable survey IDs through GDAL and pandas."""
    info = pyogrio.read_info(path, layer=layer)
    frame = pyogrio.read_dataframe(path, layer=layer, fid_as_index=True)
    key = info["fid_column"]
    geometry = info["geometry_name"]
    options = {"FID": key, "GEOMETRY_NAME": geometry}
    # GeoPandas uses "geometry" internally, even if that is a real attribute.
    if geometry and (key == "geometry" or "geometry" in info["fields"]):
        frame = frame.rename_geometry(geometry)
        if "geometry" in info["fields"]:
            attributes = pyogrio.read_dataframe(
                path, layer=layer, columns=["geometry"], read_geometry=False, fid_as_index=True
            )
            frame["geometry"] = attributes["geometry"]
    # GDAL exposes nullable integers as floats, which can silently round long IDs.
    integers = [
        name
        for name, dtype in zip(info["fields"], info["dtypes"], strict=True)
        if dtype in ("int32", "int64") and frame[name].dtype.kind == "f"
    ]
    if integers:

        def quote(name: str) -> str:
            return '"' + name.replace('"', '""') + '"'

        fields = [f"CAST({quote(name)} AS TEXT) AS {quote(name)}" for name in integers]
        values = pyogrio.read_dataframe(
            path,
            sql=f"SELECT {quote(key)}, {', '.join(fields)} FROM {quote(layer)}",
            fid_as_index=True,
            read_geometry=False,
        )
        for name in integers:
            frame[name] = values[name].astype("Int64")
    return frame, options


def _headers(header: Sequence[object], report: TableInspectReport) -> None:
    """Give every preview field a distinct key and match common survey names."""
    names = ["" if h is None else str(h) for h in header]
    reserved = set(names)
    used = set()
    generic = explicit = False
    for index, name in enumerate(names, 1):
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


def _summarize(
    report: TableInspectReport,
    header: Sequence[object],
    rows: Iterable[Sequence[object]],
    limit: int,
) -> None:
    """Count all records, padding short rows without shifting any columns."""
    _headers(header, report)
    ragged = 0
    for row in rows:
        ragged += len(row) != len(header)
        preview = {}
        for index, column in enumerate(report.columns):
            value = row[index] if index < len(row) else None
            text = None if pd.isna(value) else str(value)
            if text is None or not text.strip():
                column.null_count += 1
                text = None
            else:
                column.non_null_count += 1
                text = text[:80]
                if len(column.sample_values) < 3:
                    column.sample_values.append(text)
            if report.row_count < limit:
                preview[column.name] = text
        if report.row_count < limit:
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
) -> TableInspectReport:
    """Inspect a table, one worksheet or one vector layer without writing files.

    For CSV and XLSX, header_row starts at one and header_rows spans one to
    five rows. Default inspection suggests possible banners without skipping them.
    """
    path = Path(input_path)
    fmt = path.suffix.lower()[1:]
    if fmt not in {"csv", "xlsx", "dat", "gpkg", "shp"}:
        raise ValueError("Expected a .csv, .xlsx, .dat, .gpkg or .shp file")
    validate_header_args(header_row, header_rows, suffix=path.suffix.lower())
    default_header = (header_row, header_rows) == (1, 1)
    if not 0 <= preview_rows <= 50:
        raise ValueError("preview_rows must be between 0 and 50")
    report = TableInspectReport(input_path=str(path), file_format=fmt)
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
        reader = csv.reader(StringIO(decoded, newline=""))
        header = _csv_header(reader, header_row, header_rows)
        if default_header:
            rows = _check_banner(report, header, reader)
        else:
            rows = (row for row in reader if any(map(text, row)))
        _summarize(report, header, rows, preview_rows)
    elif fmt == "xlsx":
        stream = default_header and not fill_merged_data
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
                values = ws.iter_rows(values_only=True)
                header = next(values, ())
            else:
                table = _merged_table(
                    ws,
                    header_row,
                    header_rows,
                    fill_merged_data=fill_merged_data,
                    warnings=report.warnings,
                )
                header, values = table.header, iter(table.rows)
            rows = _check_banner(report, header, values) if default_header else values
            _summarize(report, header, rows, preview_rows)
        finally:
            book.close()
    elif fmt == "dat":
        points, errors = read_cass_dat(path, encoding=encoding)
        if errors:
            report.warnings.append(f"Skipped {len(errors)} malformed CASS line(s).")
        records = ((p.point_id, p.code, p.easting, p.northing, p.elevation) for p in points)
        _summarize(report, ["id", "code", "E", "N", "Z"], records, preview_rows)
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
        )
    return report
