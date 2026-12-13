"""Structured results for coordinate cleaning, CASS conversion and encoding repair."""

from typing import Literal

from pydantic import BaseModel, Field


class CoordParseResult(BaseModel):
    """Original coordinate and its conversion or error."""

    raw: str
    decimal_degrees: float | None
    format_detected: Literal["dd", "dms", "dm", "unparseable"]
    hemisphere: Literal["E", "W", "N", "S"] | None = None
    success: bool
    error: str | None = None


class CsvCleanRow(BaseModel):
    """One data record, numbered from one after the header."""

    row_index: int
    point_id: str
    raw_lon: str
    raw_lat: str
    lon_dd: float | None
    lat_dd: float | None
    status: Literal["ok", "error"]
    error: str | None = None


class CsvCleanReport(BaseModel):
    """Batch totals and individual row outcomes."""

    input_path: str
    output_path: str
    total_rows: int
    cleaned_rows: int
    failed_rows: int
    rows: list[CsvCleanRow]


class CassPoint(BaseModel):
    """Survey point in CASS field order."""

    point_id: str
    code: str = ""
    easting: float
    northing: float
    elevation: float


class CassRowError(BaseModel):
    """Rejected source line or feature, numbered from one."""

    line_number: int
    raw_line: str
    error: str


class CassBridgeReport(BaseModel):
    """Conversion counts and rejected records."""

    input_path: str
    output_path: str
    direction: Literal["dat_to_csv", "dat_to_gpkg", "csv_to_dat", "gpkg_to_dat"]
    total_records: int
    converted_records: int
    failed_records: int
    crs: str | None = None
    errors: list[CassRowError] = Field(default_factory=list)


class EncodingFixReport(BaseModel):
    """Source encoding decision and exported attributes."""

    input_path: str
    output_path: str
    input_format: Literal["csv", "shp"]
    output_format: Literal["csv", "gpkg"]
    detected_encoding: str
    confidence: float
    output_encoding: str = "utf-8"
    row_count: int
    column_names: list[str]
    warnings: list[str] = Field(default_factory=list)
