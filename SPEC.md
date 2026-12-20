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

### MCP Profile Selection (v0.3.0+)
- `cn-geo-bridge mcp` / `--profile core`: Core 8 tools (`detect_geology_table`, `suggest_column_mapping`, `clean_dirty_coords`, `cass_dat_bridge`, `fix_cn_encoding`, `crs_preflight_check`, `inspect_table`, `reproject_coords`).
- `--profile gis`: Core + GIS/surveying QC tools (`survey_point_qc`, `coord_compare` — 10 tools in v1.1.0).
- `--profile hydrogeo`: Core + hydrogeology/engineering-geology QC tools (`borehole_strata_check`, `pumping_test_check`, `geotech_lab_check`, `discover_geology_project`, `project_check`, `borehole_log` — 14 tools in v1.4.0).
- `--profile all`: All registered tools (16 tools in v1.4.0).

---

## Phase 3: Dual-Track Domain Profiles (v0.4.0 – v0.5.0)
Add focused, deterministic domain QC tools on top of the shared core without bloating the default MCP tool list. All flagged `.xlsx` exports support optional `highlight=True` cell fills on `qc_status` and `qc_issues` (via `openpyxl.styles.PatternFill`, zero new dependencies).

### Track A: GIS & Surveying (`--profile gis`)
7. `survey_point_qc` *(v0.4.0, completed; read-only by default; optional flagged CSV/XLSX export)*:
   - Deterministic quality checks on survey tables (`.csv`, `.xlsx`, `.dat`, `.gpkg`):
     - Duplicate point IDs, same-ID-different-coordinates, same-coordinates-different-ID.
     - Missing/non-finite coordinates or elevations, exact `(0, 0)` coordinates.
     - Suspected X/Y axis swap (including Chinese surveying N/E vs GIS E/N order).
     - Optional user-supplied bounding box or elevation range check.
   - Return structured summary counts plus bounded anomaly details (with line/row number, point ID, issue code, and suggested action).
8. `coord_compare` *(v0.5.0; read-only by default; optional joined flagged CSV/XLSX export)*:
   - Compare two epochs/versions of survey points (`.csv`, `.xlsx`, `.dat`, `.gpkg`) by textual point ID (preserving leading zeros).
   - Exclude duplicate IDs on either side from matching and added/removed classification; reject incompatible known CRSs and non-point GeoPackage geometries; warn on unknown CRS or geographic-degree units (never silently reproject or treat degrees as metres).
   - Compute `new - baseline` deltas (`dx`, `dy`, `d_planar`, `dz`), separate XY/Z comparison counts, planar RMSE over valid XY pairs, max planar/Z diffs, and count each tolerance-exceeding point once.

### Track B: Hydrogeology & Engineering Geology (`--profile hydrogeo`)
Deterministic physical and geometric rules grounded in standard engineering-geology and hydrogeology definitions (independent of proprietary commercial formats):

9. `borehole_strata_check` *(v0.4.0, completed; read-only by default; optional flagged export)*:
   - Validate borehole collar tables and/or strata/lithology interval tables (`.csv`, `.xlsx`):
     - Duplicate borehole IDs, missing collar coordinates/elevation, non-positive final depth.
     - Depth interval continuity per borehole: `top_depth < 0`, `bottom_depth <= top_depth` (zero/negative thickness), overlapping intervals, depth gaps, unsorted rows.
     - Consistency against final borehole depth (strata bottom exceeding final depth or unmatched borehole IDs).
     - Elevation consistency: verify `collar_elevation - depth` matches recorded layer elevation within user-configurable tolerance.
10. `pumping_test_check` *(v0.5.0; read-only by default; optional flagged export)*:
    - Deterministic checks on groundwater pumping/recovery test and water-level tables (`.csv`, `.xlsx`):
      - Require explicit `level_mode` (`"elevation"` using $s = H_0 - H$, or `"depth_to_water"` using $s = D - D_0$); never infer static level from the first reading.
      - Check timestamps/elapsed time in original order per well and stage (non-monotonic, duplicate, negative, or mixed time formats).
      - Flag negative drawdown, drawdown mismatch against static level, negative discharge, non-positive discharge during pumping (permitting zero discharge in recovery/monitoring), and suspected unit-mixing warnings.
