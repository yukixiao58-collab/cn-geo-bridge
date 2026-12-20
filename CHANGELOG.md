# Changelog

All notable changes to `cn-geo-bridge` are documented in this file.  
本项目的所有重要变更都会记录在此文件中（遵循 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) 与语义化版本规范）。

## [1.4.0] - 2026-12-21

### Added

- 新增只读项目预检入口 `discover_geology_project`（CLI `discover-project`，加入 `hydrogeo`/`all`，总工具数增至 16 个）：单层扫描本地 CSV/XLSX、绝不返回业务单元格原文、校验已有 `project.json` 并在角色无歧义时生成可直接传给 `project_check` 的 `draft_mapping`。
- `inspect_table` 新增保密无样值模式（`include_samples=False` / CLI `--no-samples`）和宽表列数上限（`max_columns`，默认 100）。
- `detect_geology_table` 与 `suggest_column_mapping` 新增 `candidate_roles`、`available_in_profile`、`required_profiles`、可直接复用的 `suggested_params` 草案及 `missing_required_inputs`。
- 各质检工具统一附加 `IssueLocation`（`source_file`、`sheet`、`source_row`、`data_row`、`column`、`record_id`）及规范 `category`，并支持无状态分页（`offset`、`cursor`、`issue_code`、`record_id`、`dataset_fingerprint`），输入或过滤条件变更时自动拒绝过期游标。
- MCP 握手现返回真实包版本与分 Profile 的服务端 `instructions`。

### Fixed

- 为 `overwrite`、`use_llm_fallback`、`fill_merged_data`、`strict`、`highlight`、`include_samples` 实行严格布尔校验（MCP 与 Python API 双重拦截），杜绝 `"yes"` / `1` 等隐式真值转换。
- 修复三列区间表（`bh_id, top_depth, bottom_depth`）被误判为 `strata` 并推荐 `borehole_strata_check` 的问题，现返回角色歧义并要求显式确认。
- 修复 `suggest_column_mapping(..., detail_limit=0)` 跳过数据校验导致丢失 `blocked` 阻断项的问题。
- 在任何可选文件导出前前置校验分页 `cursor`/`offset`，防止无效续读请求产生写入副作用。

### Changed

- **协议变更**：自 `v1.4.0` 起由 MIT 切换为 `AGPL-3.0-only`（附商业双授权说明）；`v1.3.1` 及更早版本保持原 MIT 协议不变。

## [1.3.1] - 2026-12-20

- 工程柱状图新增可选水位、取样、标贯、动探和 RQD 栏，支持横向图幅。
- Add linked observation tracks to borehole_log, with depth checks, separated
  labels and track_counts. Existing templates need no configuration changes.

## [1.3.0] - 2026-12-20

### Added

- Add a Chinese fixed-scale engineering draft with collar matching and
  opt-in vertical elevation calculation. Reject unmatched data rows with
  blank IDs and malformed depth strings. Support literal worksheet titles.
- 新增单孔 SVG 柱状图，按实测深度绘制，标示缺段并拒绝重叠区间。
- Add `borehole-log` CLI and `borehole_log` Python/MCP export for a single
  selected hole. New SVG destinations only. Hydrogeo exposes 13 tools and all 15.

## [1.2.0] - 2026-12-19

### Added

- 项目多表联检，支持孔口、地层、取样区间和地下水埋深，输出可定位的整改清单。
- Read-only `project-check` CLI and `project_check` Python/MCP tool for
  explicitly mapped CSV/XLSX projects. Includes a four-table sample.
- Hydrogeo now exposes 12 tools and all exposes 14. Core and GIS are unchanged.

## [1.1.0] - 2026-12-19

### Added

- Detect collar, strata, geotechnical lab, pumping and survey tables from Chinese
  or English CSV/XLSX headers with `detect_geology_table` (`detect-geology-table`).
- Use `suggest_column_mapping` (`suggest-column-mapping`) to review QC fields,
  missing rates and unit hints. Ambiguous columns, empty fields and recognized
  incompatible units are withheld. Neither tool runs QC or contacts a model.
