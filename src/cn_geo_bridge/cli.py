"""Command-line interface for local files and the MCP server."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, get_args

from .hydrogeo import (
    borehole_strata_check,
    discover_geology_project,
    geotech_lab_check,
    pumping_test_check,
)
from .hydrogeo.engineering import EngineeringLog
from .hydrogeo.log import borehole_log
from .hydrogeo.project import project_check
from .llm import LLMConfig, clean_coordinates
from .parsers import inspect_table
from .parsers.cass import cass_dat_bridge
from .parsers.encoding import fix_cn_encoding
from .parsers.recognition import detect_geology_table, suggest_column_mapping
from .validators import (
    coord_compare,
    crs_preflight_check_file,
    reproject_coords_file,
    survey_point_qc,
)

ProfileName = Literal["core", "gis", "hydrogeo", "all"]


def add_profile_argument(parser: argparse.ArgumentParser) -> None:
    """Validate the process default only when no explicit profile is supplied."""
    profiles = get_args(ProfileName)

    def validate(value: str) -> str:
        if value not in profiles:
            raise argparse.ArgumentTypeError(f"Invalid profile {value!r}. Choose from {profiles}")
        return value

    parser.add_argument(
        "--profile",
        type=validate,
        choices=profiles,
        default=os.environ.get("CN_GEO_MCP_PROFILE", "core"),
        help="Override CN_GEO_MCP_PROFILE (default core)",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cn-geo-bridge", description="Local survey data tools")
    commands = parser.add_subparsers(dest="command", required=True)
    log = commands.add_parser("borehole-log", help="Draw one borehole to a new SVG")
    log.add_argument("input_path")
    log.add_argument("output_path")
    log.add_argument("--bh-id", required=True)
    log.add_argument("--source-encoding")
    log.add_argument("--engineering", type=Path, help="Chinese engineering draft JSON")
    log.add_argument("--fill-merged-data", action="store_true")
    sheets = log.add_mutually_exclusive_group()
    sheets.add_argument(
        "--sheet-name", dest="sheet_name", default=0, help="Exact title including digits"
    )
    sheets.add_argument("--sheet-index", dest="sheet_name", type=int, default=0)
    sheets.add_argument(
        "--sheet",
        dest="sheet_name",
        default=0,
        type=lambda s: int(s) if s.isdecimal() and str(int(s)) == s else s,
    )
    for col in ("bh_id", "top_depth", "bottom_depth", "lithology"):
        log.add_argument("--" + col.replace("_", "-") + "-col", default=col)
    qc = commands.add_parser("project-check", help="Join local tables using project.json")
    qc.add_argument("project_dir")
    qc.add_argument("--depth-tolerance", type=float, default=1e-4)
    qc.add_argument("--detail-limit", type=int)
    qc.add_argument("--offset", type=int, default=0)
    qc.add_argument("--cursor")
    qc.add_argument("--issue-code")
    qc.add_argument("--record-id")
    discover = commands.add_parser(
        "discover-project", help="Scan a local folder and suggest project_check mapping"
    )
    discover.add_argument("project_dir")
    discover.add_argument("--max-files", type=int, default=50)
    discover.add_argument("--max-sheets-per-workbook", type=int, default=20)
    discover.add_argument("--source-encoding")
    clean = commands.add_parser("clean-coords", help="Parse --raw or clean a CSV/XLSX file")
    clean.add_argument("input_path", nargs="?")
    clean.add_argument("output_path", nargs="?")
    clean.add_argument("--raw", help="One DD, DM or DMS value instead of file paths")
    clean.add_argument("--lon-col", default="lon")
    clean.add_argument("--lat-col", default="lat")
    clean.add_argument("--id-col", default="id")
    clean.add_argument(
        "--llm-fallback",
        dest="use_llm_fallback",
        action="store_true",
        help="Send unrecognized text to the configured endpoint",
    )
    clean.add_argument("--llm-base-url")
    clean.add_argument("--llm-api-key")
    clean.add_argument("--llm-model")

    cass = commands.add_parser("cass-bridge", help="Convert DAT to/from CSV or GPKG")
    cass.add_argument("input_path")
    cass.add_argument("output_path")
    cass.add_argument("--crs")
    cass.add_argument(
        "--no-strict",
        dest="strict",
        action="store_false",
        help="Skip rejected records and list them in the report",
    )
    cass.add_argument("--layer", default="cass_points")
    for column in ("id", "code", "E", "N", "Z"):
        cass.add_argument(f"--{column.lower()}-col", default=column)

    fix = commands.add_parser("fix-encoding", help="Transcode CSV or export SHP attributes")
    fix.add_argument("input_path")
    fix.add_argument("output_path", nargs="?")
    fix.add_argument("--source-encoding")
    fix.add_argument("--layer")
    inspect = commands.add_parser(
        "inspect-table", help="Preview table or vector attributes read-only"
    )
    inspect.add_argument("input_path")
    inspect.add_argument("--preview-rows", type=int, default=5, help="Preview 0 to 50 rows")
    inspect.add_argument(
        "--no-samples",
        dest="include_samples",
        action="store_false",
        help="Omit preview rows and column sample values for confidential data",
    )
    inspect.add_argument(
        "--max-columns", type=int, default=100, help="Maximum columns to summarize (1-500)"
    )
    inspect.add_argument("--source-encoding")
    inspect.add_argument("--layer")

    for name in ("detect-geology-table", "suggest-column-mapping"):
        recognition = commands.add_parser(
            name, help="Recognize one CSV/XLSX header without running QC"
        )
        recognition.add_argument("input_path")
        recognition.add_argument(
            "--sheet", dest="sheet_name", default=0, type=lambda s: int(s) if s.isdecimal() else s
        )
        recognition.add_argument("--source-encoding")
        recognition.add_argument("--header-row", type=int)
        recognition.add_argument("--header-rows", type=int)
        recognition.add_argument("--detail-limit", type=int, default=50)

    project = commands.add_parser("reproject", help="Reproject CSV, XLSX or GPKG after CRS checks")
    project.add_argument("input_path")
    project.add_argument("output_path")
    project.add_argument("--source-crs", required=True)
    project.add_argument("--out-x-col", default="x_reproj")
    project.add_argument("--out-y-col", default="y_reproj")
    project.add_argument("--layer")

    survey = commands.add_parser("survey-qc", help="Check survey IDs, coordinates and elevations")
    survey.add_argument("input_path", help="CSV, XLSX, CASS DAT or GeoPackage")
    survey.add_argument("--id-col", default="id")
    survey.add_argument("--x-col", default="lon")
    survey.add_argument("--y-col", default="lat")
    survey.add_argument("--z-col")
    survey.add_argument("--layer")
    survey.add_argument(
        "--coord-tolerance", type=float, default=1e-6, help="XY distance in input units"
    )
    for axis in "xyz":
        survey.add_argument(f"--min-{axis}", type=float)
        survey.add_argument(f"--max-{axis}", type=float)

    borehole = commands.add_parser("borehole-check", help="Check strata and optional collars")
    borehole.add_argument("strata_path", help="CSV or XLSX strata table")
    borehole.add_argument("--collar-path", "--collar", help="Collar table, possibly the same XLSX")
    for table in ("strata", "collar"):
        borehole.add_argument(
            f"--{table}-sheet",
            f"--{table}-sheet-name",
            dest=f"{table}_sheet_name",
            default=0,
            type=lambda s: int(s) if s.isdecimal() else s,
        )
        borehole.add_argument(f"--{table}-header-row", type=int, default=1)
        borehole.add_argument(f"--{table}-header-rows", type=int, default=1)
    borehole.add_argument("--bh-id-col", default="bh_id")
    borehole.add_argument("--top-depth-col", default="top_depth")
    borehole.add_argument("--bottom-depth-col", default="bottom_depth")
    borehole.add_argument("--thickness-col")
    for name in (
        "lithology",
        "collar-elev",
        "top-elev",
        "bottom-elev",
        "final-depth",
        "collar-bh-id",
        "collar-x",
        "collar-y",
        "collar-table-elev",
        "collar-final-depth",
    ):
        borehole.add_argument(f"--{name}-col")
    borehole.add_argument(
        "--depth-tolerance", type=float, default=1e-4, help="Depth tolerance in m"
    )
    borehole.add_argument(
        "--elev-tolerance", type=float, default=0.01, help="Elevation tolerance in m"
    )

    compare = commands.add_parser("coord-compare", help="Compare two survey coordinate epochs")
    compare.add_argument("baseline_path", help="Baseline CSV, XLSX, CASS DAT or point GPKG")
    compare.add_argument("new_path", help="Comparison CSV, XLSX, CASS DAT or point GPKG")
    compare.add_argument("--id-col", default="id")
    compare.add_argument("--x-col", default="lon")
    compare.add_argument("--y-col", default="lat")
    compare.add_argument("--z-col")
    compare.add_argument("--new-id-col")
    compare.add_argument("--new-x-col")
    compare.add_argument("--new-y-col")
    compare.add_argument("--new-z-col")
    for side in ("baseline", "new"):
        compare.add_argument(
            f"--{side}-sheet",
            f"--{side}-sheet-name",
            dest=f"{side}_sheet_name",
            default=0,
            type=lambda s: int(s) if s.isdecimal() else s,
        )
        compare.add_argument(f"--{side}-header-row", type=int, default=1)
        compare.add_argument(f"--{side}-header-rows", type=int, default=1)
        compare.add_argument(f"--{side}-layer")
    compare.add_argument("--xy-tolerance", type=float, default=0.05)
    compare.add_argument("--z-tolerance", type=float, default=0.05)
    compare.add_argument("--no-z-tolerance", dest="z_tolerance", action="store_const", const=None)

    pumping = commands.add_parser(
        "pumping-check", help="Check pumping/recovery and water-level tables"
    )
    pumping.add_argument("input_path", help="CSV or XLSX pumping/water-level table")
    pumping.add_argument(
        "--level-mode",
        required=True,
        choices=("elevation", "depth_to_water"),
        help="Water level convention: elevation (s=H0-H) or depth_to_water (s=D-D0)",
    )
    pumping.add_argument("--time-col", default="time_min")
    pumping.add_argument("--level-col", default="water_level")
    for name in ("well-id", "stage", "static-level", "drawdown", "discharge"):
        pumping.add_argument(f"--{name}-col")
    pumping.add_argument("--static-level", type=float)
    pumping.add_argument("--drawdown-tolerance", type=float, default=0.01)
    pumping.add_argument("--unit-jump-threshold", type=float, default=100.0)

    geotech = commands.add_parser(
        "geotech-check", help="Check geotechnical laboratory index tables"
    )
    geotech.add_argument("input_path", help="CSV or XLSX geotechnical lab table")
    geotech.add_argument(
        "--ratio-unit",
        default=None,
        choices=("percent", "fraction"),
        help="Required when mapping w, wL, wP or Sr: percent or fraction",
    )
    sample_id = geotech.add_mutually_exclusive_group()
    sample_id.add_argument(
        "--sample-id-col",
        default=argparse.SUPPRESS,
        help="Sample ID column (default sample_id; use --no-sample-id to omit)",
    )
    sample_id.add_argument(
        "--no-sample-id",
        dest="sample_id_col",
        action="store_const",
        const=None,
        default=argparse.SUPPRESS,
    )
    for name in (
        "bh-id",
        "top-depth",
        "bottom-depth",
        "depth-range",
        "moisture",
        "liquid-limit",
        "plastic-limit",
        "plasticity-index",
        "liquidity-index",
        "saturation",
        "void-ratio",
        "specific-gravity",
        "wet-density",
        "dry-density",
        "unit-weight",
        "collar-bh-id",
        "collar-final-depth",
    ):
        geotech.add_argument(f"--{name}-col")
    geotech.add_argument("--collar-path", "--collar", help="Optional collar CSV or XLSX")
    geotech.add_argument(
        "--collar-sheet",
        "--collar-sheet-name",
        dest="collar_sheet_name",
        default=0,
        type=lambda s: int(s) if s.isdecimal() else s,
    )
    geotech.add_argument("--collar-header-row", type=int, default=1)
    geotech.add_argument("--collar-header-rows", type=int, default=1)
    geotech.add_argument("--index-tolerance", type=float, default=0.2)
    geotech.add_argument("--liquidity-tolerance", type=float, default=0.05)
    geotech.add_argument("--saturation-tolerance", type=float, default=0.5)
    geotech.add_argument("--density-tolerance", type=float, default=0.01)
    geotech.add_argument("--unit-weight-tolerance", type=float, default=0.5)
    geotech.add_argument("--gravity", type=float, default=9.81)
    geotech.add_argument("--depth-tolerance", type=float, default=1e-4)

    for command in (survey, borehole, compare, pumping, geotech):
        output = command.add_mutually_exclusive_group()
        output.add_argument(
            "output_path",
            nargs="?",
            default=argparse.SUPPRESS,
            help="Optional separate flagged CSV or XLSX",
        )
        output.add_argument("--output-path", "--output", help="Separate flagged CSV or XLSX")
        command.add_argument("--source-encoding")
        command.add_argument(
            "--highlight",
            action="store_true",
            help="Highlight qc_status and qc_issues cells in XLSX exports",
        )
    for command in (clean, cass, fix, project, survey, borehole, compare, pumping, geotech):
        command.add_argument(
            "--overwrite", action="store_true", help="Confirm replacement of a separate output"
        )

    check = commands.add_parser("crs-check", help="Inspect CRS risks without reprojection")
    check.add_argument("input_path", help="CSV, XLSX, DAT, GPKG or SHP file")
    for command in (inspect, survey, borehole, compare, pumping, geotech):
        command.add_argument(
            "--fill-merged-data",
            action="store_true",
            help="Propagate explicit Excel merged-cell anchor values into spanned data rows",
        )
    for command in (clean, check, inspect, project, survey, pumping, geotech):
        command.add_argument(
            "--sheet",
            dest="sheet_name",
            default=0,
            type=lambda s: int(s) if s.isdecimal() else s,
            help="XLSX worksheet name or zero-based index (default 0)",
        )
    for command in (clean, check, inspect, project, survey, pumping, geotech, log):
        command.add_argument(
            "--header-row",
            type=int,
            default=1,
            help="One-based first header row in CSV/XLSX (default 1)",
        )
        command.add_argument(
            "--header-rows",
            type=int,
            default=1,
            help="Number of header rows to merge in CSV/XLSX (1-5, default 1)",
        )
    check.add_argument("--declared-crs")
    for command in (check, project):
        command.add_argument("--x-col", default="lon")
        command.add_argument("--y-col", default="lat")
        command.add_argument("--target-crs", required=command is project)
        command.add_argument(
            "--justification", dest="crs_justification", required=command is project
        )
        command.add_argument("--source-hint")
    add_profile_argument(commands.add_parser("mcp", help="Start the MCP stdio server"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Print a JSON report or a concise diagnostic on stderr."""
    options = vars(_parser().parse_args(argv))
    command = options.pop("command")
    try:
        if command == "mcp":
            from . import mcp_server

            mcp_server.run_server(options["profile"])
            return 0
        if command == "borehole-log":
            if options["engineering"] is not None:
                options["engineering"] = EngineeringLog.model_validate_json(
                    options["engineering"].read_text(encoding="utf-8-sig")
                )
            report = borehole_log(**options)
        elif command == "project-check":
            report = project_check(**options)
        elif command == "discover-project":
            report = discover_geology_project(**options)
        elif command == "clean-coords":
            base_url = options.pop("llm_base_url")
            api_key = options.pop("llm_api_key")
            model = options.pop("llm_model")
            if options["use_llm_fallback"]:
                options["llm_config"] = LLMConfig.from_env(
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                )
            report = clean_coordinates(**options)
        elif command == "cass-bridge":
            report = cass_dat_bridge(**options)
        elif command == "fix-encoding":
            report = fix_cn_encoding(**options)
        elif command == "detect-geology-table":
            report = detect_geology_table(**options)
        elif command == "suggest-column-mapping":
            report = suggest_column_mapping(**options)
        elif command == "inspect-table":
            report = inspect_table(**options)
        elif command == "reproject":
            report = reproject_coords_file(**options)
        elif command == "survey-qc":
            report = survey_point_qc(**options)
        elif command == "borehole-check":
            report = borehole_strata_check(**options)
        elif command == "coord-compare":
            report = coord_compare(**options)
        elif command == "pumping-check":
            report = pumping_test_check(**options)
        elif command == "geotech-check":
            options.setdefault("sample_id_col", "sample_id")
            report = geotech_lab_check(**options)
        else:
            report = crs_preflight_check_file(**options)
        if sys.stdout is sys.__stdout__ and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(report.model_dump(), ensure_ascii=False, indent=2))
        return 1 if getattr(report, "success", True) is False else 0
    except Exception as exc:
        print(f"cn-geo-bridge: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
