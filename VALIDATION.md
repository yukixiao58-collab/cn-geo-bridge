# Step 1 verification

Run from the project root with Python 3.11+ and uv.

```sh
uv sync
uv run pytest
```

Use `uv run pytest -v` to see individual cases. Pytest clears and reuses
`.pytest_tmp/` for temporary files. Keep user data outside it.

## What the tests check

- DD, DM and DMS inputs with ASCII, full-width, Chinese and Unicode symbols.
  Exact fractions preserve precision until rounding to eight decimal places.
- West and south produce negative values. A minus sign with any hemisphere,
  repeated directions, invalid minutes or seconds, out-of-range values,
  blank fields and extra text return structured errors.
- The synthetic fixture `sample_data/dirty_coords_sample.csv` has five points.
  ZK01–ZK04 convert successfully. ZK05 reports both invalid minutes and
  missing survey data. Tests check numeric results, original fields, output
  headers, counts and byte-for-byte preservation of the input.
- Batch tests cover custom columns, UTF-8 BOM input, mismatched axes, bounds
  before rounding, invalid headers, new directories, same-file paths, hard
  links and explicit overwrite of a separate output.

## Boundaries

Parsing uses deterministic regular expressions. DM and DMS require unit
markers. Without a hemisphere, a standalone coordinate may reach ±180°.
CSV latitude is limited to ±90°. An invalid axis stays blank in the output
while a valid companion value is retained.

Use comma-separated input with unique headers and consistent row widths.
Coordinate cleaning uses the shared encoding detector and decodes the CSV in memory.
Output is UTF-8 without a BOM. Reserve `lon_dd`, `lat_dd`, `parse_status` and
`parse_error` for the appended results. Data row numbering starts at 1.
Only pass `overwrite=True` after confirming replacement of a separate output.

Step 1 excludes LLM fallback, CRS checks or transformations, CASS conversion,
encoding detection or repair, a CLI and an MCP server.

# Step 2 verification — cass_dat_bridge

Run `uv sync`, `uv lock --check` and `uv run pytest -v` from the project root.
To isolate Step 2, run `uv run pytest -v tests/test_cass_dat_bridge.py`.

## What the tests check

- Five synthetic points in `sample_data/cass_points_sample.dat` round-trip through
  CSV and GeoPackage. Tests compare parsed values, check original input bytes,
  and verify headerless DAT, empty codes, feature code 141101 and negative or
  zero elevations. Fixed decimal output removes redundant fractional zeros.
- Parsing rejects headers, wrong field counts, empty IDs and non-finite values.
  IDs and codes cannot contain commas or line breaks. Tests cover GBK Chinese
  names, UTF-8 BOM, custom fields, optional codes and malformed CSV records.
- GeoPackage tests cover Point Z with unknown CRS and EPSG:4544, geometry
  precedence over conflicting attributes, 2D height fallback, missing heights,
  null codes, null or empty geometry, polygons and empty output layers.
- Strict mode rejects record errors before output creation. With `strict=False`,
  the report lists rejected records and writes only valid points. Missing
  required columns still fail the whole conversion. Tests check same paths,
  hard links, existing targets, failed replacements and removal of stale layers
  when a separate GeoPackage is explicitly replaced.

## Boundaries

DAT uses five comma-separated fields in ID,code,E,N,Z order. Blank DAT lines
are skipped. DAT and CSV errors use one-based physical starting lines, including
the CSV header in the count. GeoPackage features are numbered from one.
Numbers use finite Python floats. All records are validated in memory.
Text input tries UTF-8 with optional BOM, then GB18030. Output text is UTF-8.

Only the first GeoPackage layer is read. The layer argument names the output
layer. A 2D point requires a finite height attribute. A supplied CRS labels
GeoPackage output without transforming coordinates. Unknown CRS stays unset.
Confirm replacement before using `overwrite=True`, which replaces the whole
output file. Step 2 excludes CRS preflight, encoding repair (tool 3), Excel,
LLM calls, CLI and MCP server support.

# Step 3 verification — encoding repair and Excel coordinates

Run `uv sync`, `uv lock --check` and `uv run pytest -W error -v` from the project
root. To focus on Step 3, run the encoding tests and the Excel cases in
`tests/test_clean_dirty_coords.py`.

## What the tests check

- `sample_data/gbk_survey_points.csv` contains five synthetic GBK records.
  Both automatic detection and an explicit source encoding preserve the Chinese
  headers, rock descriptions and depth strings. Tests also cover UTF-8 with
  and without BOM, ASCII, GB2312, GB18030, short labels and quoted newlines.
- Tests generate GBK Shapefiles with no .cpg and with an incorrect UTF-8
  declaration. They check the conflict warning, exact attribute values,
  an 11-byte DBF field name, geometry, CRS and unchanged input sidecars.
  Other cases cover deleted records, truncated DBF input, unknown CRS,
  attribute-only CSV, custom layer names and FID/geom name collisions.
- `sample_data/messy_coords_sample.xlsx` has five synthetic points on the
  worksheet 测点. Numeric DD, ASCII DMS, full-width DMS and Chinese DMS
  succeed. ZK05 reports both invalid minutes and 待补测. Tests check both
  output formats, worksheet names and indices, custom columns, tiny numbers,
  booleans, missing values, duplicate headers and reserved output names.
- Tests compare source bytes, reject aliases and unapproved replacement,
  and verify an existing target survives invalid input or a failed staged write.

## Boundaries

`fix_cn_encoding` prefers valid UTF-8. GB encodings overlap and detection is
heuristic. A short GB18030-compatible CJK fallback receives confidence 0.85.
Use `source_encoding` for a known encoding. A manual choice reports 1.0.
Transcoding cannot recover text already lost or corrupted in valid UTF-8.
CSV assumes comma delimiters and a nonempty header. Output uses UTF-8 without
a BOM and LF record separators.

Default names end in `_utf8.csv` for CSV and `_fixed.gpkg` for Shapefiles.
Detection reads DBF field names and live character fields. GeoPackage avoids
further field-name truncation but cannot restore names already shortened.
No reprojection occurs. Choosing CSV discards geometry and CRS.

`clean_coords_excel` reads one .xlsx worksheet by zero-based index or name.
It exports values only, using cached formula results when available. Uncached
formulas may read as blank. Formatting, formulas and other sheets are omitted.
The coordinate rules and reserved columns match Step 1. Both new functions
validate in memory and stage outputs separately. Confirm replacement before
passing `overwrite=True`, which replaces the entire separate output file.

