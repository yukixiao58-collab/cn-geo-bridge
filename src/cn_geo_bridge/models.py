"""Structured results for coordinate cleaning, CASS conversion and encoding repair."""

from typing import Literal

from pydantic import BaseModel, Field


class CoordParseResult(BaseModel):
    """Original coordinate and its conversion or error."""

    raw: str
    via_llm: bool = False
    decimal_degrees: float | None
    format_detected: Literal["dd", "dms", "dm", "unparseable"]
    hemisphere: Literal["E", "W", "N", "S"] | None = None
    success: bool
    error: str | None = None


class CsvCleanRow(BaseModel):
    """One data record, numbered from one after the header."""

    row_index: int
    point_id: str
    via_llm: bool = False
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
    warnings: list[str] = Field(default_factory=list)


class McpCsvCleanReport(CsvCleanReport):
    """Full batch counts with a bounded preview of cleaned rows."""

    omitted_rows: int = 0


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


class McpCassBridgeReport(CassBridgeReport):
    """Full conversion counts with a bounded preview of rejected records."""

    omitted_errors: int = 0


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


class CrsPreflightReport(BaseModel):
    """Coordinate patterns, candidate CRSs and reprojection checks."""

    sample_count: int
    x_range: tuple[float, float]
    y_range: tuple[float, float]
    coordinate_kind: Literal[
        "geographic_degrees",
        "projected_8digit_zone",
        "projected_6digit_no_zone",
        "projected_other",
        "mixed_or_unknown",
    ]
    has_zone_prefix: bool
    detected_zone_numbers: list[int] = Field(default_factory=list)
    suggested_epsg_candidates: list[str] = Field(default_factory=list)
    in_china_bounds: bool
    gcj02_bd09_risk: bool
    legacy_datum_out_of_scope: bool
    requires_explicit_justification: bool
    ready_for_reprojection: bool
    warnings: list[str] = Field(default_factory=list)
    blocking_issues: list[str] = Field(default_factory=list)


class ColumnSummary(BaseModel):
    """Counts and up to three short examples from one field."""

    name: str
    non_null_count: int = 0
    null_count: int = 0
    sample_values: list[str] = Field(default_factory=list, max_length=3)


class CandidateColumns(BaseModel):
    """Header matches only. Survey axis conventions still require verification."""

    id_columns: list[str] = Field(default_factory=list)
    x_or_lon_columns: list[str] = Field(default_factory=list)
    y_or_lat_columns: list[str] = Field(default_factory=list)
    z_or_elevation_columns: list[str] = Field(default_factory=list)
    depth_columns: list[str] = Field(default_factory=list)


class TableInspectReport(BaseModel):
    """Read-only metadata, attribute summaries and a bounded row preview."""

    input_path: str
    file_format: Literal["csv", "xlsx", "dat", "gpkg", "shp"]
    detected_encoding: str | None = None
    encoding_confidence: float | None = None
    sheet_names: list[str] = Field(default_factory=list)
    active_sheet: str | None = None
    layer_names: list[str] = Field(default_factory=list)
    active_layer: str | None = None
    crs: str | None = None
    geometry_types: list[str] = Field(default_factory=list)
    row_count: int = 0
    total_columns: int = 0
    omitted_columns: int = 0
    samples_included: bool = True
    columns: list[ColumnSummary] = Field(default_factory=list)
    candidate_columns: CandidateColumns = Field(default_factory=CandidateColumns)
    preview_rows: list[dict[str, str | None]] = Field(default_factory=list, max_length=50)
    omitted_rows: int = 0
    warnings: list[str] = Field(default_factory=list)


class _ReprojectionReport(BaseModel):
    """Verified CRS pair and maximum XY residual in source units."""

    source_crs: str
    target_crs: str
    source_units: str
    target_units: str
    total_records: int
    max_roundtrip_error: float
    preflight: CrsPreflightReport
    warnings: list[str] = Field(default_factory=list)


