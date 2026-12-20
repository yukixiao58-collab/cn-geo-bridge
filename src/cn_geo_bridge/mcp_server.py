"""CN-Geo-Bridge tool profiles over MCP stdio."""

import argparse
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.tools import tool
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool, StrictFloat, StrictInt, TypeAdapter

from .cli import ProfileName, add_profile_argument
from .hydrogeo import borehole_strata_check as check_strata
from .hydrogeo import discover, log, project
from .hydrogeo import geotech_lab_check as check_geotech
from .hydrogeo import pumping_test_check as check_pumping
from .llm import clean_coordinates
from .models import (
    CoordParseResult,
    CrsPreflightReport,
    EncodingFixReport,
    McpBoreholeStrataQcReport,
    McpCassBridgeReport,
    McpCoordCompareReport,
    McpCsvCleanReport,
    McpGeotechLabQcReport,
    McpPumpingTestQcReport,
    McpSurveyPointQcReport,
    ReprojectCoordsResult,
    ReprojectFileReport,
    TableInspectReport,
)
from .parsers import cass, encoding, recognition
from .parsers import inspect as inspection
from .parsers._qc import fingerprint_request, paginate_issues, validate_pagination_request
from .validators import coord_compare as compare_coords
from .validators import crs as crs_checks
from .validators import survey_point_qc as check_points
from .validators.reproject import reproject_coords_file, reproject_pairs

DetailLimit = Annotated[
    StrictInt, Field(ge=0, le=500, description="Maximum preview entries. Use 0 for counts only.")
]
Offset = Annotated[
    StrictInt, Field(ge=0, description="Zero-based issue offset for stateless pagination.")
]
Cursor = Annotated[
    str | None,
    Field(description="Opaque cursor from a prior next_cursor. Rejects modified inputs."),
]
IssueCodeFilter = Annotated[
    str | None, Field(description="Optional exact issue code or canonical category filter.")
]
RecordIdFilter = Annotated[
    str | None, Field(description="Optional exact borehole, sample or point ID filter.")
]
Overwrite = Annotated[
    StrictBool,
    Field(description="Strict boolean. Set true only after user confirmation to replace output."),
]
SheetName = Annotated[
    str | int, Field(description="XLSX worksheet name or zero-based index. Defaults to the first.")
]
HeaderRow = Annotated[
    StrictInt, Field(ge=1, description="One-based first header row in CSV/XLSX (default 1).")
]
HeaderRows = Annotated[
    StrictInt,
    Field(
        ge=1,
        le=5,
        description="Number of consecutive header rows to merge in CSV/XLSX (1-5, default 1).",
    ),
]
FillMergedData = Annotated[
    StrictBool,
    Field(description="Propagate explicit Excel merged-cell anchor values into spanned data rows."),
]
LOCAL_EXPORT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
)

READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
Layer = Annotated[
    str | None, Field(description="GeoPackage layer name. Defaults to the first layer.")
]