# Step 4 verification — CRS preflight and reprojection

Run `uv sync`, `uv lock --check` and `uv run pytest -W error -v` from the project
root. To isolate this step, run `uv run pytest -W error -v tests/test_crs_preflight.py`.

## What the tests check

- `crs_preflight_check` validates finite pairs and reports ranges, geographic
  bounds, possible swapped axes, web-map hints and Gauss-Kruger zone patterns.
  Tests check pyproj names for 3-degree zones including 35 (EPSG:4523) and
  6-degree zones including 18 (EPSG:4496), plus missing and conflicting prefixes.
- `crs_preflight_check_file` reads five synthetic E,N pairs from
  `sample_data/cgcs2000_zone35_sample.csv` and five unprefixed pairs from
  `sample_data/cass_points_sample.dat`. Tests compare original bytes, including
  generated GeoPackage and Shapefile inputs and their sidecars.
- `reproject_coords` requires valid source and target CRSs and nonblank
  justification. With EPSG:4523 to EPSG:4490, the first sample gives about
  105.001253° E, 30.621491° N. Tests verify XY order and cache hits.
  `get_cached_transformer` caches up to 64 CRS string pairs and uses
  `always_xy=True`. It is a low-level helper without preflight checks.

## Boundaries

Coordinate ranges suggest candidates only. Confirm the datum, zone and central
meridian from survey metadata. Six-digit Eastings alone cannot identify a zone.
Split multiple zones before using a single zone CRS. Mixed or unknown patterns
block reprojection. A GCJ-02/BD-09 warning flags a possible 100–700 m offset
without detecting or correcting it. Beijing54/Xi'an80 7-parameter transforms
are out of scope in the MVP and block reprojection.

CSV tries UTF-8 with optional BOM, then GB18030. Default lon,lat columns fall
back to E,N. Invalid CSV coordinate values or rejected DAT records fail the
inspection. Vector input uses the default layer and one XY representative
point per nonempty geometry. The layer CRS supplies a missing declaration.
Preflight writes no files. Reprojection returns new XY pairs in memory.

# Step 5 verification — CLI, MCP and optional transcription

From the checkout root, run `uv sync`, `uv lock --check`,
`uv run cn-geo-bridge --help` and `uv run pytest -W error -v`.
The final run passed all 191 cases (172 existing and 19 in
`tests/test_mcp_and_cli.py`) with warnings treated as errors.
Both README stdio configurations were also started from a Python FastMCP
client. Each returned exactly the four MVP tools via list_tools.

## What the tests check

- Configuration priority across CLI overrides, process variables, dotenv
  aliases and Ollama defaults. MockTransport checks the request, handling
  of borrowed and owned clients, and zero requests on deterministic hits.
- A mock transcription of 东经一百零四度二十三分四十五点二秒 yields
  `104°23'45.2"E`. The Python parser computes 104.39588889 and retains
  the original string. Invalid minutes, refusal, missing content, malformed
  choices, timeout and HTTP 500 all produce structured failures.
- `sample_data/coord_transcription_sample.csv` exercises transcription and
  rejection of a mock latitude just beyond 90° before rounding. The Excel
  sample verifies that only the unrecognized cell is sent for transcription.
- The in-process FastMCP client checks tool names, structured reports,
  mutually exclusive inputs, existing target protection and source bytes.
  CLI tests check JSON, exit codes, sheet names and indices, the stdio entry
  point and same-file rejection even with explicit overwrite.

## Final MVP boundaries

Fallback is off by default. Blank values, recognized out-of-range numbers
and axis errors do not trigger it. Only unrecognized coordinate text goes to
the selected endpoint. Tests require no running model and make no claim
about live Ollama accuracy. A syntactically valid mistranscription may pass
numeric checks. Compare results against original fields before use.

The CLI returns 1 for an invalid single coordinate or a processing error.
A completed batch or preflight report can contain errors or blockers even
when the command returns 0. The original four-tool MVP exposed no MCP reprojection.
The earlier format, CRS and separate-output restrictions still apply.

## 0.2.0 regression suite

Run `uv run pytest -W error -q -s tests/test_release_safety.py`. All fixtures are synthetic.
No customer files or live models were used.

- `irregular_survey.csv` tests failure after a valid row, with and without an existing
  destination. Short records, bad quotes and duplicate column mappings are rejected.
- `swapped_zone35.csv` exercises reversed projected axes. Tests also check Shanghai
  Web Mercator coordinates, bounds, mixed inputs, unsupported 3D systems, and
  conflicting or equivalent CRS metadata on generated SHP and GeoPackage files.
  Unrecognized projections are conservatively blocked. Digit patterns alone
  cannot distinguish all swaps, especially where both axes have similar magnitudes.
- `ambiguous_gbk.csv` contains 山、水、石、砂. For non-ASCII bytes without a BOM that
  decode differently as UTF-8 and GB18030, automatic repair keeps UTF-8 with a
  warning and heuristic confidence 0.5. Specifying GBK recovers the intended text.
- MCP tests check bounded CSV/XLSX details and CASS error previews. The generated
  100,000-row CSV test keeps 50 details, checks the last-row error and counts all
  output rows. Timing is informational, with no machine-dependent pass threshold.
  XLSX and CASS still load data in memory. The MCP limit controls record counts,
  not individual field sizes. CLI reports retain all rows by default.

## 0.2.1 regression suite

Run `uv run --locked pytest -W error -q`. The 0.2.1 suite contained 231 cases.

- `sample_data/crs_preflight_sample.xlsx` has two synthetic lon/lat points
  on Degrees and the five E/N points from `cgcs2000_zone35_sample.csv` on
  Zone35. Tests compare CSV and XLSX reports, check source bytes and exercise
  the default sheet, index 1 and the name Zone35 through Python, MCP and CLI.
- Generated workbooks cover Chinese survey X=Northing and Y=Easting, swapped
  axes, missing or repeated headers, duplicate mappings, missing sheets,
  empty tables and invalid cells. Errors use one-based worksheet row numbers,
  including the header. Numeric text is accepted. Blank cells, booleans,
  DMS text, non-finite numbers and formulas without cached values fail.
