# SPEC: CN-Geo-Bridge MCP

## Goal
Build a lightweight, local-first Python MCP server (with a matching CLI) for Chinese surveying/GIS and hydrogeology/engineering-geology office data cleaning, format conversion, and deterministic quality checks.

## Architecture Principle: Single Mainline + Domain Profiles
Maintain one repository, one `main` branch, one `pyproject.toml`, and one PyPI package (`cn-geo-bridge`). Instead of splitting into long-lived Git branches, organize tools into a shared core plus optional domain profiles selectable at MCP startup (`--profile core|gis|hydrogeo|all`):

```text
src/cn_geo_bridge/
├── parsers/        # Shared foundation (encoding, dirty coords, CASS, staged output, table inspection)
├── validators/     # GIS & surveying checks and safe reprojection
└── hydrogeo/       # Hydrogeology & engineering geology deterministic checks (v0.4.0+)
```

---

## Phase 1: Core MVP (v0.1.0 – v0.2.1, Completed)
Default `core` profile — four deterministic office tools:
1. `clean_dirty_coords`: Parse mixed/messy coordinate strings (DMS like `104°23'45.2"`, full-width symbols, mixed DD/DMS in Excel/CSV) into clean decimal degrees using regex + `Fraction` first, with optional OpenAI-compatible/Ollama LLM fallback only for unparseable edge cases.
2. `cass_dat_bridge`: Bidirectional conversion between Southern CASS `.dat` (headerless, double-comma format `ID,,E,N,Z` when code is empty) and standard CSV / GeoPackage (`.gpkg`).
3. `fix_cn_encoding`: Auto-detect and fix GB2312/GBK/GB18030 vs UTF-8 garbled text in CSV/SHP attribute tables (with ambiguity warnings); default SHP export format is `.gpkg` to avoid 10-char DBF field truncation.
4. `crs_preflight_check`: Read-only coordinate preflight for `.csv`, `.xlsx`, `.dat`, `.gpkg`, `.shp`, or coordinate pairs. Detect CGCS2000 8-digit zone prefixes, swapped axes, vector CRS conflicts, GCJ-02/BD-09 offset risks, and require explicit CRS justification before reprojection.

---

## Phase 2: Shared Foundation & Profile Routing (v0.3.0)
Two cross-cutting tools needed by both GIS and hydrogeology/geology workflows, plus `--profile` routing:

5. `inspect_table` *(Read-only; included in `core`)*:
   - Inspect `.csv`, `.xlsx`, `.dat`, `.gpkg`, or `.shp` without modifying any file.
   - Report detected encoding (with ambiguity warning), Excel sheet names, row/feature count, column names, null/empty counts, first N preview rows (bounded), and heuristic candidate ID/coordinate/depth columns so MCP clients do not have to guess column names blindly.
6. `reproject_coords` *(Write to new file; included in `core` and `gis`)*:
   - Expose file-level batch coordinate reprojection (`.csv`, `.xlsx`, `.gpkg`) built on the existing `reproject_coords()` core and cached `pyproj.Transformer`.
   - Mandatory gate: must pass `crs_preflight_check` (explicit `source_crs`, `target_crs`, and `crs_justification`) before writing any output.
   - Preserve original attributes, write via staged atomic output to a separate destination file, and report round-trip maximum residual check (`source -> target -> source`) plus total/converted/failed counts.
   - Strictly block unverified CRS assumptions and Beijing54/Xi'an80 7-parameter transforms.

### MCP Profile Selection (v0.3.0)
- `cn-geo-bridge mcp` / `--profile core`: Core 6 tools (`clean_dirty_coords`, `cass_dat_bridge`, `fix_cn_encoding`, `crs_preflight_check`, `inspect_table`, `reproject_coords`).
- `--profile gis`: Core + GIS/surveying QC tools (v0.4.0+).
- `--profile hydrogeo`: Core + hydrogeology/engineering-geology QC tools (v0.4.0+).
- `--profile all`: All registered tools.

---

## Phase 3: Dual-Track Domain Profiles (v0.4.0+)
Add focused, deterministic domain QC tools on top of the shared core without bloating the default MCP tool list.

