"""Command-line interface for local files and the MCP server."""

import argparse
import json
import sys
from collections.abc import Sequence

from .llm import LLMConfig, clean_coordinates
from .parsers.cass import cass_dat_bridge
from .parsers.encoding import fix_cn_encoding
from .validators import crs_preflight_check_file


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
    for command in (clean, cass, fix):
        command.add_argument(
            "--overwrite", action="store_true", help="Confirm replacement of a separate output"
        )

    check = commands.add_parser("crs-check", help="Inspect CRS risks without reprojection")
    check.add_argument("input_path", help="CSV, XLSX, DAT, GPKG or SHP file")
    for command in (clean, check):
        command.add_argument(
            "--sheet",
            dest="sheet_name",
            default=0,
            type=lambda s: int(s) if s.isdecimal() else s,
            help="XLSX worksheet name or zero-based index (default 0)",
        )
    check.add_argument("--x-col", default="lon")
    check.add_argument("--y-col", default="lat")
    check.add_argument("--declared-crs")
    check.add_argument("--target-crs")
    check.add_argument("--justification", dest="crs_justification")
    check.add_argument("--source-hint")
    commands.add_parser("mcp", help="Start the MCP stdio server")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Print a JSON report or a concise diagnostic on stderr."""
    options = vars(_parser().parse_args(argv))
    command = options.pop("command")
    try:
        if command == "mcp":
            from . import mcp_server

            mcp_server.main()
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