- The workbook is opened read-only with cached values. Formulas are never
  evaluated and cached values may be stale. Preflight reads one sheet and
  retains numeric pairs in memory. CLI digit-only sheet arguments are indices.
  Use a string in MCP or Python to select a digit-only sheet name.
- `fastmcp.Client(mcp).list_tools()` checks all four annotation flags, parameter
  descriptions and typed output fields. Calls check the original top-level
  JSON keys, including both coordinate result shapes and bounded previews.
  Safety hints describe capabilities and do not collect consent.

## 0.3.0 shared tools and profiles

Run `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`
and `uv run --locked pytest -W error -q`. The new tests use synthetic fixtures
and temporary files. No external model or project data is needed.

### Inspection

- `tests/test_inspect_table.py` covers all five formats. It checks a BOM,
  ambiguous GBK, a manual codec, malformed CASS lines, repeated and blank
  headers, short and long rows, sheet selection, empty sheets, missing and
  conflicting SHP sidecars, multi-layer GPKG selection and geometry-only layers.
- `sample_data/survey_axes.csv` has two synthetic CGCS2000 zone 35 records
  with Chinese headers, X as Northing and Y as Easting. Header matches only
  suggest possible fields. Confirm mapping and CRS separately.
- Counts exclude headers. Blank or whitespace-only fields and missing values
  count as null. Missing trailing fields are padded and surplus fields ignored
  with a warning. DAT counts only valid records. Duplicate and blank headers
  get distinct display names. Preview values and samples stop at 80 characters.
  A zero-row preview still returns up to three samples per field.
- Excel inspection reads cached values. Source encoding is heuristic for CSV,
  DAT and DBF. Missing DBF or SHX files are errors. Missing CPG or PRJ files
  trigger warnings. Vector previews omit geometries.

### Reprojection

- `tests/test_reproject_file.py` compares the zone 35 fixtures with EPSG:4490,
  and EPSG:4326 with EPSG:3857 in both directions. Tests check source bytes,
  original field values, formulas and other worksheets, point heights, polygon
  vertices, explicit target CRS, feature IDs, long nullable integer attributes,
  and user fields named `fid`, `geom` or `geometry`.
- Tests reject duplicate axes, malformed records, output collisions, wrong zones,
  conflicting layer CRS, swapped survey axes, missing evidence, legacy datums,
  file aliases and unapproved replacement. A simulated write failure leaves the
  old target intact. Invalid batches publish nothing. Successful reports have
  `failed_records=0`.
- Cached always-XY transformers run in both directions with error checking.
  The maximum Euclidean XY residual uses source units, before file serialization.
  A warning is emitted above 1e-6 degrees or 1e-3 linear units. A mocked inverse
  verifies the warning. Numerical reversibility cannot validate a datum.
- CSV is decoded as UTF-8 with optional BOM, falling back to GB18030, and
  exported as UTF-8. Resolve ambiguous encodings first. XLSX coordinates need
  numeric values or valid caches. Workbook copies retain formulas, but openpyxl
  can clear cached results and omit unsupported Excel objects. Recalculate in
  Excel when necessary. Batches are held in memory.
- GPKG exports one selected spatial layer. All XY vertices are transformed,
  leaving Z unchanged. Preflight and residuals use one representative point per
  feature. Missing or empty geometries abort export. The new file excludes
  other layers, project styles and database-specific relationships.
  Explicit overwrite replaces the entire separate destination.

### MCP and CLI

`tests/test_mcp_and_cli.py` exercises both launchers, invalid selections and
flag precedence over `CN_GEO_MCP_PROFILE`. In 0.3.0 all profiles exposed the
same six tools. The current FastMCP client test verifies all four
safety flags, input descriptions and concrete output fields, including both
union branches. It also compares CLI and MCP results, checks the 0–50 preview
limit and exercises exclusive file or coordinate mode (up to 500 pairs).

## 0.4.0 domain QC

Run `uv run --locked pytest -W error -q` for the offline suite. Test inputs
are synthetic. Both checks operate in memory without model calls.

### Survey point QC

- `tests/test_survey_point_qc.py` checks CSV, XLSX, CASS DAT and GeoPackage.
  With `z_col="Z"`, `sample_data/survey_qc_sample.csv` has eight records,
  five valid, four errors and five warnings. A row can have several issues.
  Valid rows have no errors. Blank elevation warns, invalid elevation errors.
- Tests cover exact zeros, non-finite values, blank IDs, inclusive bounds,
  axis warnings, projected E/N fallback, GBK, empty geometries, representative
  points, layer selection, extra DAT fields and nullable long integer IDs.
  DAT record numbers skip empty lines. A malformed field count invalidates XY.
- IDs are trimmed and case-sensitive. Compare each repeated ID to its first
  finite XY. An exact duplicate requires equal heights if both are known.
  Only XY separation above tolerance triggers an ID conflict. Height-only
  differences have no separate duplicate code. Check vertical control separately.
- Different-ID proximity flags the later row once, citing an earlier match.
  Zero tolerance uses exact XY keys. Positive tolerances use half-radius grid
  cells and a bounded neighbourhood. Dense neighbours use a semicircle search
  tree to avoid all-pairs scans. Tests compare against brute force on six
  cell arrangements and check 20,000 coincident points. Distances use input
  units, including degrees for geographic data. Axis warnings are heuristic.
- GPKG checks one point per geometry and reads Z only from a mapped attribute.
  Flagged tables include the feature key and WKT. They contain no spatial layer.

### Borehole strata QC

- `tests/test_borehole_strata.py` covers CSV, separate Excel files and two
  sheets of one workbook. With lithology and both layer elevation columns
  mapped, `sample_data/borehole_strata_sample.csv` against
  `sample_data/borehole_collar_sample.csv` yields four errors and four warnings.
  The examples include a 1 m gap, a 0.5 m overlap and unmatched boreholes.
- Tests check missing and duplicate collar IDs, missing coordinates, invalid
  elevations and final depths, contradictory single-table metadata, invalid
  depths and thickness, unordered and nested intervals, late starts, missing
  lithology, final depth coverage and elevation tolerance boundaries.
- Borehole count includes distinct nonblank strata IDs. For duplicate collars
  the first record supplies metadata. Single-table mode uses the first usable
  value of each mapped field per ID. Resolve conflicting values before relying
  on dependent checks. Depth increases downwards in metres. Layer elevation
  equals collar elevation minus depth. No unit or datum conversion is applied.