- Both tools are in every MCP profile. Tool counts are now 8 for core, 10 for
  GIS, 11 for hydrogeo and 13 for all.

### Fixed

- Read actual XLSX cells when worksheet dimensions understate the row or
  column count. Preserve early data rows when detecting headers and unit rows.

### Validation

- Replayed 26 public tables and ran nine QC calls across 15 files covering
  80,827 input records. These are regression cases. Review suggested mappings
  and units before using them on a new project.

## [1.0.1] - 2026-12-18

### Fixed

- Keep numeric Atterberg checks active alongside non-plastic markers and warn
  on inconsistent void ratio, specific gravity and dry density.
- Compare pumping timestamps independently of the host timezone. Naive times
  use UTC and mixed timezone conventions trigger a warning. Avoid cascading
  time errors and reuse previously supplied per-well or per-hole metadata.
- Ignore unused Excel formatting during coordinate cleaning, accept GBK CSV
  input and verify Big5 candidates before falling back to GB18030.
- Preserve nullable integer point IDs in CASS exports. Use exclusive rename
  where supported when POSIX hard links are unavailable.

### Compatibility

- Coordinate reports add warnings and a via_llm flag. With model fallback
  enabled, exported tables include a via_llm column for attempted transcription.
  Model access remains opt-in and uses one HTTP client per batch.
- Coordinate CSV cleaning now decodes the full input in memory. Verify
  ambiguous Chinese encodings before using the output.

## [1.0.0] - 2026-12-16

First stable release (`Production/Stable`) freezing the 11-tool CLI/MCP API and
JSON output schemas across all four domain profiles (`core`: 6, `gis`: 8,
`hydrogeo`: 9, `all`: 11).

- Align `header_row` / `header_rows` (1–5) across all remaining tabular tools:
  `clean_dirty_coords` / `clean-coords`, `crs_preflight_check` / `crs-check`
  and `reproject_coords` / `reproject`, rejecting non-default header options on
  non-tabular inputs (`--raw`, `coords` pairs, `.dat`, `.gpkg`, `.shp`).
- Add opt-in `fill_merged_data` (`--fill-merged-data`) across `inspect_table`
  and all five QC tools to propagate explicit Excel `merged_cells` anchor values
  starting below the header band into spanned data rows while keeping genuinely
  unmerged blanks empty, warning on header/data boundary merges and non-XLSX
  usage; add streaming XML merge detection warnings to `inspect_table` and a
  committed synthetic fixture (`sample_data/merged_borehole_strata.xlsx`).
- Enforce explicit `ratio_unit` (`percent` or `fraction`) in `geotech_lab_check`
  whenever moisture, Atterberg limit or saturation columns are mapped, and allow
  `sample_id_col=None` (CLI `--no-sample-id`, mutually exclusive with
  `--sample-id-col`) for borehole sample tables without a dedicated sample ID.
- Complete multi-dataset open-data backtesting (`openwashdata`, `Loop3D/dh2loop`,
  `plosi/pumping-test`, `Ariastiadi/SoilBoring`) and promote package classifier
  to `Development Status :: 5 - Production/Stable`.

## [0.6.0] - 2026-12-15

- Add multi-row and merged-cell header support (`header_row`, `header_rows` 1–5)
  to CSV/XLSX table reading across `inspect_table`, `survey_point_qc`,
  `coord_compare`, `borehole_strata_check`, `pumping_test_check` and
  `geotech_lab_check` (both MCP and CLI), trimming formatted trailing blank
  Excel rows while preserving internal row indices.
- Add deterministic title/metadata banner detection to `inspect_table` (warning
  with suggested `header_row`) and expand Chinese Lizheng / GB 50021 / GB/T 50123
  candidate column keywords.
- Add `depth_range_col` (parsing `2.0-2.4`, `4.5~4.9m`, `11.0～11.4` and single
  depths) and `unit_weight_col` (`kN/m³`, checked against $\rho \cdot g$ and
  $\rho_d \cdot g$) to `geotech_lab_check`.
