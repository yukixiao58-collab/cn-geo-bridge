"""Public coordinate cleaning, CASS conversion and encoding repair API."""

from .hydrogeo import borehole_strata_check
from .llm import LLMConfig, clean_dirty_coords_with_fallback
from .models import (
    BoreholeStrataQcReport,
    CandidateColumns,
    CassBridgeReport,
    CassPoint,
    CassRowError,
    ColumnSummary,
    CoordParseResult,
    CrsPreflightReport,
    CsvCleanReport,
    CsvCleanRow,
    EncodingFixReport,
    QcIssue,
    ReprojectCoordsResult,
    ReprojectFileReport,
    SurveyPointQcReport,
    TableInspectReport,
)
from .parsers import clean_coords_csv, clean_coords_excel, clean_dirty_coords, inspect_table
from .parsers.cass import (
    cass_dat_bridge,
    format_cass_dat_line,
    parse_cass_dat_line,
    read_cass_dat,
)
from .parsers.encoding import detect_chinese_encoding, fix_cn_encoding
from .validators import (
    crs_preflight_check,
    crs_preflight_check_file,
    get_cached_transformer,
    reproject_coords,
    reproject_coords_file,
    survey_point_qc,
)

__all__ = [
    "borehole_strata_check",
    "BoreholeStrataQcReport",
    "QcIssue",
    "survey_point_qc",
    "SurveyPointQcReport",
    "reproject_coords_file",
    "ReprojectFileReport",
    "ReprojectCoordsResult",
    "CandidateColumns",
    "ColumnSummary",
    "TableInspectReport",
    "inspect_table",
    "LLMConfig",
    "clean_dirty_coords_with_fallback",
    "CrsPreflightReport",
    "crs_preflight_check",
    "crs_preflight_check_file",
    "get_cached_transformer",
    "reproject_coords",
    "CassBridgeReport",
    "CassPoint",
    "CassRowError",
    "cass_dat_bridge",
    "format_cass_dat_line",
    "parse_cass_dat_line",
    "read_cass_dat",
    "CoordParseResult",
    "CsvCleanReport",
    "CsvCleanRow",
    "clean_coords_csv",
    "clean_dirty_coords",
    "EncodingFixReport",
    "detect_chinese_encoding",
    "fix_cn_encoding",
    "clean_coords_excel",
]