- Only intervals with an ID, finite acceptable depths and positive thickness
  enter continuity checks. Compare sorted intervals to the deepest covered
  boundary so a nested interval cannot create an artificial gap. Incomplete
  depth uses the maximum valid bottom. Source order and data-row IDs survive.

### Exports, CLI and MCP

- Tests check unchanged input bytes, protection of both paths even on overwrite,
  reserved flag headers, duplicate mappings, unsupported suffixes and failure
  during staged XLSX writing. Flagged tables include the selected survey or
  strata records only. Collar issues remain in the report. One-based data
  record numbers exclude headers. Counts refer to issues, not unique rows.
- Excel reads cached values and exports a new value-only sheet without styles,
  formulas or other sheets. Text that looks like a formula stays text in XLSX.
  CSV preserves raw fields. Import untrusted CSV fields as text. Short rows
  are padded, extra CSV fields rejected. Text detection can be ambiguous.
- `tests/test_mcp_and_cli.py` checks six core tools, seven each for GIS and
  hydrogeology and eight in all, with concrete schemas and safety hints.
  Both QC tools declare local export capability. Tests check 0–500 detail
  limits, omitted counts and untruncated CLI JSON and file exports.

## 0.5.0 dual-track comparison, hydrogeology QC and XLSX highlighting

Run `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`
and `uv run --locked pytest -W error -q`. All fixtures are synthetic and
desensitized; real-data backtesting remains deferred until user datasets arrive.

### Two-epoch coordinate comparison (`coord_compare` / `coord-compare`)

- `tests/test_coord_compare.py` covers CSV, XLSX, CASS DAT and GeoPackage
  comparisons, including mixed formats (e.g. DAT vs CSV), joined CSV/XLSX
  exports and optional `--highlight` cell fills (`FADBD8` red for errors,
  `FCF3CF` amber for warnings, keeping formula-like strings inert).
- Textual IDs preserve leading zeros (`"001"` != `"1"`). Duplicate IDs on
  either side are flagged and excluded from matching and added/removed counts.
- Deltas are strictly `new - baseline`. Planar RMSE is computed over valid XY
  pairs only, separate XY/Z comparison counts are reported, unavailable stats
  return `None`, and each tolerance-exceeding point is counted once.
- GeoPackage inputs retain CRS metadata, reject incompatible known CRSs and
  non-point geometries, never silently reproject, and warn when CRS is unknown
  or coordinates are geographic degrees (evaluated in raw source units).

### Pumping test & water-level QC (`pumping_test_check` / `pumping-check`)

- `tests/test_pumping_test.py` and `sample_data/pumping_test_sample.csv` test
  both `elevation` ($s = H_0 - H$) and `depth_to_water` ($s = D - D_0$) modes,
  numeric elapsed times and ISO/Excel datetimes, Chinese and English stage
  labels, and explicit static levels (never inferred from row 1).
- Time monotonicity and duplicates are checked in original row order per
  `(well, stage)` so recovery stages may reset elapsed time to 0 and permit
  zero discharge. Suspected unit-mix jumps and negative artesian water depth
  are emitted as warnings.

### Geotechnical lab physical-bound QC (`geotech_lab_check` / `geotech-check`)

- `tests/test_geotech_lab.py` and `sample_data/geotech_lab_sample.csv` test
  both `percent` and `fraction` ratio conventions, non-plastic markers (`NP`,
  `无塑性`), missing values (`无`), Atterberg consistency ($I_P$ in percentage points, $I_L$
  dimensionless, skipping derived checks when $I_P \le 0$), saturation bounds,
  void ratio, specific gravity, wet/dry densities, three-phase ($S_r e = w G_s$)
  and $\rho_d = \rho/(1+w)$ warnings, plus optional borehole collar depth checks
  protecting both input files.

### Field-table regression checks

`tests/test_review_regressions.py` covers the following cases.

- `review_lab.csv` keeps numeric checks active when another field contains NP.
  Dry density is compared with Gs/(1+e) assuming water density of 1 g/cm³.
  Differences above max(density_tolerance, 0.03 g/cm³) produce a warning.
- `review_water.csv` treats naive times as UTC, warns at transitions between
  naive and offset-aware times, and compares successive valid readings per
  well and stage. Blank static levels reuse the first explicit value for the
  well. Single-table borehole metadata can likewise be omitted after entry.
  Conflicting explicit values still trigger findings.
- QC skips empty CSV records and formatted trailing Excel rows. Coordinate
  cleaning skips fully blank rows and trims unused trailing Excel columns.
  With fallback enabled, the extra export field `via_llm` indicates attempted
  transcription, including failed attempts. The parser still checks the result.
- `review_big5.csv` verifies Big5 decoding with a warning. Statistical detection
  samples up to 1 MiB and checks the codec against the full file. Ambiguous
  inputs may require explicit source_encoding in fix_cn_encoding.
- Generated GeoPackages verify nullable integer CASS identifiers above 2^53.
  Mocked Linux and macOS calls verify exclusive rename flags and collision
  handling without hard links. If neither atomic mechanism works, publication
  fails. These mocks do not validate individual NAS or removable filesystems.

### MCP profiles & CLI

- `tests/test_mcp_and_cli.py` verifies exact profile counts (`core`: 6,
  `gis`: 8, `hydrogeo`: 9, `all`: 11), `ToolAnnotations`, concrete typed
  `output_schema`, bounded MCP `detail_limit` previews and full CLI reports.

## 0.6.0 real-world Chinese Excel layout & field-sentinel upgrades

Run `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`
and `uv run --locked pytest -W error -q`.

### Multi-row & merged headers + banner detection

- `tests/test_messy_headers.py` (38 tests) and `sample_data/lizheng_banner_survey.xlsx`
  verify `header_row` (>= 1) and `header_rows` (1–5) across CSV and XLSX in
  `inspect_table`, `survey_point_qc`, `coord_compare`, `borehole_strata_check`,
  `pumping_test_check` and `geotech_lab_check`.
- Vertical and horizontal Excel merges in the header band resolve cleanly without
  duplicate tokens; formatted trailing empty rows/columns are ignored while
  internal blank rows are retained to preserve 1-based data row indices.
- When `header_row == 1` on a sheet with a title/project banner, `inspect_table`
  emits an actionable warning suggesting the probable `header_row`.

### Lizheng / GB standard geotechnical & strata fields