11. `geotech_lab_check` *(v0.5.0; read-only by default; optional flagged export)*:
    - Deterministic physical-bound checks on soil/rock laboratory index tables (`.csv`, `.xlsx`), with optional borehole collar table for depth checks:
      - Require explicit `ratio_unit` (`"percent"` or `"fraction"`) and at least one mapped measurement column; keep $I_P$ in percentage points and $I_L$ dimensionless; recognize non-plastic markers (`NP`, `无塑性`, etc.) and skip derived formulas when $I_P \le 0$.
      - Flag negative moisture, $w_P \ge w_L$, $I_P$/$I_L$ inconsistencies, saturation outside $[0, 100\% + \text{tol}]$, non-positive void ratio/specific gravity/density, $\rho_d > \rho$, sample depth errors/exceeding borehole final depth, plus warnings for extreme-but-possible values and three-phase/density-moisture discrepancies.

---

## v1.1.0 read-only table recognition
- Detect one local CSV or selected XLSX sheet from Chinese/English headers. Support collar, strata, lab, pumping, survey and unknown. Report conflicting evidence instead of choosing a type silently.
- Check suggested fields against actual records, reporting missing fractions and withholding empty or incompatible fields. Ignore stale XLSX dimensions.
- Suggest existing QC column parameters, explicit unit hints and confirmations. Scan the first 15 records for a header or accept explicit header bands. Do not infer CRS, execute checks, write files, or contact a model.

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

## v1.2.0 Project quality checks

14. `project_check` (hydrogeo/all) joins one collar table to one or more
explicitly mapped strata, sample interval and water depth tables in a local
folder. Use exact trimmed IDs and metre depths. Reject ambiguous depth joins.
Report missing links, continuity, final-depth discrepancies and out-of-range
observations with file, sheet, row, column and suggested action. Read-only JSON.

## v1.3.0 Single-hole log

15. `borehole_log` (hydrogeo/all) reads one explicit hole from a CSV/XLSX
strata table, orders beds by measured depth and creates a new standalone
SVG. Keep actual thickness proportions, offset thin-bed labels, flag gaps,
and reject overlaps. No inferred terminal depth or formal drafting standard.

The optional engineering draft uses a single A4/A3 portrait SVG with a
1:100, 1:200 or 1:500 measured-depth track, explicit monochrome pattern
mapping, layer metadata, collar join and blank review fields. Only confirmed
vertical holes support computed bottom elevations. Refuse single-page overflow.

## v1.3.1 Linked observation tracks

Extend borehole_log engineering drafts with optional water, samples, SPT,
DPT and RQD sources and landscape orientation. Join explicit tables by ID,
preserve reported quantities, display measured positions at the log scale
and expose per-track counts. No interpretation, corrections or extrapolation.

## v1.4.0 MCP native workflow, safety and project discovery

16. `discover_geology_project` (hydrogeo/all) scans top-level CSV/XLSX files
in one local folder without recursing or following external symlinks, never
returning cell values. Validates `project.json` when present; otherwise returns
table roles, candidate roles for ambiguous depth-interval tables, confirmations
and a `Project`-compatible `draft_mapping` only when unambiguous.

Cross-cutting v1.4.0 MCP improvements:
- Strict boolean validation (`StrictBool`) for `overwrite`, `use_llm_fallback`,
  `fill_merged_data`, `strict`, `highlight` and `include_samples`.
- Ambiguous three-column depth-interval tables (`bh_id`, `top_depth`,
  `bottom_depth` without lithology/thickness) return `table_type="unknown"`,
  `candidate_roles=["strata", "samples"]` and explicit confirmations rather
  than auto-recommending `borehole_strata_check`.
- `detect_geology_table` reports `candidate_roles`, `available_in_profile`,
  `required_profiles` and warnings; `suggest_column_mapping` additionally
  provides `confirmations`, ready-to-reuse `suggested_params`, and
  `missing_required_inputs`, and runs full column validation even when
  `detail_limit=0`.
- `inspect_table` supports `include_samples=False` (omitting both `preview_rows`
  and `sample_values` for confidential data) and `max_columns` (default 100).
- Unified `IssueLocation` (`source_file`, `sheet`, `source_row`, `data_row`,
  `column`, `record_id`) and canonical `category` across QC tools, plus
  stateless pagination (`offset`, `cursor`, `issue_code`, `record_id`,
  `dataset_fingerprint`) rejecting stale cursors when inputs change.
- MCP handshake reports the `cn-geo-bridge` package version and concise
  profile-aware server instructions. Drafting features (`borehole_log`) stay
  frozen as single-page review drafts; DXF/CAD export remains out of scope.
