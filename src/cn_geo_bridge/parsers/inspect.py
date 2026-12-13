"""Read-only survey table inspection with bounded previews."""

import csv
import re
from collections.abc import Iterable, Sequence
from io import StringIO
from pathlib import Path

import geopandas as gpd
import openpyxl
import pandas as pd
import pyogrio

from ..models import ColumnSummary, TableInspectReport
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
    },
}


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
        token = re.sub(r"[\s_-]", "", name.casefold())
        token = re.sub(r"(?:[（(](?:m|米|°)[）)]|(?<=depth)m)$", "", token)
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


def inspect_table(
    input_path: str | Path,
    *,
    sheet_name: str | int = 0,
    source_encoding: str | None = None,
    layer: str | None = None,
    preview_rows: int = 5,
) -> TableInspectReport:
    """Inspect a table, one worksheet or one vector layer without writing files."""
    path = Path(input_path)
    fmt = path.suffix.lower()[1:]
    if fmt not in {"csv", "xlsx", "dat", "gpkg", "shp"}:
        raise ValueError("Expected a .csv, .xlsx, .dat, .gpkg or .shp file")
    if not 0 <= preview_rows <= 50:
        raise ValueError("preview_rows must be between 0 and 50")
    report = TableInspectReport(input_path=str(path), file_format=fmt)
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
        text = raw.decode(encoding).removeprefix("\ufeff")
        reader = csv.reader(StringIO(text, newline=""))
        _summarize(report, next(reader, []), reader, preview_rows)
    elif fmt == "xlsx":
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            report.sheet_names = book.sheetnames
            report.active_sheet = _worksheet(book, sheet_name)
            rows = book[report.active_sheet].iter_rows(values_only=True)
            _summarize(report, next(rows, ()), rows, preview_rows)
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