- `sample_data/lizheng_strata_sample.csv` and `tests/test_borehole_strata.py`
  verify recorded layer `thickness_col` (`层厚(m)`) consistency against
  `bottom_depth - top_depth`.
- `sample_data/lizheng_geotech_sample.xlsx` and `tests/test_geotech_lab.py`
  verify merged-header extraction, single-column sample `depth_range_col`
  (`2.0-2.4`, `4.5~4.9m`, `11.0～11.4`, single depth `3.5`), `unit_weight_col`
  (`重度 kN/m3`, cross-checked against $\rho \cdot g$ and $\rho_d \cdot g$),
  and standard unmeasured sentinels (`/`, `-`, `—`, `NA`).
- `tests/test_pumping_test.py` verifies UTC `Z` ISO timestamps and `NA`/`/`
  missing sentinels in optional columns.

### External open-dataset smoke check

- An ephemeral local smoke check (not committed to the repository) ran
  `inspect-table` and `survey-qc` on the public `openwashdata/boreholeforensicspumpingtest`
  field CSV (203 boreholes), confirming clean inspection and flagging 19 real
  `same_coord_different_id` proximity warnings on 2-decimal GPS records. This
  real dataset directly motivated handling `NA`/`/`/`-` missing-value markers.

## 1.0.0 stable release verification & multi-dataset open-data backtest

Run `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`
and `uv run --locked pytest -W error -q`.

### Core header alignment & explicit Excel merged-data propagation

- `tests/test_v100_prereqs.py` and `tests/test_mcp_and_cli.py` verify:
  - `header_row` / `header_rows` (1–5) across `clean_coords_csv`,
    `clean_coords_excel`, `clean_coordinates`, `crs_preflight_check_file` and
    `reproject_coords_file`, plus rejection of non-default `header_row` and
    `header_rows` on `--raw`, MCP `raw`/`coords` pairs (note: CLI `crs-check`
    and `reproject` are file-only), `.dat`, `.gpkg` and `.shp`.
  - Opt-in `fill_merged_data=True` across `inspect_table` and all five QC tools
    (including the committed synthetic fixture `sample_data/merged_borehole_strata.xlsx`):
    only explicit Excel `merged_cells` ranges starting below the header band
    propagate anchor values into spanned data rows; merges crossing the
    header/data boundary emit a warning and never fabricate data values;
    genuinely unmerged blank cells remain missing; passing `fill_merged_data=True`
    when no input is `.xlsx` emits a clear warning.
  - Streaming XML `mergeCell` detection in `inspect_table` warning users when
    data-row merges exist while `fill_merged_data=False`.
- `tests/test_geotech_lab.py` additionally verifies:
  - Explicit `ratio_unit` (`percent` or `fraction`) enforcement whenever
    moisture, liquid limit, plastic limit or saturation columns are mapped
    (preventing silent misinterpretation of fraction values such as `Sr = 1.2`).
  - `sample_id_col=None` and CLI `--no-sample-id` (mutually exclusive with
    `--sample-id-col`) for borehole sample tables without a dedicated sample ID.

### Real public open-dataset backtest (ephemeral local runs, not committed)

All four datasets below were downloaded to a temporary directory, tested via
the CLI, and removed after verification:

| Public Dataset | Size | Tools Run | Real-World Findings & Outcome |
| --- | --- | --- | --- |
| `openwashdata/boreholeforensicspumpingtest` | 203 boreholes | `inspect-table`, `survey-qc` | Clean inspection; flagged 19 `same_coord_different_id` warnings; motivated `NA`/`/`/`-` missing markers |
| `Loop3D/dh2loop` (`DB_Collar_Export.csv` + `DB_Lithology_Export.csv`) | 132 collars / 4,349 strata rows | `inspect-table`, `survey-qc`, `borehole-check` | `<1s`; flagged 411 multi-lithology overlaps, 146 gaps, 27 orphan IDs, 31 nonzero starts, 25 incomplete depths, 18 unsorted rows, and 17 near-coincident collars |
| `plosi/pumping-test` (`constant_rate.csv` + `recovery.csv`, UTF-8 BOM) | 79 + 123 rows | `inspect-table`, `pumping-check` | 0 false positives (`79/79` and `123/123` valid); computed `max_drawdown` 20.91 m and 5.81 m |
| `Ariastiadi/SoilBoring` (`soil_boring_boreholes.csv` + `soil_boring_samples.csv`) | 3 collars / 51 samples | `inspect-table`, `borehole-check`, `geotech-check` | `borehole-check` 0 errors; exposed missing-`sample_id` ergonomics -> fixed with `--no-sample-id` / `sample_id_col=None`; re-test caught real row-10 error (`PL 32.7% >= LL 32.6%`, `PI = -0.1`) with 50/51 valid |

### Stable API contract (v1.0.0)

- Eleven deterministic tools across four MCP profiles (`core`: 6, `gis`: 8,
  `hydrogeo`: 9, `all`: 11), all publishing `ToolAnnotations` and concrete
  Pydantic `output_schema` definitions.
- All original inputs remain strictly read-only; all file writes stage
  atomically to separate destinations (`overwrite=False` by default).

## 1.1.0 – table recognition

Run `uv run pytest tests/test_recognition.py` offline. The two read-only tools
use the first 15 CSV records or worksheet rows to prefer the earliest recognized
layout, falling back to distinct matching labels. An optional unit row needs
two unit tokens or one parenthesized unit. Use explicit header_row and
header_rows (1–5) for other layouts. Only header names determine type.
CSV decoding reads the whole file. Multi-row XLSX uses the full merge-aware
reader. No model, filename classifier, CRS guess or QC execution is involved.
Unknown and ambiguous fields require review. The field limit defaults to 50.
Unit suffixes are hints only. An interval table with just a hole ID and two
depths is treated as strata. Chemistry indicators can suppress mixed tables.

Offline cases include `sample_data/recognition_ambiguous.csv`, Chinese
Lizheng-style synthetic tables, merged unit rows, GBK, duplicate names,
CLI/MCP parity and derived chemistry/survey headers. Profile counts are
core 8, GIS 10, hydrogeo 11 and all 13.

### Public header backtest, 2026-12-19