### Track A: GIS & Surveying (`--profile gis`)
7. `survey_point_qc` *(Read-only by default; optional flagged CSV/XLSX report to a new file)*:
   - Deterministic quality checks on survey tables (`.csv`, `.xlsx`, `.dat`, `.gpkg`):
     - Duplicate point IDs, same-ID-different-coordinates, same-coordinates-different-ID.
     - Missing/non-finite coordinates or elevations, exact `(0, 0)` coordinates.
     - Suspected X/Y axis swap (including Chinese surveying N/E vs GIS E/N order).
     - Optional user-supplied bounding box or elevation range check.
   - Return structured summary counts plus bounded anomaly details (with line/row number, point ID, issue code, and suggested action).

### Track B: Hydrogeology & Engineering Geology (`--profile hydrogeo`)
Start with deterministic physical and geometric rules grounded in standard engineering-geology and hydrogeology definitions (independent of proprietary commercial formats):

8. `borehole_strata_check` *(v0.4.0 primary hydrogeo tool; read-only by default; optional flagged export)*:
   - Validate borehole collar tables and/or strata/lithology interval tables (`.csv`, `.xlsx`):
     - Duplicate borehole IDs, missing collar coordinates/elevation, non-positive final depth.
     - Depth interval continuity per borehole: `top_depth < 0`, `bottom_depth <= top_depth` (zero/negative thickness), overlapping intervals, depth gaps, unsorted rows.
     - Consistency against final borehole depth (strata bottom exceeding final depth or unmatched borehole IDs).
     - Elevation consistency: verify `collar_elevation - depth` matches recorded layer elevation within user-configurable tolerance.
9. `pumping_test_check` *(v0.4.x follow-up, guided by course/teaching Excel templates)*:
   - Deterministic checks on groundwater pumping/recovery test and water-level tables:
     - Non-monotonic or duplicate timestamps, negative/inconsistent drawdown ($s = H_0 - H$), non-positive discharge rate, missing readings, and suspected unit mixing (cm vs m).
10. `geotech_lab_check` *(v0.4.x follow-up, guided by course/teaching Excel templates)*:
    - Deterministic physical-bound checks on soil/rock laboratory index tables:
      - Negative moisture content ($w < 0$), plastic limit $\ge$ liquid limit ($w_P \ge w_L$), degree of saturation outside $[0, 100\%]$, non-positive void ratio ($e \le 0$), dry density exceeding wet density ($\rho_d > \rho$), and sample depth exceeding borehole depth.

---

## Out of Scope (DO NOT BUILD)
- Do NOT rebuild a generic QGIS/GDAL controller or desktop GIS GUI.
- Do NOT hand-code projection math (always use `pyproj`).
- Do NOT auto-guess unknown CRSs or perform silent GCJ-02/BD-09 offset correction.
- Do NOT implement Beijing54/Xi'an80 7-parameter transforms without explicit project-verified parameters.
- Do NOT add databases, user authentication, web servers, heavy plotting/ML dependencies, or long-lived Git feature branches.
- Do NOT guess proprietary commercial software binary formats without real desensitized templates/fixtures.

## Core Dependencies
- Keep the dependency footprint lean: `fastmcp`, `pyproj`, `geopandas`, `pandas`, `openpyxl`, `chardet`, `pydantic`, `httpx`, `python-dotenv`, `pytest`.
- Performance rule: Cache and reuse `pyproj.Transformer` instances instead of re-instantiating per row.

## Engineering & Delivery Contract (Applies to Every Tool)
- Pure deterministic Python for all calculations, coordinate transforms, depth/interval checks, and QC rules.
- Read-only input safety gate; all file outputs must go through staged atomic writes to a separate path (`overwrite=False` by default).
- Concrete Pydantic return models (`output_schema`) + accurate MCP `ToolAnnotations` + bounded MCP detail previews (`detail_limit`).
- Every core function must have `pytest` unit/regression tests, synthetic desensitized fixture(s) in `sample_data/`, CLI + MCP parity, and documented boundaries in `VALIDATION.md`.
