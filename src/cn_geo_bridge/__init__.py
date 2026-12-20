"""Public coordinate cleaning, CASS conversion and encoding repair API."""

from .hydrogeo import borehole_strata_check, geotech_lab_check, pumping_test_check
from .hydrogeo.engineering import EngineeringLog
from .hydrogeo.log import LogReport, borehole_log
from .hydrogeo.project import Project, ProjectReport, project_check
from .llm import LLMConfig, clean_dirty_coords_with_fallback
from .models import (
    BoreholeStrataQcReport,
    CandidateColumns,
    CassBridgeReport,
    CassPoint,
    CassRowError,
    ColumnSummary,
    CoordCompareReport,
    CoordParseResult,
    CrsPreflightReport,
    CsvCleanReport,
    CsvCleanRow,
    EncodingFixReport,
    GeotechLabQcReport,
    PumpingTestQcReport,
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
from .parsers.recognition import detect_geology_table, suggest_column_mapping
from .validators import (
    coord_compare,
    crs_preflight_check,
    crs_preflight_check_file,
    get_cached_transformer,
    reproject_coords,
    reproject_coords_file,
    survey_point_qc,
)

__all__ = [
    "detect_geology_table",
    "suggest_column_mapping",
    "coord_compare",
    "CoordCompareReport",
    "pumping_test_check",
    "PumpingTestQcReport",
    "geotech_lab_check",
    "Project",
    "ProjectReport",
    "project_check",
    "borehole_log",
    "LogReport",
    "EngineeringLog",
    "GeotechLabQcReport",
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