The first nine development files informed the aliases. Nine more were
added for regression checks (6/9 initially matched). After tuning these
18 matched. Two further repositories were held back until that point.
Their first run matched 5/8, including 3/4 supported tables and 2/4
out-of-scope tables. The two assays with lithology or Li/Sr were false
positives. ROCK_CODE was missed. After adding the chemistry guard and rock
code alias all 26 matched on replay. This is a regression score, not an
independent estimate. Examples include synthetic data and repeated layouts.
No external Chinese production workbook was validated.

Each link pins a source revision. Download to a fresh folder, run
`uv run cn-geo-bridge suggest-column-mapping PATH` on the default sheet
and compare table_type. Labels are manual by dataset role. Downhole
orientation, assay and composite tables should return unknown. QC counts
show selected mappings accepted by existing checkers, not verified values.
Pumping uses depth_to_water. Soil samples use percent and sample_id_col=None.
Ambiguous lithology is omitted. Third-party files stay outside the repository.

| Group | File | Expected | First | Replay | QC rows |
| --- | --- | --- | --- | --- | ---: |
| development | [soil_boring_boreholes.csv](https://raw.githubusercontent.com/Ariastiadi/SoilBoring/59579c7ef38a9ae48ba758c227bbeba28954da12/archive/template/soil_boring_boreholes.csv) | collar | collar | collar | — |
| development | [soil_boring_samples.csv](https://raw.githubusercontent.com/Ariastiadi/SoilBoring/59579c7ef38a9ae48ba758c227bbeba28954da12/archive/template/soil_boring_samples.csv) | geotech | geotech | geotech | 51 |
| development | [ThalangaML_Assays.csv](https://raw.githubusercontent.com/Loop3D/LoopResources/6455a65184c327314e841bc480618753a53b835f/examples/thalanga/ThalangaML_Assays.csv) | unknown | unknown | unknown | — |
| development | [ThalangaML_Geology.csv](https://raw.githubusercontent.com/Loop3D/LoopResources/6455a65184c327314e841bc480618753a53b835f/examples/thalanga/ThalangaML_Geology.csv) | strata | strata | strata | 64431 |
| development | [ThalangaML_collar.csv](https://raw.githubusercontent.com/Loop3D/LoopResources/6455a65184c327314e841bc480618753a53b835f/examples/thalanga/ThalangaML_collar.csv) | collar | unknown | collar | — |
| development | [ThalangaML_survey.csv](https://raw.githubusercontent.com/Loop3D/LoopResources/6455a65184c327314e841bc480618753a53b835f/examples/thalanga/ThalangaML_survey.csv) | unknown | unknown | unknown | — |
| development | [DB_Collar_Export.csv](https://raw.githubusercontent.com/Loop3D/dh2loop/f5a7ce19acb33a2fc37ae1fbfe10b4ef3b3d5ffd/data/export/DB_Collar_Export.csv) | collar | collar | collar | — |
| development | [DB_Lithology_Export.csv](https://raw.githubusercontent.com/Loop3D/dh2loop/f5a7ce19acb33a2fc37ae1fbfe10b4ef3b3d5ffd/data/export/DB_Lithology_Export.csv) | strata | strata | strata | 4349 |
| development | [DB_Survey_Export.csv](https://raw.githubusercontent.com/Loop3D/dh2loop/f5a7ce19acb33a2fc37ae1fbfe10b4ef3b3d5ffd/data/export/DB_Survey_Export.csv) | unknown | unknown | unknown | — |
| development | [collars.csv](https://raw.githubusercontent.com/Matt-Mendes-ai/geostrix/9222aad37099dc3bbd796dd9c143a1f14dc432ee/sample_data/collars.csv) | collar | survey | collar | — |
| development | [assay.csv](https://raw.githubusercontent.com/medkhinit-collab/GeoDataViz/74ab81d971dc2d17f9e78cf5eec530cba1666121/assay.csv) | unknown | strata | unknown | — |
| development | [collar.csv](https://raw.githubusercontent.com/medkhinit-collab/GeoDataViz/74ab81d971dc2d17f9e78cf5eec530cba1666121/collar.csv) | collar | collar | collar | — |
| development | [lithology.csv](https://raw.githubusercontent.com/medkhinit-collab/GeoDataViz/74ab81d971dc2d17f9e78cf5eec530cba1666121/lithology.csv) | strata | strata | strata | 5192 |
| development | [survey.csv](https://raw.githubusercontent.com/medkhinit-collab/GeoDataViz/74ab81d971dc2d17f9e78cf5eec530cba1666121/survey.csv) | unknown | unknown | unknown | — |
| development | [boreholeforensicspumpingtest.xlsx](https://raw.githubusercontent.com/openwashdata/boreholeforensicspumpingtest/fc1ea95987bcf4175c3ef65e9f54179162efdf42/inst/extdata/boreholeforensicspumpingtest.xlsx) | pumping | pumping | pumping | — |
| development | [constant_rate.csv](https://raw.githubusercontent.com/plosi/pumping-test/4440ae1bdb261127c5c94cb65ed2fbc6f85dacfd/data/constant_rate.csv) | pumping | pumping | pumping | 79 |
| development | [recovery.csv](https://raw.githubusercontent.com/plosi/pumping-test/4440ae1bdb261127c5c94cb65ed2fbc6f85dacfd/data/recovery.csv) | pumping | pumping | pumping | 123 |
| development | [step_drawdown.csv](https://raw.githubusercontent.com/plosi/pumping-test/4440ae1bdb261127c5c94cb65ed2fbc6f85dacfd/data/step_drawdown.csv) | pumping | pumping | pumping | 233 |
| holdout | [Ted-Lasso_assay.csv](https://raw.githubusercontent.com/Ted-Lasso/kwabre-gold-project/09ded6284215193bd684c6f8a823609f8eeea69f/assay.csv) | unknown | strata | unknown | — |
| holdout | [Ted-Lasso_collar.csv](https://raw.githubusercontent.com/Ted-Lasso/kwabre-gold-project/09ded6284215193bd684c6f8a823609f8eeea69f/collar.csv) | collar | collar | collar | — |
| holdout | [Ted-Lasso_composites.csv](https://raw.githubusercontent.com/Ted-Lasso/kwabre-gold-project/09ded6284215193bd684c6f8a823609f8eeea69f/composites.csv) | unknown | unknown | unknown | — |
| holdout | [Ted-Lasso_lithology.csv](https://raw.githubusercontent.com/Ted-Lasso/kwabre-gold-project/09ded6284215193bd684c6f8a823609f8eeea69f/lithology.csv) | strata | strata | strata | — |
| holdout | [YASHUJOSHI_assay.csv](https://raw.githubusercontent.com/YASHUJOSHI/geovector-3d-mcp/9b874bfb9e545e2f69ee39f0618fe34d21fd6005/data/benchmark_stuck_block/assay.csv) | unknown | geotech | unknown | — |
| holdout | [YASHUJOSHI_collar.csv](https://raw.githubusercontent.com/YASHUJOSHI/geovector-3d-mcp/9b874bfb9e545e2f69ee39f0618fe34d21fd6005/data/benchmark_stuck_block/collar.csv) | collar | collar | collar | — |
| holdout | [YASHUJOSHI_lithology.csv](https://raw.githubusercontent.com/YASHUJOSHI/geovector-3d-mcp/9b874bfb9e545e2f69ee39f0618fe34d21fd6005/data/benchmark_stuck_block/lithology.csv) | strata | unknown | strata | — |
| holdout | [YASHUJOSHI_survey.csv](https://raw.githubusercontent.com/YASHUJOSHI/geovector-3d-mcp/9b874bfb9e545e2f69ee39f0618fe34d21fd6005/data/benchmark_stuck_block/survey.csv) | unknown | unknown | unknown | — |


### Post-review replay of the same 26 files

The pre-review table above retains the earlier run. All original hashes were
checked before and after replay. Both API entry points matched the 26 expected
labels (17 supported, 9 unknown). No fresh holdout or Chinese production data
was used. The 8 earlier holdout cases now count as regressions.

- The 17 supported tables yielded 65 nonempty field suggestions (6 partially
  missing), 4 ambiguous parameters and 2 blocked columns. Nonempty does not
  imply correct units, valid numbers or a verified semantic match.
- The openwashdata XLSX declares A1 only. Reading actual sheet cells found
  203 records, all missing time and level. Both suggestions were blocked.
  The standalone geostrix collar had no matching strata file.
- Nine read-only QC calls covered 15 files and 80,827 input rows including
  six collar tables. Five strata/collar pairs used the same source project
  (Thalanga, dh2loop, GeoDataViz, Kwabre and GeoVector). For dh2loop the
  shared CollarID was selected manually, leaving ambiguous XY and lithology
  unmapped. SoilBoring used its matching collar for depth checks with
  sample_id_col=None and percent. The three plosi tables used depth_to_water.
  QC reported 595 errors and 8,566 warnings, not independently adjudicated.
- Tests include artificially short XLSX heights and widths, retained records
  after the header, ambiguous E/N and Li/Sr, mixed scales, and
  `sample_data/recognition_missing.csv`. Blank and missing markers count as
  missing, zero counts as present. A missing fraction of at least 0.5
  prompts review. Fully missing columns and incompatible recognized units
  are withheld. Unlabelled units still require manual confirmation.
  Only returned unambiguous fields are scanned. A detail limit of zero is
  not a completeness check. Mapping reads the selected table into memory.

## v1.2.0 project checks (2026-12-19)

Run `uv run pytest -W error tests/test_project.py` and
`uv run cn-geo-bridge project-check sample_data/project`. The four synthetic
tables exercise orphan and missing strata, gap, incomplete depth, overrun
and artesian review. Tests cover duplicate and invalid collars, leading zeros,
invalid intervals, finite values, tolerance, sheet and CSV locations, folder
boundaries, CLI counts and MCP truncation. Source bytes must remain unchanged.

Public replay after review, using the pinned v1.1 links above plus Demo1 below.
Counts are by role. SoilBoring uses its three collar rows twice for water.
Assays are sample intervals only. No chemistry checks. Hashes were unchanged.

| Project | Collar / strata / samples / water | Errors | Warnings |
| --- | --- | ---: | ---: |
| Thalanga | 5277 / 64431 / 81656 / - | 0 | 4557 |
| GeoDataViz | 250 / 5192 / 5192 / - | 9 | 0 |
| dh2loop | 132 / 4349 / - / - | 584 | 74 |
| SoilBoring | 3 / - / 51 / 3 | 0 | 0 |
| PyGSLIB Demo1 | 29 / - / 1882 / - | 15 | 0 |

Mappings (ID, final depth → detail ID, top, bottom):

- Thalanga HOLE_ID, DEPTH → Drillhole ID, From, To.
- GeoDataViz Hole_ID, Depth → Hole_ID, From, To.
- dh2loop CollarID, MaxDepth → CollarID, FromDepth, ToDepth.
- SoilBoring BoreholeID, TotalDepth_m → BoreholeID, DepthFrom_m, DepthTo_m.
  Water uses GroundwaterDepth_m with the same ID.
- New holdout Demo1 [collar](https://raw.githubusercontent.com/opengeostat/pygslib/c26c3bff20c7cc16583c94fb850e17600b9a610d/pygslib/data/Demo1/data/collar.csv)
  BHID, LENGTH → [assay](https://raw.githubusercontent.com/opengeostat/pygslib/c26c3bff20c7cc16583c94fb850e17600b9a610d/pygslib/data/Demo1/data/assay.csv)
  BHID, FROM, TO. A separate csv.DictReader + Decimal join checked unique IDs
  and compared max(FROM, TO) to LENGTH + 0.0001. All 15 overrun row numbers
  matched and neither check found unknown IDs. Babbitt lacked final depths
  and was excluded. These comparisons assume common depth units.

The holdout covers ID and interval bounds only. Other findings have no
independent ground truth. Sparse logging can produce legitimate gaps.
No accuracy estimate for Chinese production projects. Water coverage is
limited. No correction of units, trajectory or datum. Use text IDs, cached
Excel values and unmerged data. One source per role, tables read into memory.

## v1.3.0 single-hole SVG (2026-12-20)

Run `uv run pytest -W error tests/test_log.py`. The eight-bed ZK-01 example
checks a 24 m log with adjacent 0.25 m beds, proportional geometry and label
spacing. Other fixtures cover selected IDs, XML escaping, unknown intervals,
blank lithology, XLSX column mapping via MCP, CLI JSON, invalid depth,
overlap and exclusive publication. CSV row references count records including
blank lines. Only selected records are checked. Missing tails require collar QC.

Regression replay uses the three pinned lithology files from v1.1 above,
mapping their first four columns to ID, top, bottom and lithology. Run once
per unique ID with a fresh output, parse each SVG as XML and compare SHA-256
of each input before and after. All input hashes stayed unchanged.

- GeoDataViz yielded 249 SVGs with 5166 beds and 8 marked gaps.
  One additional hole was rejected for overlap with no output.
- Kwabre yielded 45 SVGs with 632 beds.
- GeoVector yielded 6 SVGs with 24 beds.

These are regression fixtures, not a fresh holdout. Only the synthetic
example was visually inspected. SVG text relies on locally available fonts.
The six pattern styles are illustrative and local to each log.

### Engineering draft and post-review checks

Run the README engineering example into a new file. Compare the physical
SVG dimensions and pattern rectangle heights with the assertions in
`tests/test_log.py`. The 36 m vertical fixture at 1:200 has a 180 mm
track and ends at elevation 16.36 m. Test cases include A3 at 1:500,
A4 at 1:100 overflow, absent vertical confirmation, duplicate collars,
inconsistent depth, numeric worksheet names, merged IDs, missing formula
caches, malformed decimals and MCP dispatch. The same three public files
were replayed in simple mode after fixes, with unchanged results. Only
synthetic engineering data was checked. Physical printing, regulatory
approval, external legends and inclined trajectories are outside this test.

## v1.3.1 linked observation tracks

Run `uv run pytest -W error tests/test_tracks.py` and the README linked
example. The synthetic A3 landscape fixture has two water levels, five
sample intervals, four SPT points, five DPT points and six RQD intervals.
Verify point coordinates, dense label spacing, dates, XML labels, CLI and MCP,
source preservation, exact Excel IDs, empty joins, path confinement, overflow,
vertical confirmation, invalid numbers, out-of-bounds and overlapping intervals.

Offline regression using the pinned Thalanga and SoilBoring CSVs listed above.
Only the track loader was tested on these public tables. Temporary UTF-8 CSV
extracts retained original numeric strings and used unique collar depths.
For the first 50 distinct Thalanga assay Drillhole IDs in file order, compare
all From, To and Sample ID tuples against independent Decimal parsing after
sorting by depth. Six-place validation originally rejected 26 holes. After
allowing 12-place observation depths all 851 tuples matched. SoilBoring
nonblank SPT_N values matched across BH-01/02/03 (12, 7, 9). DepthFrom_m
was a parser test anchor only, not a verified SPT location. Original hashes
were unchanged. The 301-hole simple-mode replay retained the previous results.
Public tests do not verify lithology interpretation, dense-sheet fit or
physical printing. Only synthetic data covered all five tracks together.

Release review regression checks include XLSX RQD with 0.75 stored under
a percentage format, explicit 0–100 values, missing units, invalid fractions,
and A4 water dates with midnight and non-midnight timestamps.

## v1.4.0 MCP native workflow, safety and project discovery

Run `uv run ruff check .`, `uv run ruff format --check .`, and
`uv run pytest -W error -q`. New tests live in
`tests/test_v140_mcp_experience.py` plus updated profile and parity assertions
in `tests/test_mcp_and_cli.py` and `tests/test_recognition.py`.

- **Strict boolean safety gate**: MCP and Python calls reject `"yes"`, `"true"`,
  `"false"`, `1`, `0` and `None` for `overwrite` and `use_llm_fallback`,
  leaving existing temporary destination hashes unchanged and making zero mock
  HTTP calls.
- **Interval-table role ambiguity**: Three-column interval tables
  (`bh_id`, `top_depth`, `bottom_depth` without lithology/thickness, including
  `sample_data/project/samples.csv`, `sample_data/project/strata.csv`, and
  renamed copies) return `table_type="unknown"`, `candidate_roles=["strata", "samples"]`,
  no `recommended_tool`, and explicit confirmations rather than running
  `borehole_strata_check`.
- **Profile awareness, drafts & `detail_limit=0`**: `suggest_column_mapping`
  reports `available_in_profile` per active MCP profile, emits ready-to-reuse
  `suggested_params` (verified end-to-end by passing the draft plus
  `ratio_unit="percent"` straight to `geotech_lab_check` on
  `lizheng_geotech_sample.xlsx`), and preserves `checked_rows` and `blocked`
  even when `detail_limit=0`.
- **Confidential inspection & wide-table bounds**: A 600-column CSV with a
  sentinel secret cell inspected with `include_samples=False, max_columns=50`
  omits all preview rows and per-column sample values (zero leakage of the
  secret token) and caps summarized columns to 50 (`omitted_columns=550`).
- **Read-only project discovery (`discover_geology_project` / `discover-project`)**:
  Verified on `sample_data/project` (existing `project.json`), a manifest-free
  copy (blocking ambiguous three-column interval tables without guessing from
  filenames and skipping subdirectories), `sample_data/engineering` (mapping
  collar/strata/samples/water cleanly while separating RQD/SPT/DPT tracks and
  feeding `draft_mapping` straight into `project_check`), and a secret-cell
  directory (confirming zero data cell text in output and ambiguous Chinese
  water column confirmation). CLI and MCP JSON outputs match identically.
- **Unified cross-tool locations & stateless pagination**: Verified identical
  `IssueLocation` (`source_file`, `sheet`, `source_row`, `data_row`, `column`,
  `record_id`) and canonical `category` between `borehole_strata_check` and
  `project_check` on `sample_data/project/strata.csv`, blank-row + multiline
  quoted CSV, and multi-sheet XLSX with title banners and merged headers.
  600-issue `project_check` pagination via `cursor` retrieves all 600 unique
  records across two pages with zero overlap, supports `record_id`/`issue_code`
  filtering, and rejects stale cursors after an input file is modified.
- **Protocol handshake**: Real MCP stdio `ClientSession.initialize()` verifies
  `server_info.version == "1.4.0"`, non-empty profile-aware `instructions`, and
  14 registered tools in `hydrogeo`. Live host LLM blind testing remains a
  separate manual step outside offline pytest.
- **Post-review regressions**: Covered invalid/path-escaping `project.json`
  manifests, multi-sheet XLSX `sheet=0`/`sheet=1` unmapped detection,
  single-letter data rows never leaking as headers in `discover_geology_project`,
  pre-write cursor validation (zero file side effects on invalid cursor),
  filter- and mapping-bound cursors, `coord_compare`/DAT `source_row` locations,
  Python-layer strict booleans (`strict`, `fill_merged_data`, `highlight`,
  `overwrite`), point-sample vs collar disambiguation, and truncated folder scans.
