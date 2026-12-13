"""The four CN-Geo-Bridge tools over MCP stdio."""

from typing import Annotated

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field, TypeAdapter

from .llm import clean_coordinates
from .models import (
    CoordParseResult,
    CrsPreflightReport,
    EncodingFixReport,
    McpCassBridgeReport,
    McpCsvCleanReport,
)
from .parsers import cass, encoding
from .validators import crs as crs_checks

DetailLimit = Annotated[
    int, Field(ge=0, le=500, description="Maximum preview entries. Use 0 for counts only.")
]
Overwrite = Annotated[
    bool,
    Field(
        description="Set true only after user confirmation to replace the entire separate output."
    ),
]
SheetName = Annotated[
    str | int, Field(description="XLSX worksheet name or zero-based index. Defaults to the first.")
]
LOCAL_EXPORT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
)

mcp = FastMCP("cn-geo-bridge")


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
    ),
    # Both union branches are objects. Keep their fields at the root on legacy MCP clients.
    output_schema={
        "type": "object",
        **TypeAdapter(CoordParseResult | McpCsvCleanReport).json_schema(),
    },
)
def clean_dirty_coords(
    raw: Annotated[str | None, Field(description="One DD, DM or DMS value without paths.")] = None,
    input_path: Annotated[
        str | None, Field(description="Source CSV or XLSX for batch mode.")
    ] = None,
    output_path: Annotated[
        str | None, Field(description="Required separate CSV, or XLSX for an XLSX source.")
    ] = None,
    lon_col: Annotated[str, Field(description="Longitude column in degrees (first axis).")] = "lon",
    lat_col: Annotated[str, Field(description="Latitude column in degrees (second axis).")] = "lat",
    id_col: Annotated[str, Field(description="Point identifier column for row reports.")] = "id",
    sheet_name: SheetName = 0,
    overwrite: Overwrite = False,
    use_llm_fallback: Annotated[
        bool,
        Field(
            description="Send unrecognized text to the configured model. Confirm the endpoint "
            "and permission for confidential data first."
        ),
    ] = False,
    detail_limit: DetailLimit = 50,
) -> CoordParseResult | McpCsvCleanReport:
    """Parse one angular value or clean CSV/XLSX longitude and latitude to decimal degrees.

    Supply raw alone or both paths. Use lon, lat order. For projected E, N use
    crs_preflight_check. Chinese survey X often means Northing and Y Easting.
    Confirm overwrite=true and obtain consent before enabling use_llm_fallback
    for confidential data. Check success/error for raw input, failed_rows for
    partial failures and omitted_rows for rows beyond the preview.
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
    )
    if isinstance(result, CoordParseResult):
        return result
    return McpCsvCleanReport(
        **result.model_dump(), omitted_rows=result.total_rows - len(result.rows)
    )


@mcp.tool(annotations=LOCAL_EXPORT)
def cass_dat_bridge(
    input_path: Annotated[str, Field(description="Headerless CASS DAT, CSV or first GPKG layer.")],
    output_path: Annotated[
        str, Field(description="Separate CSV/GPKG from DAT or DAT from CSV/GPKG.")
    ],
    crs: Annotated[
        str | None, Field(description="Known CRS to label GPKG output without transforming points.")
    ] = None,
    strict: Annotated[
        bool, Field(description="Abort on invalid records. False exports only valid points.")
    ] = True,
    overwrite: Overwrite = False,
    id_col: Annotated[str, Field(description="CSV/GPKG point ID field.")] = "id",
    code_col: Annotated[str, Field(description="Optional CSV/GPKG feature code field.")] = "code",
    e_col: Annotated[str, Field(description="CSV Easting field, often survey Y.")] = "E",
    n_col: Annotated[str, Field(description="CSV Northing field, often survey X.")] = "N",
    z_col: Annotated[
        str, Field(description="CSV elevation or height field for 2D GPKG points.")
    ] = "Z",
    layer: Annotated[str, Field(description="New GPKG output layer name.")] = "cass_points",
    detail_limit: DetailLimit = 50,
) -> McpCassBridgeReport:
    """Convert headerless Southern CASS DAT (ID,,E,N,Z for blank codes) to/from CSV or GPKG.

    Use Easting then Northing. Chinese survey X=Northing, Y=Easting maps to Y then X.
    Confirm overwrite=true with the user, including replacement of an entire GPKG.
    With strict=false check failed_records for skipped points and omitted_errors
    for rejections beyond the errors preview.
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
    errors = report.errors[:detail_limit]
    return McpCassBridgeReport(
        **report.model_dump(exclude={"errors"}),
        errors=errors,
        omitted_errors=report.failed_records - len(errors),
    )


