"""Lossless GeoPackage attribute reading."""

from pathlib import Path

import pandas as pd
import pyogrio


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