@tool(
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
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    overwrite: Overwrite = False,
    use_llm_fallback: Annotated[
        StrictBool,
        Field(
            description="Strict boolean. Send unrecognized text to the configured model. "
            "Confirm the endpoint and permission for confidential data first."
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
        header_row=header_row,
        header_rows=header_rows,
    )
    if isinstance(result, CoordParseResult):
        return result
    return McpCsvCleanReport(
        **result.model_dump(), omitted_rows=result.total_rows - len(result.rows)
    )


@tool(annotations=LOCAL_EXPORT)
def cass_dat_bridge(
    input_path: Annotated[str, Field(description="Headerless CASS DAT, CSV or first GPKG layer.")],
    output_path: Annotated[
        str, Field(description="Separate CSV/GPKG from DAT or DAT from CSV/GPKG.")
    ],
    crs: Annotated[
        str | None, Field(description="Known CRS to label GPKG output without transforming points.")
    ] = None,
    strict: Annotated[
        StrictBool, Field(description="Abort on invalid records. False exports only valid points.")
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


@tool(annotations=LOCAL_EXPORT)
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


@tool(annotations=READ_ONLY)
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
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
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
            header_row=header_row,
            header_rows=header_rows,
            **options,
        )
    if input_path is None and coords is not None:
        if (header_row, header_rows) != (1, 1):
            raise ValueError("header_row and header_rows apply only to CSV or XLSX files")
        return crs_checks.crs_preflight_check(coords, **options)
    raise ValueError("Supply exactly one of input_path or coords")


@tool(annotations=READ_ONLY)
def inspect_table(
    input_path: Annotated[str, Field(description="Local CSV, XLSX, CASS DAT, GPKG or SHP path.")],
    sheet_name: SheetName = 0,
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    fill_merged_data: FillMergedData = False,
    source_encoding: Annotated[
        str | None, Field(description="Known CSV, DAT or DBF codec, e.g. gbk.")
    ] = None,
    layer: Layer = None,
    preview_rows: Annotated[
        int,
        Field(
            ge=0,
            le=50,
            description="Maximum preview rows (0-50). Ignored when include_samples is false.",
        ),
    ] = 5,
    include_samples: Annotated[
        StrictBool,
        Field(
            description="Strict boolean. Set false for confidential data to omit preview_rows "
            "and all column sample_values."
        ),
    ] = True,
    max_columns: Annotated[
        int,
        Field(ge=1, le=500, description="Maximum columns summarized in detail (1-500)."),
    ] = 100,
) -> TableInspectReport:
    """Inspect table headers, null counts, encoding, layers and possible coordinate fields.

    Read-only. Set include_samples=false for confidential files so no cell text is
    returned. Review warnings, omitted_rows and omitted_columns. Candidates are
    based on names alone. Verify survey X/Y order before transformation.
    """
    return inspection.inspect_table(
        input_path,
        sheet_name=sheet_name,
        header_row=header_row,
        header_rows=header_rows,
        fill_merged_data=fill_merged_data,
        source_encoding=source_encoding,
        layer=layer,
        preview_rows=preview_rows,
        include_samples=include_samples,
        max_columns=max_columns,
    )


@tool(
    annotations=LOCAL_EXPORT,
    output_schema={
        "type": "object",
        **TypeAdapter(ReprojectCoordsResult | ReprojectFileReport).json_schema(),
    },
)
def reproject_coords(
    source_crs: Annotated[str, Field(description="Documented 2D source CRS, e.g. EPSG:4523.")],
    target_crs: Annotated[str, Field(description="Required 2D target CRS, e.g. EPSG:4490.")],
    crs_justification: Annotated[
        str, Field(description="Evidence from survey records for this CRS choice. Never invent it.")
    ],
    input_path: Annotated[
        str | None, Field(description="CSV, XLSX or GPKG input. Omit for pairs.")
    ] = None,
    output_path: Annotated[
        str | None, Field(description="Separate same-format output. Omit for pairs.")
    ] = None,
    coords: Annotated[
        list[tuple[StrictFloat, StrictFloat]] | None,
        Field(description="Numeric [lon,lat] or [E,N] pairs. Omit for files.", max_length=500),
    ] = None,
    x_col: Annotated[
        str, Field(description="Longitude or Easting header, often survey Y.")
    ] = "lon",
    y_col: Annotated[
        str, Field(description="Latitude or Northing header, often survey X.")
    ] = "lat",
    out_x_col: Annotated[
        str, Field(description="New CSV/XLSX longitude or Easting header.")
    ] = "x_reproj",
    out_y_col: Annotated[
        str, Field(description="New CSV/XLSX latitude or Northing header.")
    ] = "y_reproj",
    sheet_name: SheetName = 0,
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    layer: Layer = None,
    source_hint: Annotated[
        str | None, Field(description="Data origin for datum and web-map warnings.")
    ] = None,
    overwrite: Overwrite = False,
) -> ReprojectCoordsResult | ReprojectFileReport:
    """Reproject either up to 500 XY pairs or one file after mandatory CRS preflight.

    Supply coords alone or both paths. Use longitude/Easting first, latitude/Northing
    second. Default lon,lat falls back to E,N. Confirm evidence and any overwrite
    with the user. GPKG exports only the chosen layer and replaces the entire target.
    Review warnings and max_roundtrip_error in source units. No datum offset repair.
    """
    options = dict(
        source_crs=source_crs,
        target_crs=target_crs,
        crs_justification=crs_justification,
        source_hint=source_hint,
    )
    if coords is not None and input_path is None and output_path is None:
        if (header_row, header_rows) != (1, 1):
            raise ValueError("header_row and header_rows apply only to CSV or XLSX files")
        return reproject_pairs(coords, **options)
    if coords is None and input_path and output_path:
        return reproject_coords_file(
            input_path,
            output_path,
            **options,
            sheet_name=sheet_name,
            header_row=header_row,
            header_rows=header_rows,
            layer=layer,
            x_col=x_col,
            y_col=y_col,
            out_x_col=out_x_col,
            out_y_col=out_y_col,
            overwrite=overwrite,
        )
    raise ValueError("Supply exactly one of coords or both input_path and output_path")


FlaggedPath = Annotated[
    str | None, Field(description="Separate flagged CSV or XLSX. Omit for strictly read-only QC.")
]
Highlight = Annotated[
    StrictBool,
    Field(
        description="Color qc_status and qc_issues cells in XLSX exports (error=red, warn=amber)."
    ),
]
TextEncoding = Annotated[
    str | None, Field(description="Known CSV or DAT encoding, e.g. gbk. Omit for detection.")
]


@tool(annotations=LOCAL_EXPORT)
def survey_point_qc(
    input_path: Annotated[str, Field(description="Local survey CSV, XLSX, CASS DAT or GPKG.")],
    output_path: FlaggedPath = None,
    id_col: Annotated[str, Field(description="Point ID header or GPKG attribute.")] = "id",
    x_col: Annotated[str, Field(description="CSV/XLSX longitude or Easting, often Y.")] = "lon",
    y_col: Annotated[str, Field(description="CSV/XLSX latitude or Northing, often X.")] = "lat",
    z_col: Annotated[
        str | None, Field(description="Optional elevation attribute. DAT always checks Z.")
    ] = None,
    sheet_name: SheetName = 0,
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    fill_merged_data: FillMergedData = False,
    layer: Layer = None,
    source_encoding: TextEncoding = None,
    coord_tolerance: Annotated[
        float,
        Field(ge=0, description="Euclidean XY distance in source units. Zero requires exact XY."),
    ] = 1e-6,
    min_x: Annotated[
        float | None, Field(description="Inclusive lower longitude or Easting bound.")
    ] = None,
    max_x: Annotated[
        float | None, Field(description="Inclusive upper longitude or Easting bound.")
    ] = None,
    min_y: Annotated[
        float | None, Field(description="Inclusive lower latitude or Northing bound.")
    ] = None,
    max_y: Annotated[
        float | None, Field(description="Inclusive upper latitude or Northing bound.")
    ] = None,
    min_z: Annotated[
        float | None, Field(description="Inclusive lower elevation bound. Requires Z.")
    ] = None,
    max_z: Annotated[
        float | None, Field(description="Inclusive upper elevation bound. Requires Z.")
    ] = None,
    highlight: Highlight = False,
    overwrite: Overwrite = False,
    detail_limit: DetailLimit = 50,
    offset: Offset = 0,
    cursor: Cursor = None,
    issue_code: IssueCodeFilter = None,
    record_id: RecordIdFilter = None,
) -> McpSurveyPointQcReport:
    """Check point IDs, nearby coordinates, suspected axis swaps, elevations and bounds.

    Omitting output_path is strictly read-only. Inspect columns first. Default lon,lat
    falls back to E,N. DAT uses ID,code,E,N,Z and GPKG uses a point or representative
    XY from each geometry. Use source units and verify axis warnings before editing.
    No CRS inference, coordinate repair or reprojection occurs. Confirm overwrite
    before replacing a separate export. valid_records includes warning-only rows.
    Use next_cursor or offset to read issues beyond detail_limit.
    """
    fp = fingerprint_request(
        [("input", input_path)],
        {
            "tool": "survey_point_qc",
            "id_col": id_col,
            "x_col": x_col,
            "y_col": y_col,
            "z_col": z_col,
            "sheet_name": sheet_name,
            "header_row": header_row,
            "header_rows": header_rows,
            "fill_merged_data": fill_merged_data,
            "layer": layer,
            "source_encoding": source_encoding,
            "coord_tolerance": coord_tolerance,
            "min_x": min_x,
            "max_x": max_x,
            "min_y": min_y,
            "max_y": max_y,
            "min_z": min_z,
            "max_z": max_z,
        },
    )
    validate_pagination_request(
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    report = check_points(
        input_path,
        output_path,
        id_col=id_col,
        x_col=x_col,
        y_col=y_col,
        z_col=z_col,
        sheet_name=sheet_name,
        header_row=header_row,
        header_rows=header_rows,
        fill_merged_data=fill_merged_data,
        layer=layer,
        source_encoding=source_encoding,
        coord_tolerance=coord_tolerance,
        min_x=min_x,
        max_x=max_x,
        min_y=min_y,
        max_y=max_y,
        min_z=min_z,
        max_z=max_z,
        highlight=highlight,
        overwrite=overwrite,
    )
    issues, total, eff_offset, omitted, next_offset, next_cursor = paginate_issues(
        report.issues,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    return McpSurveyPointQcReport(
        **report.model_dump(exclude={"issues"}),
        issues=issues,
        omitted_issues=omitted,
        total_issues=total,
        offset=eff_offset,
        next_offset=next_offset,
        next_cursor=next_cursor,
        dataset_fingerprint=fp,
    )


@tool(annotations=LOCAL_EXPORT)
def borehole_strata_check(
    strata_path: Annotated[str, Field(description="CSV or XLSX with one row per layer interval.")],
    collar_path: Annotated[
        str | None,
        Field(description="Optional collar CSV/XLSX. Repeat strata_path for a second worksheet."),
    ] = None,
    output_path: FlaggedPath = None,
    strata_sheet_name: SheetName = 0,
    collar_sheet_name: SheetName = 0,
    strata_header_row: HeaderRow = 1,
    strata_header_rows: HeaderRows = 1,
    collar_header_row: HeaderRow = 1,
    collar_header_rows: HeaderRows = 1,
    fill_merged_data: FillMergedData = False,
    source_encoding: TextEncoding = None,
    bh_id_col: Annotated[str, Field(description="Strata borehole identifier.")] = "bh_id",
    top_depth_col: Annotated[
        str, Field(description="Layer top depth below collar in metres.")
    ] = "top_depth",
    bottom_depth_col: Annotated[
        str, Field(description="Layer bottom depth below collar in metres.")
    ] = "bottom_depth",
    thickness_col: Annotated[
        str | None, Field(description="Optional recorded layer thickness column in metres.")
    ] = None,
    lithology_col: Annotated[
        str | None, Field(description="Check this lithology field for blanks.")
    ] = None,
    collar_elev_col: Annotated[
        str | None,
        Field(description="Single-table collar elevation in metres or default collar table field."),
    ] = None,
    top_elev_col: Annotated[
        str | None, Field(description="Recorded layer top elevation in metres.")
    ] = None,
    bottom_elev_col: Annotated[
        str | None, Field(description="Recorded layer bottom elevation in metres.")
    ] = None,
    final_depth_col: Annotated[
        str | None,
        Field(description="Single-table final depth in metres or default collar table field."),
    ] = None,
    collar_bh_id_col: Annotated[
        str | None, Field(description="Collar ID header. Defaults to bh_id_col.")
    ] = None,
    collar_x_col: Annotated[
        str | None, Field(description="Collar X field to check for finite values.")
    ] = None,
    collar_y_col: Annotated[
        str | None, Field(description="Collar Y field to check for finite values.")
    ] = None,
    collar_table_elev_col: Annotated[
        str | None,
        Field(
            description="Collar elevation. Defaults to collar_elev_col then collar_elev if present."
        ),
    ] = None,
    collar_final_depth_col: Annotated[
        str | None,
        Field(description="Final depth. Defaults to final_depth_col then final_depth if present."),
    ] = None,
    depth_tolerance: Annotated[
        float, Field(ge=0, description="Allowed depth discrepancy in metres.")
    ] = 1e-4,
    elev_tolerance: Annotated[
        float, Field(ge=0, description="Allowed elevation discrepancy in metres.")
    ] = 0.01,
    highlight: Highlight = False,
    overwrite: Overwrite = False,
    detail_limit: DetailLimit = 50,
    offset: Offset = 0,
    cursor: Cursor = None,
    issue_code: IssueCodeFilter = None,
    record_id: RecordIdFilter = None,
) -> McpBoreholeStrataQcReport:
    """Check borehole intervals, final depths and elevations against optional collars.

    Omitting output_path is strictly read-only. Use metres and positive-down depth.
    Verify column mappings with inspect_table. For two sheets supply the same path
    twice and select both sheets. Valid intervals are sorted per ID to check gaps
    and overlaps. Layer elevation should equal collar elevation minus depth.
    Each issue carries a unified location (source_row and data_row). Use next_cursor
    or offset to read issues beyond detail_limit. Confirm overwrite before replacing
    a separate export.
    """
    fp = fingerprint_request(
        [("strata", strata_path), ("collar", collar_path)],
        {
            "tool": "borehole_strata_check",
            "strata_sheet_name": strata_sheet_name,
            "collar_sheet_name": collar_sheet_name,
            "strata_header_row": strata_header_row,
            "strata_header_rows": strata_header_rows,
            "collar_header_row": collar_header_row,
            "collar_header_rows": collar_header_rows,
            "fill_merged_data": fill_merged_data,
            "source_encoding": source_encoding,
            "bh_id_col": bh_id_col,
            "top_depth_col": top_depth_col,
            "bottom_depth_col": bottom_depth_col,
            "thickness_col": thickness_col,
            "lithology_col": lithology_col,
            "collar_elev_col": collar_elev_col,
            "top_elev_col": top_elev_col,
            "bottom_elev_col": bottom_elev_col,
            "final_depth_col": final_depth_col,
            "collar_bh_id_col": collar_bh_id_col,
            "collar_x_col": collar_x_col,
            "collar_y_col": collar_y_col,
            "collar_table_elev_col": collar_table_elev_col,
            "collar_final_depth_col": collar_final_depth_col,
            "depth_tolerance": depth_tolerance,
            "elev_tolerance": elev_tolerance,
        },
    )
    validate_pagination_request(
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    report = check_strata(
        strata_path,
        collar_path,
        output_path,
        strata_sheet_name=strata_sheet_name,
        collar_sheet_name=collar_sheet_name,
        strata_header_row=strata_header_row,
        strata_header_rows=strata_header_rows,
        collar_header_row=collar_header_row,
        collar_header_rows=collar_header_rows,
        fill_merged_data=fill_merged_data,
        source_encoding=source_encoding,
        bh_id_col=bh_id_col,
        top_depth_col=top_depth_col,
        bottom_depth_col=bottom_depth_col,
        thickness_col=thickness_col,
        lithology_col=lithology_col,
        collar_elev_col=collar_elev_col,
        top_elev_col=top_elev_col,
        bottom_elev_col=bottom_elev_col,
        final_depth_col=final_depth_col,
        collar_bh_id_col=collar_bh_id_col,
        collar_x_col=collar_x_col,
        collar_y_col=collar_y_col,
        collar_table_elev_col=collar_table_elev_col,
        collar_final_depth_col=collar_final_depth_col,
        depth_tolerance=depth_tolerance,
        elev_tolerance=elev_tolerance,
        highlight=highlight,
        overwrite=overwrite,
    )
    issues, total, eff_offset, omitted, next_offset, next_cursor = paginate_issues(
        report.issues,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    return McpBoreholeStrataQcReport(
        **report.model_dump(exclude={"issues"}),
        issues=issues,
        omitted_issues=omitted,
        total_issues=total,
        offset=eff_offset,
        next_offset=next_offset,
        next_cursor=next_cursor,
        dataset_fingerprint=fp,
    )


@tool(annotations=LOCAL_EXPORT)
def coord_compare(
    baseline_path: Annotated[
        str, Field(description="Baseline survey CSV, XLSX, CASS DAT or point GPKG.")
    ],
    new_path: Annotated[
        str, Field(description="Comparison/re-survey CSV, XLSX, CASS DAT or point GPKG.")
    ],
    output_path: FlaggedPath = None,
    id_col: Annotated[str, Field(description="Baseline textual point ID column.")] = "id",
    x_col: Annotated[
        str, Field(description="Baseline longitude or Easting column, often survey Y.")
    ] = "lon",
    y_col: Annotated[
        str, Field(description="Baseline latitude or Northing column, often survey X.")
    ] = "lat",
    z_col: Annotated[
        str | None, Field(description="Optional baseline elevation column. DAT uses Z.")
    ] = None,
    new_id_col: Annotated[
        str | None, Field(description="New-file point ID column. Defaults to id_col.")
    ] = None,
    new_x_col: Annotated[
        str | None, Field(description="New-file X/Easting column. Defaults to x_col.")
    ] = None,
    new_y_col: Annotated[
        str | None, Field(description="New-file Y/Northing column. Defaults to y_col.")
    ] = None,
    new_z_col: Annotated[
        str | None, Field(description="New-file elevation column. Defaults to z_col.")
    ] = None,
    baseline_sheet_name: SheetName = 0,
    new_sheet_name: SheetName = 0,
    baseline_header_row: HeaderRow = 1,
    baseline_header_rows: HeaderRows = 1,
    new_header_row: HeaderRow = 1,
    new_header_rows: HeaderRows = 1,
    fill_merged_data: FillMergedData = False,
    baseline_layer: Layer = None,
    new_layer: Layer = None,
    source_encoding: TextEncoding = None,
    xy_tolerance: Annotated[
        float, Field(ge=0, description="Maximum allowed planar delta in source units.")
    ] = 0.05,
    z_tolerance: Annotated[
        float | None, Field(ge=0, description="Maximum allowed |dz|. Omit to skip Z checks.")
    ] = 0.05,
    highlight: Highlight = False,
    overwrite: Overwrite = False,
    detail_limit: DetailLimit = 50,
    offset: Offset = 0,
    cursor: Cursor = None,
    issue_code: IssueCodeFilter = None,
    record_id: RecordIdFilter = None,
) -> McpCoordCompareReport:
    """Compare two survey epochs by unique textual point ID (deltas = new - baseline).

    Omitting output_path is strictly read-only. Preserves leading zeros in IDs and
    excludes duplicate IDs on either side from matching and added/removed counts.
    Rejects incompatible known CRSs and non-point GeoPackage layers; never reprojects.
    Deltas and tolerances use raw source units (warned for geographic degrees or
    unknown CRS). Use next_cursor or offset to read issues beyond detail_limit.
    Confirm overwrite before replacing a separate export.
    """
    fp = fingerprint_request(
        [("baseline", baseline_path), ("new", new_path)],
        {
            "tool": "coord_compare",
            "id_col": id_col,
            "x_col": x_col,
            "y_col": y_col,
            "z_col": z_col,
            "new_id_col": new_id_col,
            "new_x_col": new_x_col,
            "new_y_col": new_y_col,
            "new_z_col": new_z_col,
            "baseline_sheet_name": baseline_sheet_name,
            "new_sheet_name": new_sheet_name,
            "baseline_header_row": baseline_header_row,
            "baseline_header_rows": baseline_header_rows,
            "new_header_row": new_header_row,
            "new_header_rows": new_header_rows,
            "fill_merged_data": fill_merged_data,
            "baseline_layer": baseline_layer,
            "new_layer": new_layer,
            "source_encoding": source_encoding,
            "xy_tolerance": xy_tolerance,
            "z_tolerance": z_tolerance,
        },
    )
    validate_pagination_request(
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    report = compare_coords(
        baseline_path,
        new_path,
        output_path,
        id_col=id_col,
        x_col=x_col,
        y_col=y_col,
        z_col=z_col,
        new_id_col=new_id_col,
        new_x_col=new_x_col,
        new_y_col=new_y_col,
        new_z_col=new_z_col,
        baseline_sheet_name=baseline_sheet_name,
        new_sheet_name=new_sheet_name,
        baseline_header_row=baseline_header_row,
        baseline_header_rows=baseline_header_rows,
        new_header_row=new_header_row,
        new_header_rows=new_header_rows,
        fill_merged_data=fill_merged_data,
        baseline_layer=baseline_layer,
        new_layer=new_layer,
        source_encoding=source_encoding,
        xy_tolerance=xy_tolerance,
        z_tolerance=z_tolerance,
        highlight=highlight,
        overwrite=overwrite,
    )
    issues, total, eff_offset, omitted, next_offset, next_cursor = paginate_issues(
        report.issues,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    return McpCoordCompareReport(
        **report.model_dump(exclude={"issues"}),
        issues=issues,
        omitted_issues=omitted,
        total_issues=total,
        offset=eff_offset,
        next_offset=next_offset,
        next_cursor=next_cursor,
        dataset_fingerprint=fp,
    )


@tool(annotations=LOCAL_EXPORT)
def pumping_test_check(
    input_path: Annotated[str, Field(description="CSV or XLSX pumping/water-level table.")],
    level_mode: Annotated[
        Literal["elevation", "depth_to_water"],
        Field(description="Required convention: elevation (s=H0-H) or depth_to_water (s=D-D0)."),
    ],
    output_path: FlaggedPath = None,
    time_col: Annotated[
        str, Field(description="Elapsed numeric time or ISO datetime column.")
    ] = "time_min",
    level_col: Annotated[
        str, Field(description="Water elevation or depth-to-water column in metres.")
    ] = "water_level",
    well_id_col: Annotated[
        str | None, Field(description="Optional well identifier column.")
    ] = None,
    stage_col: Annotated[
        str | None, Field(description="Optional stage column (pumping/recovery/monitoring).")
    ] = None,
    static_level: Annotated[
        float | None,
        Field(description="Explicit constant static water level/depth. Never inferred from row 1."),
    ] = None,
    static_level_col: Annotated[
        str | None, Field(description="Explicit per-row static water level/depth column.")
    ] = None,
    drawdown_col: Annotated[
        str | None, Field(description="Optional recorded drawdown column to cross-check.")
    ] = None,
    discharge_col: Annotated[
        str | None, Field(description="Optional discharge rate column (zero allowed in recovery).")
    ] = None,
    sheet_name: SheetName = 0,
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    fill_merged_data: FillMergedData = False,
    source_encoding: TextEncoding = None,
    drawdown_tolerance: Annotated[
        float, Field(ge=0, description="Allowed drawdown discrepancy in metres.")
    ] = 0.01,
    unit_jump_threshold: Annotated[
        float, Field(ge=0, description="Step jump threshold triggering unit-mix warning.")
    ] = 100.0,
    highlight: Highlight = False,
    overwrite: Overwrite = False,
    detail_limit: DetailLimit = 50,
    offset: Offset = 0,
    cursor: Cursor = None,
    issue_code: IssueCodeFilter = None,
    record_id: RecordIdFilter = None,
) -> McpPumpingTestQcReport:
    """Check pumping, recovery and water-level tables for time, drawdown and discharge QC.

    Omitting output_path is strictly read-only. Requires explicit level_mode and
    never infers static water level from the first reading. Checks time monotonicity
    in original row order per well and stage, allows zero discharge during recovery
    and monitoring, and flags suspected unit-mix jumps as warnings. Use next_cursor
    or offset to read issues beyond detail_limit. Confirm overwrite before replacing
    an export.
    """
    fp = fingerprint_request(
        [("input", input_path)],
        {
            "tool": "pumping_test_check",
            "level_mode": level_mode,
            "time_col": time_col,
            "level_col": level_col,
            "well_id_col": well_id_col,
            "stage_col": stage_col,
            "static_level": static_level,
            "static_level_col": static_level_col,
            "drawdown_col": drawdown_col,
            "discharge_col": discharge_col,
            "sheet_name": sheet_name,
            "header_row": header_row,
            "header_rows": header_rows,
            "fill_merged_data": fill_merged_data,
            "source_encoding": source_encoding,
            "drawdown_tolerance": drawdown_tolerance,
            "unit_jump_threshold": unit_jump_threshold,
        },
    )
    validate_pagination_request(
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    report = check_pumping(
        input_path,
        output_path,
        level_mode=level_mode,
        time_col=time_col,
        level_col=level_col,
        well_id_col=well_id_col,
        stage_col=stage_col,
        static_level=static_level,
        static_level_col=static_level_col,
        drawdown_col=drawdown_col,
        discharge_col=discharge_col,
        sheet_name=sheet_name,
        header_row=header_row,
        header_rows=header_rows,
        fill_merged_data=fill_merged_data,
        source_encoding=source_encoding,
        drawdown_tolerance=drawdown_tolerance,
        unit_jump_threshold=unit_jump_threshold,
        highlight=highlight,
        overwrite=overwrite,
    )
    issues, total, eff_offset, omitted, next_offset, next_cursor = paginate_issues(
        report.issues,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    return McpPumpingTestQcReport(
        **report.model_dump(exclude={"issues"}),
        issues=issues,
        omitted_issues=omitted,
        total_issues=total,
        offset=eff_offset,
        next_offset=next_offset,
        next_cursor=next_cursor,
        dataset_fingerprint=fp,
    )


@tool(annotations=LOCAL_EXPORT)
def geotech_lab_check(
    input_path: Annotated[str, Field(description="CSV or XLSX geotechnical lab index table.")],
    output_path: FlaggedPath = None,
    ratio_unit: Annotated[
        Literal["percent", "fraction"] | None,
        Field(
            description="Required when mapping moisture, wL, wP or Sr: "
            "percent (0-100) or fraction (0-1)."
        ),
    ] = None,
    sample_id_col: Annotated[
        str | None,
        Field(description="Optional sample identifier column (null/empty to skip ID checks)."),
    ] = "sample_id",
    bh_id_col: Annotated[
        str | None, Field(description="Borehole ID column (required if collar_path is supplied).")
    ] = None,
    top_depth_col: Annotated[
        str | None, Field(description="Sample top depth below collar in metres.")
    ] = None,
    bottom_depth_col: Annotated[
        str | None, Field(description="Sample bottom depth below collar in metres.")
    ] = None,
    depth_range_col: Annotated[
        str | None,
        Field(description="Single-column sample depth interval (e.g. '2.0-2.4' or '3.5')."),
    ] = None,
    moisture_col: Annotated[str | None, Field(description="Moisture content w column.")] = None,
    liquid_limit_col: Annotated[str | None, Field(description="Liquid limit wL column.")] = None,
    plastic_limit_col: Annotated[str | None, Field(description="Plastic limit wP column.")] = None,
    plasticity_index_col: Annotated[
        str | None, Field(description="Plasticity index IP column (percentage points).")
    ] = None,
    liquidity_index_col: Annotated[
        str | None, Field(description="Liquidity index IL column (dimensionless).")
    ] = None,
    saturation_col: Annotated[
        str | None, Field(description="Degree of saturation Sr column.")
    ] = None,
    void_ratio_col: Annotated[str | None, Field(description="Void ratio e column.")] = None,
    specific_gravity_col: Annotated[
        str | None, Field(description="Specific gravity Gs column.")
    ] = None,
    wet_density_col: Annotated[str | None, Field(description="Wet/bulk density column.")] = None,
    dry_density_col: Annotated[str | None, Field(description="Dry density column.")] = None,
    unit_weight_col: Annotated[
        str | None, Field(description="Unit weight gamma column in kN/m3.")
    ] = None,
    collar_path: Annotated[
        str | None,
        Field(description="Optional collar CSV/XLSX to verify sample depth <= final_depth."),
    ] = None,
    collar_bh_id_col: Annotated[
        str | None, Field(description="Collar borehole ID column. Defaults to bh_id_col.")
    ] = None,
    collar_final_depth_col: Annotated[
        str | None, Field(description="Collar final depth column. Defaults to final_depth.")
    ] = None,
    sheet_name: SheetName = 0,
    collar_sheet_name: SheetName = 0,
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    collar_header_row: HeaderRow = 1,
    collar_header_rows: HeaderRows = 1,
    fill_merged_data: FillMergedData = False,
    source_encoding: TextEncoding = None,
    index_tolerance: Annotated[
        float, Field(ge=0, description="Allowed IP discrepancy in percentage points.")
    ] = 0.2,
    liquidity_tolerance: Annotated[
        float, Field(ge=0, description="Allowed dimensionless IL discrepancy.")
    ] = 0.05,
    saturation_tolerance: Annotated[
        float, Field(ge=0, description="Allowed saturation overshoot above 100% (points).")
    ] = 0.5,
    density_tolerance: Annotated[
        float, Field(ge=0, description="Allowed dry-vs-wet density tolerance.")
    ] = 0.01,
    unit_weight_tolerance: Annotated[
        float, Field(ge=0, description="Allowed gamma vs rho*g tolerance in kN/m3.")
    ] = 0.5,
    gravity: Annotated[
        float, Field(gt=0, description="Gravity factor for gamma = rho*g (default 9.81).")
    ] = 9.81,
    depth_tolerance: Annotated[
        float, Field(ge=0, description="Allowed sample depth tolerance in metres.")
    ] = 1e-4,
    highlight: Highlight = False,
    overwrite: Overwrite = False,
    detail_limit: DetailLimit = 50,
    offset: Offset = 0,
    cursor: Cursor = None,
    issue_code: IssueCodeFilter = None,
    record_id: RecordIdFilter = None,
) -> McpGeotechLabQcReport:
    """Validate physical bounds and phase relations in geotechnical laboratory index tables.

    Omitting output_path is strictly read-only. Map at least one measurement or depth
    column. Specify ratio_unit (percent or fraction) for w, wL, wP and Sr; IP stays in
    percentage points and IL is dimensionless. Recognizes non-plastic markers (NP,
    无塑性) and skips derived formulas when IP <= 0. Physically extreme but possible
    values and three-phase discrepancies emit warnings. Use next_cursor or offset to
    read issues beyond detail_limit. Confirm overwrite before replacing an export.
    """
    fp = fingerprint_request(
        [("input", input_path), ("collar", collar_path)],
        {
            "tool": "geotech_lab_check",
            "ratio_unit": ratio_unit,
            "sample_id_col": sample_id_col,
            "bh_id_col": bh_id_col,
            "top_depth_col": top_depth_col,
            "bottom_depth_col": bottom_depth_col,
            "depth_range_col": depth_range_col,
            "moisture_col": moisture_col,
            "liquid_limit_col": liquid_limit_col,
            "plastic_limit_col": plastic_limit_col,
            "plasticity_index_col": plasticity_index_col,
            "liquidity_index_col": liquidity_index_col,
            "saturation_col": saturation_col,
            "void_ratio_col": void_ratio_col,
            "specific_gravity_col": specific_gravity_col,
            "wet_density_col": wet_density_col,
            "dry_density_col": dry_density_col,
            "unit_weight_col": unit_weight_col,
            "collar_bh_id_col": collar_bh_id_col,
            "collar_final_depth_col": collar_final_depth_col,
            "sheet_name": sheet_name,
            "collar_sheet_name": collar_sheet_name,
            "header_row": header_row,
            "header_rows": header_rows,
            "collar_header_row": collar_header_row,
            "collar_header_rows": collar_header_rows,
            "fill_merged_data": fill_merged_data,
            "source_encoding": source_encoding,
            "index_tolerance": index_tolerance,
            "liquidity_tolerance": liquidity_tolerance,
            "saturation_tolerance": saturation_tolerance,
            "density_tolerance": density_tolerance,
            "unit_weight_tolerance": unit_weight_tolerance,
            "gravity": gravity,
            "depth_tolerance": depth_tolerance,
        },
    )
    validate_pagination_request(
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    report = check_geotech(
        input_path,
        output_path,
        ratio_unit=ratio_unit,
        sample_id_col=sample_id_col,
        bh_id_col=bh_id_col,
        top_depth_col=top_depth_col,
        bottom_depth_col=bottom_depth_col,
        depth_range_col=depth_range_col,
        moisture_col=moisture_col,
        liquid_limit_col=liquid_limit_col,
        plastic_limit_col=plastic_limit_col,
        plasticity_index_col=plasticity_index_col,
        liquidity_index_col=liquidity_index_col,
        saturation_col=saturation_col,
        void_ratio_col=void_ratio_col,
        specific_gravity_col=specific_gravity_col,
        wet_density_col=wet_density_col,
        dry_density_col=dry_density_col,
        unit_weight_col=unit_weight_col,
        collar_path=collar_path,
        collar_bh_id_col=collar_bh_id_col,
        collar_final_depth_col=collar_final_depth_col,
        sheet_name=sheet_name,
        collar_sheet_name=collar_sheet_name,
        header_row=header_row,
        header_rows=header_rows,
        collar_header_row=collar_header_row,
        collar_header_rows=collar_header_rows,
        fill_merged_data=fill_merged_data,
        source_encoding=source_encoding,
        index_tolerance=index_tolerance,
        liquidity_tolerance=liquidity_tolerance,
        saturation_tolerance=saturation_tolerance,
        density_tolerance=density_tolerance,
        unit_weight_tolerance=unit_weight_tolerance,
        gravity=gravity,
        depth_tolerance=depth_tolerance,
        highlight=highlight,
        overwrite=overwrite,
    )
    issues, total, eff_offset, omitted, next_offset, next_cursor = paginate_issues(
        report.issues,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        fingerprint=fp,
        issue_code=issue_code,
        record_id=record_id,
    )
    return McpGeotechLabQcReport(
        **report.model_dump(exclude={"issues"}),
        issues=issues,
        omitted_issues=omitted,
        total_issues=total,
        offset=eff_offset,
        next_offset=next_offset,
        next_cursor=next_cursor,
        dataset_fingerprint=fp,
    )


@tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
    )
)
def borehole_log(
    input_path: Annotated[str, Field(description="Local strata CSV or XLSX.")],
    output_path: Annotated[
        str, Field(description="New local .svg file. Existing files are refused.")
    ],
    bh_id: Annotated[str, Field(description="Exact borehole ID, preserving leading zeros.")],
    bh_id_col: Annotated[str, Field(description="ID column.")] = "bh_id",
    top_depth_col: Annotated[str, Field(description="Top measured depth in metres.")] = "top_depth",
    bottom_depth_col: Annotated[
        str, Field(description="Bottom measured depth in metres.")
    ] = "bottom_depth",
    lithology_col: Annotated[str, Field(description="Lithology name column.")] = "lithology",
    sheet_name: SheetName = 0,
    header_row: HeaderRow = 1,
    header_rows: HeaderRows = 1,
    source_encoding: Annotated[str | None, Field(description="Optional CSV codec.")] = None,
    fill_merged_data: FillMergedData = False,
    engineering: Annotated[
        log.EngineeringLog | None,
        Field(description="Chinese draft. Collar and track paths relative to strata file."),
    ] = None,
) -> log.LogReport:
    """Draw one proportional SVG borehole log. Gaps are flagged and overlaps rejected."""
    return log.borehole_log(
        input_path,
        output_path,
        bh_id,
        engineering=engineering,
        fill_merged_data=fill_merged_data,
        bh_id_col=bh_id_col,
        top_depth_col=top_depth_col,
        bottom_depth_col=bottom_depth_col,
        lithology_col=lithology_col,
        sheet_name=sheet_name,
        header_row=header_row,
        header_rows=header_rows,
        source_encoding=source_encoding,
    )


@tool(annotations=READ_ONLY)
def discover_geology_project(
    project_dir: Annotated[str, Field(description="Local folder to inspect (top-level only).")],
    max_files: Annotated[
        int, Field(ge=1, le=200, description="Maximum top-level CSV/XLSX files scanned (1-200).")
    ] = 50,
    max_sheets_per_workbook: Annotated[
        int, Field(ge=1, le=50, description="Maximum worksheets scanned per XLSX file (1-50).")
    ] = 20,
    source_encoding: Annotated[str | None, Field(description="Optional CSV codec.")] = None,
) -> discover.ProjectDiscoveryReport:
    """Discover tables in a local project folder and build a draft project_check mapping.

    Strictly read-only and never returns data cell values. Scans top-level CSV/XLSX
    files without following external symlinks. Validates project.json when present;
    otherwise returns candidate roles, confirmations for ambiguous tables (such as
    three-column depth intervals), and a draft_mapping ready for project_check once
    confirmations are resolved.
    """
    return discover.discover_geology_project(
        project_dir,
        max_files=max_files,
        max_sheets_per_workbook=max_sheets_per_workbook,
        source_encoding=source_encoding,
    )


@tool(annotations=READ_ONLY)
def project_check(
    project_dir: Annotated[str, Field(description="Local folder containing mapped tables.")],
    mapping: Annotated[
        project.Project | None,
        Field(
            description="Explicit relative paths and columns. Defaults to project.json in folder."
        ),
    ] = None,
    depth_tolerance: Annotated[
        StrictFloat, Field(ge=0, description="Depth tolerance in metres.")
    ] = 1e-4,
    detail_limit: DetailLimit = 50,
    offset: Offset = 0,
    cursor: Cursor = None,
    issue_code: IssueCodeFilter = None,
    record_id: RecordIdFilter = None,
) -> project.ProjectReport:
    """Check collar IDs and depths against strata, sample intervals and water depths.

    Confirm metre units and a common reference before use. No file writes.
    Call discover_geology_project first when project.json is absent. Use next_cursor
    or offset to retrieve issues beyond detail_limit.
    """
    return project.project_check(
        project_dir,
        mapping=mapping,
        depth_tolerance=depth_tolerance,
        detail_limit=detail_limit,
        offset=offset,
        cursor=cursor,
        issue_code=issue_code,
        record_id=record_id,
    )


def _package_version() -> str:
    try:
        return _pkg_version("cn-geo-bridge")
    except PackageNotFoundError:
        return "1.4.0"


def _server_instructions(profile: ProfileName) -> str:
    profile_scope = {
        "core": (
            "Active profile 'core' provides table inspection/recognition, coordinate cleaning, "
            "CASS bridge, encoding repair, CRS preflight and safe reprojection. Switch to "
            "'gis', 'hydrogeo' or 'all' for domain QC and project tools."
        ),
        "gis": ("Active profile 'gis' includes core tools plus survey_point_qc and coord_compare."),
        "hydrogeo": (
            "Active profile 'hydrogeo' includes core tools plus borehole_strata_check, "
            "pumping_test_check, geotech_lab_check, discover_geology_project, project_check "
            "and borehole_log."
        ),
        "all": (
            "Active profile 'all' exposes all core, GIS surveying, and hydrogeology/engineering "
            "geology tools."
        ),
    }[profile]
    return (
        "CN-Geo-Bridge performs deterministic Chinese surveying, GIS and engineering-geology "
        "processing on local files. " + profile_scope + " Follow these rules: "
        "(1) Always start read-only: use inspect_table (set include_samples=false for confidential "
        "files), suggest_column_mapping (reuse suggested_params and resolve confirmations and "
        "missing_required_inputs), or discover_geology_project before running project_check. "
        "(2) Chinese surveying often uses X=Northing and Y=Easting; never guess CRS or invent "
        "crs_justification. "
        "(3) Never pass overwrite=true or use_llm_fallback=true without explicit user consent. "
        "(4) When results are truncated, continue with next_cursor or offset rather than guessing."
    )


def _make_profile_recognition_tools(profile: ProfileName) -> tuple[object, object]:
    @tool(name="detect_geology_table", annotations=READ_ONLY)
    def _detect(
        input_path: Annotated[str, Field(description="Local CSV or XLSX path.")],
        sheet_name: SheetName = 0,
        source_encoding: Annotated[str | None, Field(description="Optional CSV codec.")] = None,
        header_row: Annotated[
            StrictInt | None,
            Field(ge=1, description="First header row, or scan first 15 records."),
        ] = None,
        header_rows: Annotated[
            StrictInt | None,
            Field(ge=1, le=5, description="Header height, or detect optional unit row."),
        ] = None,
        detail_limit: DetailLimit = 50,
    ) -> recognition.Detection:
        """Identify a collar, strata, geotech, pumping or survey table from headers.

        Reports candidate_roles for ambiguous depth-interval tables and checks whether
        recommended_tool is available in the active MCP profile.
        """
        return recognition.detect_geology_table(
            input_path,
            sheet_name=sheet_name,
            source_encoding=source_encoding,
            header_row=header_row,
            header_rows=header_rows,
            detail_limit=detail_limit,
            active_profile=profile,
        )

    @tool(name="suggest_column_mapping", annotations=READ_ONLY)
    def _suggest(
        input_path: Annotated[str, Field(description="Local CSV or XLSX path.")],
        sheet_name: SheetName = 0,
        source_encoding: Annotated[str | None, Field(description="Optional CSV codec.")] = None,
        header_row: Annotated[
            StrictInt | None,
            Field(ge=1, description="First header row, or scan first 15 records."),
        ] = None,
        header_rows: Annotated[
            StrictInt | None,
            Field(ge=1, le=5, description="Header height, or detect optional unit row."),
        ] = None,
        detail_limit: DetailLimit = 50,
    ) -> recognition.MappingReport:
        """Scan suggested columns for missing values and incompatible units.

        Returns suggested_params for direct reuse, missing_required_inputs, and
        available_in_profile. Resolve blocked, ambiguous and confirmations before QC.
        """
        return recognition.suggest_column_mapping(
            input_path,
            sheet_name=sheet_name,
            source_encoding=source_encoding,
            header_row=header_row,
            header_rows=header_rows,
            detail_limit=detail_limit,
            active_profile=profile,
        )

    return _detect, _suggest


detect_geology_table, suggest_column_mapping = _make_profile_recognition_tools("core")

_CORE_STATIC = (
    clean_dirty_coords,
    cass_dat_bridge,
    fix_cn_encoding,
    crs_preflight_check,
    inspect_table,
    reproject_coords,
)
_CORE = (detect_geology_table, suggest_column_mapping, *_CORE_STATIC)
_GIS = (survey_point_qc, coord_compare)
_HYDROGEO = (
    borehole_strata_check,
    pumping_test_check,
    geotech_lab_check,
    discover_geology_project,
    project_check,
    borehole_log,
)
_PROFILE_TOOLS = {
    "core": _CORE,
    "gis": (*_CORE, *_GIS),
    "hydrogeo": (*_CORE, *_HYDROGEO),
    "all": (*_CORE, *_GIS, *_HYDROGEO),
}


def create_mcp_server(profile: ProfileName = "core") -> FastMCP:
    """Build an independent server for the requested tool profile."""
    if profile not in _PROFILE_TOOLS:
        raise ValueError(f"Invalid profile {profile!r}. Choose from {tuple(_PROFILE_TOOLS)}")
    server = FastMCP(
        "cn-geo-bridge",
        version=_package_version(),
        instructions=_server_instructions(profile),
    )
    detect_tool, suggest_tool = _make_profile_recognition_tools(profile)
    tools = (detect_tool, suggest_tool, *_CORE_STATIC)
    if profile in ("gis", "all"):
        tools = (*tools, *_GIS)
    if profile in ("hydrogeo", "all"):
        tools = (*tools, *_HYDROGEO)
    for handler in tools:
        server.add_tool(handler)
    return server


mcp = create_mcp_server("core")


def run_server(profile: ProfileName) -> None:
    """Keep the original default server available to existing launchers."""
    server = mcp if profile == "core" else create_mcp_server(profile)
    server.run()


def main(argv: Sequence[str] | None = None) -> None:
    """Start the standalone stdio entry point."""
    parser = argparse.ArgumentParser(prog="cn-geo-bridge-mcp")
    add_profile_argument(parser)
    run_server(parser.parse_args(argv).profile)


if __name__ == "__main__":
    main()