- Add recorded layer `thickness_col` (`层厚(m)`) consistency check to
  `borehole_strata_check`.
- Recognize standard unmeasured field/lab sentinels (`/`, `-`, `—`, `NA`) in
  optional `geotech_lab_check` and `pumping_test_check` fields and support UTC
  `Z` ISO timestamps in `pumping_test_check`.
- Add realistic Lizheng/GB synthetic samples (`lizheng_banner_survey.xlsx`,
  `lizheng_geotech_sample.xlsx`, `lizheng_strata_sample.csv`) and regression tests.

## [0.5.0] - 2026-12-15

- Add GIS two-epoch coordinate comparison via `coord_compare` and `coord-compare`
  (`--profile gis` / `all`), preserving leading-zero textual IDs, excluding duplicate
  IDs from matching, rejecting incompatible known GPKG CRSs and non-point geometries,
  and reporting `new - baseline` deltas, planar RMSE, separate XY/Z counts and joined
  flagged exports.
- Add hydrogeology groundwater pumping/water-level QC via `pumping_test_check` and
  `pumping-check` (`--profile hydrogeo` / `all`), requiring explicit `level_mode`
  (`elevation` or `depth_to_water`), never inferring static level from row 1, checking
  per-well/stage time order, permitting zero discharge in recovery/monitoring, and
  warning on suspected unit mixing.
- Add geotechnical lab physical-bound QC via `geotech_lab_check` and `geotech-check`
  (`--profile hydrogeo` / `all`), requiring explicit `ratio_unit` and at least one
  mapped measurement column, recognizing non-plastic markers (`NP`, `无塑性`),
  checking Atterberg/saturation/void-ratio/density/depth bounds plus three-phase
  warnings, and supporting optional borehole collar depth validation.
- Add optional `highlight=True` / `--highlight` cell-fill styling on `qc_status` and
  `qc_issues` columns for all `.xlsx` QC exports (zero new dependencies).
- Expand MCP profiles to `core` (6), `gis` (8), `hydrogeo` (9) and `all` (11).

## [0.4.0] - 2026-12-14

- Add GIS survey point QC via `survey_point_qc` and `survey-qc`. Check IDs,
  coordinates, axis order, elevations and bounds in CSV, XLSX, DAT and GPKG.
- Add `borehole_strata_check` and `borehole-check` for hydrogeology and
  engineering geology. Check depths, gaps, overlaps, final depths and layer
  elevations with optional collars in a separate table or another XLSX sheet.
- Keep both checks read-only by default. Export flagged rows to a separate
  CSV or XLSX on request. CLI reports include all issues. MCP previews
  return up to 50 issues by default and report omitted counts.
- Activate domain profiles on both MCP launchers. The default `core` keeps
  six tools, `gis` and `hydrogeo` each have seven, and `all` has eight.

## [0.3.0] - 2026-12-14

- Add read-only `inspect_table` and `inspect-table` for CSV, XLSX, CASS DAT,
  GeoPackage and Shapefile. Report encoding, nulls, sample values, possible
  survey fields, sheets, layers, CRS and geometry types.
- Add `reproject_coords_file`, CLI `reproject` and MCP `reproject_coords`.
  Require documented CRS choices, preflight the batch and measure the maximum
  round-trip error. Publish CSV, XLSX and single-layer GeoPackage exports atomically.
  Preserve the original in-memory Python API.
- Support `--profile core|gis|hydrogeo|all` and `CN_GEO_MCP_PROFILE` on both
  stdio launchers. All profiles expose six tools with typed schemas and safety hints.
  The profile registry uses FastMCP 3+ tool metadata.
- Add a synthetic Chinese X/Y survey table and regression tests for read-only
  inspection, attribute preservation, coordinate accuracy and blocked exports.

## [0.2.1] - 2026-12-13

- Publish MCP safety annotations, parameter guidance and typed JSON schemas
  for all four tools. Existing response fields and preview limits are unchanged.
