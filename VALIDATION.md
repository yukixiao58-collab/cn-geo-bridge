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

Use comma-separated UTF-8 input with unique headers and consistent row widths.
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
flag precedence over `CN_GEO_MCP_PROFILE`. A FastMCP client lists exactly six
tools for each of `core`, `gis`, `hydrogeo` and `all`. It verifies all four
safety flags, input descriptions and concrete output fields, including both
union branches. It also compares CLI and MCP results, checks the 0–50 preview
limit and exercises exclusive file or coordinate mode (up to 500 pairs).