class ReprojectFileReport(_ReprojectionReport):
    """Summary of one atomic export. Invalid records abort the whole export."""

    input_path: str
    output_path: str
    file_format: Literal["csv", "xlsx", "gpkg"]
    transformed_records: int
    failed_records: int = 0
    out_x_col: str | None
    out_y_col: str | None


class ReprojectCoordsResult(_ReprojectionReport):
    """Transformed XY pairs in input order."""

    transformed_coords: list[tuple[float, float]]


class IssueLocation(BaseModel):
    """Unified source reference shared across single-table and project QC tools."""

    source_file: str | None = None
    sheet: str | int | None = None
    source_row: int | None = Field(default=None, ge=1)
    data_row: int | None = Field(default=None, ge=1)
    column: str | None = None
    record_id: str | None = None


class QcIssue(BaseModel):
    """One finding, numbered from the first data record in its source."""

    row_index: int | None = Field(default=None, ge=1)
    record_id: str | None = None
    code: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    category: str | None = None
    severity: Literal["error", "warning"]
    message: str
    source: str | None = None
    location: IssueLocation | None = None


class _QcReport(BaseModel):
    """Counts cover the entire input, including issues omitted from MCP previews."""

    output_path: str | None = None
    error_count: int
    warning_count: int
    issue_counts: dict[str, int]
    issues: list[QcIssue]
    warnings: list[str] = Field(default_factory=list)


class _McpPagedFields(BaseModel):
    """Stateless pagination metadata for bounded MCP QC previews."""

    omitted_issues: int = 0
    total_issues: int = 0
    offset: int = 0
    next_offset: int | None = None
    next_cursor: str | None = None
    dataset_fingerprint: str | None = None


class SurveyPointQcReport(_QcReport):
    """Valid records may have warnings but no errors."""

    input_path: str
    file_format: Literal["csv", "xlsx", "dat", "gpkg"]
    total_records: int
    valid_records: int


class McpSurveyPointQcReport(SurveyPointQcReport, _McpPagedFields):
    """Survey results with bounded issue details."""


class BoreholeStrataQcReport(_QcReport):
    """Strata and optional collar checks with independent source row numbers."""

    strata_path: str
    collar_path: str | None = None
    borehole_count: int
    strata_row_count: int
    collar_row_count: int = 0


class McpBoreholeStrataQcReport(BoreholeStrataQcReport, _McpPagedFields):
    """Borehole results with bounded issue details."""


class CoordCompareReport(_QcReport):
    """Matches count unique IDs even when one of the measurements is invalid."""

    baseline_path: str
    new_path: str
    baseline_format: Literal["csv", "xlsx", "dat", "gpkg"]
    new_format: Literal["csv", "xlsx", "dat", "gpkg"]
    baseline_records: int
    new_records: int
    matched_count: int
    xy_compared_count: int
    z_compared_count: int
    added_count: int
    removed_count: int
    exceeding_tolerance_count: int
    max_planar_diff: float | None = None
    rmse_planar: float | None = None
    max_z_diff: float | None = None


class McpCoordCompareReport(CoordCompareReport, _McpPagedFields):
    """Comparison totals with bounded issue details."""


class PumpingTestQcReport(_QcReport):
    """Pumping, recovery and water-level table quality check summary."""

    input_path: str
    file_format: Literal["csv", "xlsx"]
    level_mode: Literal["elevation", "depth_to_water"]
    well_count: int
    total_records: int
    valid_records: int
    max_drawdown: float | None = None


class McpPumpingTestQcReport(PumpingTestQcReport, _McpPagedFields):
    """Pumping test results with bounded issue details."""


class GeotechLabQcReport(_QcReport):
    """Geotechnical laboratory physical-bound quality check summary."""

    input_path: str
    collar_path: str | None = None
    file_format: Literal["csv", "xlsx"]
    ratio_unit: Literal["percent", "fraction"] | None = None
    total_records: int
    valid_records: int
    checked_parameters: list[str]


class McpGeotechLabQcReport(GeotechLabQcReport, _McpPagedFields):
    """Geotechnical lab results with bounded issue details."""