@mcp.tool(annotations=LOCAL_EXPORT)
def fix_cn_encoding(
    input_path: Annotated[str, Field(description="CSV or SHP with its DBF and sidecars.")],
    output_path: Annotated[
        str | None, Field(description="Separate UTF-8 CSV or, for SHP, GPKG (default).")
    ] = None,
    source_encoding: Annotated[
        str | None, Field(description="Known source codec such as gbk. Omit for detection.")
    ] = None,
    overwrite: Overwrite = False,
    layer: Annotated[
        str | None, Field(description="GPKG output layer name. Defaults to the source stem.")
    ] = None,
) -> EncodingFixReport:
    """Recover Chinese text in GB2312/GBK/GB18030 or UTF-8 CSV and Shapefile attributes.

    SHP to GPKG preserves geometry. CSV exports attributes only. Confirm overwrite=true
    with the user. Review warnings for ambiguous detection or conflicting .cpg metadata.
    """
    return encoding.fix_cn_encoding(
        input_path,
        output_path,
        source_encoding=source_encoding,
        overwrite=overwrite,
        layer=layer,
    )


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    )
)
def crs_preflight_check(
    input_path: Annotated[
        str | None, Field(description="CSV, XLSX, CASS DAT, GPKG or SHP path. Omit for coords.")
    ] = None,
    coords: Annotated[
        list[tuple[float, float]] | None,
        Field(description="Finite [lon, lat] or [E, N] pairs. Omit for a file."),
    ] = None,
    x_col: Annotated[
        str, Field(description="CSV/XLSX longitude or Easting column, often survey Y.")
    ] = "lon",
    y_col: Annotated[
        str, Field(description="CSV/XLSX latitude or Northing column, often survey X.")
    ] = "lat",
    declared_crs: Annotated[
        str | None,
        Field(description="Documented source CRS. Defaults to vector file metadata if present."),
    ] = None,
    target_crs: Annotated[
        str | None, Field(description="Intended 2D target CRS, e.g. EPSG:4490.")
    ] = None,
    crs_justification: Annotated[
        str | None,
        Field(description="Evidence for the CRS choice from survey records. Never invent it."),
    ] = None,
    source_hint: Annotated[
        str | None,
        Field(description="Origin of the data, e.g. Baidu or Gaode, for offset warnings."),
    ] = None,
    sheet_name: SheetName = 0,
) -> CrsPreflightReport:
    """Check zone prefixes, axes and datum risks before reprojection. No files are written.

    Supply one CSV/XLSX, DAT, GPKG or SHP file or numeric pairs. Use lon/E (Easting)
    first and lat/N (Northing) second. Default lon,lat headers fall back to E,N.
    For Chinese survey X=Northing, Y=Easting set x_col="Y", y_col="X".
    Review warnings and blocking_issues. Stop if ready_for_reprojection is false.
    This check neither confirms a datum nor transforms coordinates.
    """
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
            sheet_name=sheet_name,
            **options,
        )
    if input_path is None and coords is not None:
        return crs_checks.crs_preflight_check(coords, **options)
    raise ValueError("Supply exactly one of input_path or coords")


def main() -> None:
    """Start the stdio server."""
    mcp.run()


if __name__ == "__main__":
    main()
