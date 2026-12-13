"""Command-line interface for local files and the MCP server."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from typing import Literal, get_args

from .llm import LLMConfig, clean_coordinates
from .parsers import inspect_table
from .parsers.cass import cass_dat_bridge
from .parsers.encoding import fix_cn_encoding
from .validators import crs_preflight_check_file, reproject_coords_file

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
    inspect.add_argument("--source-encoding")
    inspect.add_argument("--layer")

    project = commands.add_parser("reproject", help="Reproject CSV, XLSX or GPKG after CRS checks")
    project.add_argument("input_path")
    project.add_argument("output_path")
    project.add_argument("--source-crs", required=True)
    project.add_argument("--out-x-col", default="x_reproj")
    project.add_argument("--out-y-col", default="y_reproj")
    project.add_argument("--layer")

    for command in (clean, cass, fix, project):
        command.add_argument(
            "--overwrite", action="store_true", help="Confirm replacement of a separate output"
        )

    check = commands.add_parser("crs-check", help="Inspect CRS risks without reprojection")
    check.add_argument("input_path", help="CSV, XLSX, DAT, GPKG or SHP file")
    for command in (clean, check, inspect, project):
        command.add_argument(
            "--sheet",
            dest="sheet_name",
            default=0,
            type=lambda s: int(s) if s.isdecimal() else s,
            help="XLSX worksheet name or zero-based index (default 0)",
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
        if command == "clean-coords":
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
        elif command == "inspect-table":
            report = inspect_table(**options)
        elif command == "reproject":
            report = reproject_coords_file(**options)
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
