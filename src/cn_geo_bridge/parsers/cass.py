"""Convert headerless Southern CASS points without changing coordinates."""

import csv
import math
import os
import warnings
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from ..models import CassBridgeReport, CassPoint, CassRowError

_Records = tuple[list[CassPoint], list[CassRowError]]
_HEADER = ["id", "code", "E", "N", "Z"]


def _number(value: float) -> str:
    """Expand the round-trip float representation to plain decimal."""
    if not math.isfinite(value):
        raise ValueError("E, N and Z must be finite")
    text = format(Decimal(str(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_cass_dat_line(point: CassPoint) -> str:
    """Return one validated CASS record without a line ending."""
    if not point.point_id.strip():
        raise ValueError("Missing point ID")
    for field in (point.point_id, point.code):
        if any(char in field for char in ",\r\n"):
            raise ValueError("ID and code cannot contain commas or line breaks")
    return ",".join(
        [
            point.point_id.strip(),
            point.code.strip(),
            _number(point.easting),
            _number(point.northing),
            _number(point.elevation),
        ]
    )


def _point(identifier: str, code: str, e: str, n: str, z: str) -> CassPoint:
    """Validate imported fields before any output is opened."""
    point = CassPoint(
        point_id=identifier, code=code, easting=float(e), northing=float(n), elevation=float(z)
    )
    format_cass_dat_line(point)
    return point


def parse_cass_dat_line(line: str, line_number: int = 1) -> CassPoint:
    """Parse exactly ID,code,E,N,Z, including the empty code field."""
    fields = [part.strip() for part in line.split(",")]
    if len(fields) != 5:
        raise ValueError(f"Line {line_number}: expected 5 fields (ID,code,E,N,Z)")
    try:
        return _point(*fields)
    except ValueError as exc:
        raise ValueError(f"Line {line_number}: {exc}") from exc


def _decode(path: Path, encoding: str | None = None) -> str:
    data = path.read_bytes()
    if encoding is not None:
        return data.decode(encoding)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030")


def read_cass_dat(
    input_path: str | Path, *, encoding: str | None = None
) -> tuple[list[CassPoint], list[CassRowError]]:
    """Collect valid points and errors with physical line numbers."""
    points, errors = [], []
    for number, line in enumerate(StringIO(_decode(Path(input_path), encoding), newline=None), 1):
        raw = line.removesuffix("\n")
        if not raw.strip():
            continue
        try:
            points.append(parse_cass_dat_line(raw, number))
        except ValueError as exc:
            errors.append(CassRowError(line_number=number, raw_line=raw, error=str(exc)))
    return points, errors


def _read_csv(source: Path, identifier: str, code: str, e: str, n: str, z: str) -> _Records:
    """Keep quoted fields intact until they pass CASS validation."""
    if len({identifier, code, e, n, z}) != 5:
        raise ValueError("CASS ID, code, E, N and Z require distinct columns")
    lines = StringIO(_decode(source), newline="").readlines()
    reader = csv.reader(lines)
    header = next(reader, [])
    if len(set(header)) != len(header) or not {identifier, e, n, z}.issubset(header):
        raise ValueError(f"Expected unique CSV headers including {identifier}, {e}, {n}, {z}")
    points, errors = [], []
    start = reader.line_num
    for fields in reader:
        number = start + 1
        start = reader.line_num
        if not fields:
            continue
        try:
            row = dict(zip(header, fields, strict=True))
            points.append(_point(row[identifier], row.get(code, ""), row[e], row[n], row[z]))
        except ValueError as exc:
            raw = "".join(lines[number - 1 : start]).rstrip("\r\n")
            errors.append(CassRowError(line_number=number, raw_line=raw, error=str(exc)))
    return points, errors


def _attribute(value: object) -> str:
    return "" if pd.isna(value) else str(value)


def _read_gpkg(
    source: Path, identifier: str, code: str, z: str
) -> tuple[list[CassPoint], list[CassRowError], str | None]:
    """Read the first layer, preferring geometry Z over an attribute."""
    if len({identifier, code, z}) != 3:
        raise ValueError("CASS ID, code and Z require distinct columns")
    frame = gpd.read_file(source)
    if identifier not in frame.columns:
        raise ValueError(f"Missing GeoPackage ID column: {identifier}")
    points, errors = [], []
    for number, row in enumerate(frame.to_dict("records"), 1):
        try:
            geom = row.get("geometry")
            if not isinstance(geom, Point) or geom.is_empty:
                raise ValueError("Expected a non-empty Point geometry")
            height = str(geom.z) if geom.has_z else _attribute(row.get(z))
            if not height.strip():
                raise ValueError(f"2D Point requires a finite {z} value")
            points.append(
                _point(
                    _attribute(row[identifier]),
                    _attribute(row.get(code)),
                    str(geom.x),
                    str(geom.y),
                    height,
                )
            )
        except ValueError as exc:
            errors.append(CassRowError(line_number=number, raw_line=str(row), error=str(exc)))
    return points, errors, frame.crs.to_string() if frame.crs is not None else None


def _write_gpkg(path: Path, points: list[CassPoint], crs: str | None, layer: str) -> None:
    """Store 3D geometry and retain the original coordinate attributes."""
    rows = [(p.point_id, p.code, p.easting, p.northing, p.elevation) for p in points]
    geometry = [Point(p.easting, p.northing, p.elevation) for p in points]
    frame = gpd.GeoDataFrame(rows, columns=_HEADER, geometry=geometry, crs=crs)
    if frame.empty:
        frame = frame.astype({"E": float, "N": float, "Z": float})
    with warnings.catch_warnings():
        if crs is None:
            # Unknown CRS is intentional. Do not assign a default projection.
            warnings.filterwarnings(
                "ignore", message="'crs' was not provided.*", category=UserWarning
            )
        frame.to_file(
            path, driver="GPKG", layer=layer, index=False, engine="pyogrio", geometry_type="Point Z"
        )


def cass_dat_bridge(
    input_path: str | Path,
    output_path: str | Path,
    *,
    crs: str | None = None,
    strict: bool = True,
    overwrite: bool = False,
    id_col: str = "id",
    code_col: str = "code",
    e_col: str = "E",
    n_col: str = "N",
    z_col: str = "Z",
    layer: str = "cass_points",
) -> CassBridgeReport:
    """Convert one file, publishing a separate output only after validation."""
    source, target = Path(input_path), Path(output_path)
    if source.resolve() == target.resolve() or (target.exists() and target.samefile(source)):
        raise ValueError("Input and output must be different files")
    src, dst = source.suffix.lower(), target.suffix.lower()
    if (src, dst) not in {(".dat", ".csv"), (".dat", ".gpkg"), (".csv", ".dat"), (".gpkg", ".dat")}:
        raise ValueError(f"Unsupported conversion: {src} to {dst}")
    if target.exists() and not overwrite:
        raise FileExistsError(target)

    reported_crs = crs if dst == ".gpkg" else None
    if src == ".dat":
        points, errors = read_cass_dat(source)
    elif src == ".csv":
        points, errors = _read_csv(source, id_col, code_col, e_col, n_col, z_col)
    else:
        points, errors, reported_crs = _read_gpkg(source, id_col, code_col, z_col)
    if errors and strict:
        first = errors[0]
        raise ValueError(
            f"{len(errors)} invalid record(s), first at {first.line_number}: {first.error}"
        )

    report = CassBridgeReport(
        input_path=str(source),
        output_path=str(target),
        direction=f"{src[1:]}_to_{dst[1:]}",
        total_records=len(points) + len(errors),
        converted_records=len(points),
        failed_records=len(errors),
        crs=reported_crs,
        errors=errors,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / ("points" + dst)
        if dst == ".gpkg":
            _write_gpkg(staged, points, crs, layer)
        else:
            with staged.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                if dst == ".csv":
                    writer.writerow(_HEADER)
                for point in points:
                    line = format_cass_dat_line(point)
                    if dst == ".csv":
                        writer.writerow(line.split(","))
                    else:
                        stream.write(line + "\n")
        if overwrite:
            os.replace(staged, target)
        elif os.name == "nt":
            os.rename(staged, target)  # Windows refuses to replace an existing target.
        else:
            os.link(staged, target)  # Exclusive publication even if another writer raced us.
    return report
