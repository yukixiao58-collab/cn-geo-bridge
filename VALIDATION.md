# Step 1 verification

Run from the project root with Python 3.11+ and uv.

```sh
uv sync
uv run pytest
```

Use `uv run pytest -v` to see individual cases. Pytest clears and reuses
`.pytest_cache/cn-geo-bridge-tmp/` for temporary files. Keep user data outside it.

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
