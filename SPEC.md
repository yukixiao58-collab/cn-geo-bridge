# SPEC: CN-Geo-Bridge MCP (MVP)

## Goal
Build a lightweight Python MCP server (with a simple CLI wrapper) that solves Chinese surveying/geological office data-cleaning and format-conversion pain points.

## MVP Scope (Build ONLY these 4 tools first)
1. `clean_dirty_coords`: Parse mixed/messy coordinate strings (DMS like `104°23'45.2"`, full-width symbols, mixed DD/DMS in Excel/CSV) into clean decimal degrees using regex first, optional LLM fallback only for unparseable edge cases.
2. `cass_dat_bridge`: Bidirectional conversion between Southern CASS `.dat` (MUST be headerless, double-comma format: `ID,,E,N,Z`) and standard CSV / GeoPackage (`.gpkg`).
3. `fix_cn_encoding`: Auto-detect and fix GB2312/GBK/GB18030 vs UTF-8 garbled text in CSV/SHP attribute tables; default output format is `.gpkg` to avoid SHP 10-char field truncation.
4. `crs_preflight_check`: Inspect input coordinates before projection/conversion. Detect whether CGCS2000 8-digit zone prefix is present, warn about potential GCJ-02/BD-09 ~100m offset risks, and require explicit CRS justification before reprojection.

## Out of Scope (DO NOT BUILD)
- Do NOT rebuild a generic QGIS/GDAL controller.
- Do NOT hand-code projection math (use `pyproj`).
- Do NOT implement Beijing54/Xi'an80 7-parameter transforms in MVP (explicitly note as out-of-scope boundary).

## Core Dependencies
- `fastmcp`, `pyproj`, `geopandas`, `pandas`, `openpyxl`, `chardet`, `pydantic`, `pytest`
- Performance rule: Cache and reuse `pyproj.Transformer` instances instead of re-instantiating per row.

## Deliverable Structure
- `src/` (clean modules for parsers, validators, mcp_server, cli)
- `tests/` (pytest coverage for dirty DMS, CASS double-comma edge cases, GBK decoding, CRS preflight)
- `sample_data/` (synthetic desensitized CSV, CASS `.dat`, messy Excel)
- `README.md` (clear Chinese + English quickstart with `uvx` config for MCP clients) & `VALIDATION.md`