- Inspect one read-only XLSX worksheet with `crs-check --sheet` or MCP
  `crs_preflight_check(sheet_name=...)`. Select by name or zero-based index.
  Validate unique coordinate columns and report invalid cells by worksheet row.
- Add a synthetic two-sheet workbook, regression tests, bilingual MCP examples,
  privacy guidance, contribution instructions and issue templates.
- Update CI and PyPI publishing to Node 24 versions of checkout and setup-uv.
  Separate CI caches by Python version to avoid concurrent writes.

## [0.2.0] - 2026-12-13

- Stage CSV cleaning before publication and reject malformed row widths and duplicate mappings.
- Block unrecognized projected patterns, swapped survey axes, non-2D CRS inputs and
  vector CRS conflicts. Check declared Web Mercator against its area of use.
- Flag ambiguous UTF-8 and GB18030 decodings and lower automatic confidence.
- Limit MCP row and rejection previews to 50 by default (configurable 0–500).
  Output files and aggregate counts remain complete.
- Add synthetic regression fixtures and a 100,000-row CSV check.

## [0.1.0] - 2026-12-13

### Added / 新增
- **Coordinate Cleaning (`clean_dirty_coords` / `clean-coords`)**:
  - Pure deterministic regex + exact `Fraction` parsing for ASCII, full-width, Unicode prime, and Chinese (`东经/北纬/度分秒`) DD/DM/DMS coordinates.
  - Read-only CSV (`clean_coords_csv`) and Excel `.xlsx` (`clean_coords_excel`) batch cleaning with structured Pydantic reports and atomic output staging.
  - Optional, opt-in OpenAI-compatible LLM text transcription fallback (`--llm-fallback` / `use_llm_fallback=True`) defaulting to local Ollama (`http://localhost:11434/v1`), while keeping 100% of math and validation in deterministic Python.
- **Southern CASS Bridge (`cass_dat_bridge` / `cass-bridge`)**:
  - Bidirectional conversion between headerless Southern CASS `.dat` (`ID,,E,N,Z` double-comma format) and UTF-8 CSV or 3D `Point Z` GeoPackage (`.gpkg`).
  - Strict validation rejecting missing double-commas, accidental headers, non-finite numbers, and scientific-notation coordinate output.
- **Chinese Encoding Repair (`fix_cn_encoding` / `fix-encoding`)**:
  - Automatic detection and repair of GB2312/GBK/GB18030 vs UTF-8 text in CSV and Shapefile `.dbf` attribute tables (including missing or conflicting `.cpg` sidecars).
  - Defaults Shapefile exports to `.gpkg` to prevent 10-character DBF field-name truncation.
- **CRS Preflight Validator (`crs_preflight_check` / `crs-check`)**:
  - Detects CGCS2000 8-digit zone prefixes vs 6-digit unprefixed coordinates, flags GCJ-02/BD-09 ~100m–700m offset risks, blocks out-of-scope Beijing54/Xi'an80 7-parameter transforms, and enforces explicit CRS justification before reprojection.
  - Caches and reuses `pyproj.Transformer` instances (`always_xy=True`).
- **Delivery & Engineering Infrastructure**:
  - FastMCP stdio server (`cn-geo-bridge-mcp`) and `argparse` CLI (`cn-geo-bridge`).
  - Desensitized synthetic sample files in `sample_data/`, 191 `pytest` tests (`-W error`), `ruff` linting, GitHub Actions CI (Ubuntu & Windows, Python 3.11 & 3.12), PyPI Trusted Publishing workflow, MIT License, and bilingual Chinese + English documentation (`README.md`, `VALIDATION.md`).

[1.1.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v1.1.0
[1.0.1]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v1.0.1
[1.0.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v1.0.0
[0.6.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.6.0
[0.5.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.5.0
[0.4.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.4.0
[0.3.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.3.0
[0.2.1]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.2.1
[0.2.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.2.0
[0.1.0]: https://github.com/yukixiao58-collab/cn-geo-bridge/releases/tag/v0.1.0
