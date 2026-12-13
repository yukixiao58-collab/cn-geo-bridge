"""The four CN-Geo-Bridge tools over MCP stdio."""

from typing import Annotated, Any

from fastmcp import FastMCP
from pydantic import Field

from .llm import clean_coordinates
from .parsers import cass, encoding
from .validators import crs as crs_checks

DetailLimit = Annotated[int, Field(ge=0, le=500)]

mcp = FastMCP("cn-geo-bridge")


@mcp.tool
def clean_dirty_coords(
    raw: str | None = None,
    input_path: str | None = None,
    output_path: str | None = None,
    lon_col: str = "lon",
    lat_col: str = "lat",
    id_col: str = "id",
    sheet_name: str | int = 0,
    overwrite: bool = False,
    use_llm_fallback: bool = False,
    detail_limit: DetailLimit = 50,
) -> dict[str, Any]:
    """Parse raw or clean CSV/XLSX to a separate file.

    Returns the first detail_limit rows and full counts. Zero for counts only.
    Optional fallback sends unrecognized text to the configured model.
    """
    result = clean_coordinates(
        raw,
        input_path,
        output_path,
        lon_col,
        lat_col,
        id_col,
        sheet_name,
        overwrite,
        use_llm_fallback,
        row_limit=detail_limit,
    ).model_dump()
    if "rows" in result:
        result["omitted_rows"] = result["total_rows"] - len(result["rows"])
    return result


@mcp.tool
def cass_dat_bridge(
    input_path: str,
    output_path: str,
    crs: str | None = None,
    strict: bool = True,
    overwrite: bool = False,
    id_col: str = "id",
    code_col: str = "code",
    e_col: str = "E",
    n_col: str = "N",
    z_col: str = "Z",
    layer: str = "cass_points",
    detail_limit: DetailLimit = 50,
) -> dict[str, Any]:
    """Convert CASS DAT to/from CSV or GPKG. Confirm before replacing a separate output.

    Non-strict mode returns the first detail_limit errors and full counts.
    """
    report = cass.cass_dat_bridge(
        input_path,
        output_path,
        crs=crs,
        strict=strict,
        overwrite=overwrite,
        id_col=id_col,
        code_col=code_col,
        e_col=e_col,
        n_col=n_col,
        z_col=z_col,
        layer=layer,
    )
    result = report.model_dump(exclude={"errors"})
    result["errors"] = [e.model_dump() for e in report.errors[:detail_limit]]
    result["omitted_errors"] = report.failed_records - len(result["errors"])
    return result


@mcp.tool
def fix_cn_encoding(
    input_path: str,
    output_path: str | None = None,
    source_encoding: str | None = None,
    overwrite: bool = False,
    layer: str | None = None,
) -> dict[str, Any]:
    """Export UTF-8 CSV or Shapefile data to a separate target. SHP defaults to GPKG."""
    return encoding.fix_cn_encoding(
        input_path,
        output_path,
        source_encoding=source_encoding,
        overwrite=overwrite,
        layer=layer,
    ).model_dump()


@mcp.tool
def crs_preflight_check(
    input_path: str | None = None,
    coords: list[tuple[float, float]] | None = None,
    x_col: str = "lon",
    y_col: str = "lat",
    declared_crs: str | None = None,
    target_crs: str | None = None,
    crs_justification: str | None = None,
    source_hint: str | None = None,
) -> dict[str, Any]:
    """Inspect one file or XY pairs for zone and datum risks without reprojection."""
    options = dict(
        declared_crs=declared_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
    )
    if input_path and coords is None:
        return crs_checks.crs_preflight_check_file(
            input_path,
            x_col=x_col,
            y_col=y_col,
            **options,
        ).model_dump()
    if input_path is None and coords is not None:
        return crs_checks.crs_preflight_check(coords, **options).model_dump()
    raise ValueError("Supply exactly one of input_path or coords")


def main() -> None:
    """Start the stdio server."""
    mcp.run()


if __name__ == "__main__":
    main()
