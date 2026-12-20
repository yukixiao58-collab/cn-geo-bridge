# Security and privacy

## Local processing

The CLI and stdio MCP server process local survey and geology files on your
machine by default. All sixteen tools work without a model. Coordinate
arithmetic, validation, table discovery and file parsing run locally in Python.
Initial package installation can require network access.

Your MCP client receives tool arguments and results. Reports can contain
paths, point IDs, coordinates, rejected lines and CRS metadata. A client may
forward these to its own model or logs. For confidential work, check the
client's data policy, use `inspect_table(..., include_samples=false)` or
`discover_geology_project` (which never return cell sample values), or run the
CLI locally. A preview limit reduces the number of records returned but does
not redact them unless `include_samples=false`.

## Optional transcription

Only `clean_dirty_coords` offers LLM fallback. It is off by default.
`use_llm_fallback=true` or `--llm-fallback` sends unrecognized coordinate
text, including any extra text in that cell, to the configured OpenAI-compatible
endpoint. The default is local Ollama at `http://localhost:11434/v1`.
CLI options, environment variables and the working directory's `.env` can
override it. Check both `CN_GEO_LLM_*` and `OPENAI_*` settings.

Confirm the endpoint and obtain permission before enabling fallback on
confidential data. Leave it off if disclosure is prohibited. Keep keys out of
shell history, commits, screenshots and reports.

## File safety

Inputs are read-only. Preflight writes no output. Exports require a separate
destination and refuse replacement by default. Confirm the destination with
the user before setting `overwrite=true` or `--overwrite`. Replacement affects
the entire output file, including every layer of a GeoPackage. MCP safety
annotations are hints to clients. They cannot verify a person's consent.

## Reporting vulnerabilities

Use **Report a vulnerability** in the repository's Security tab if available.
If unavailable, open a public issue titled **Request for private security
contact** with no technical details and wait for a maintainer to arrange a
private channel. Share the affected version, platform, impact and a minimal
synthetic reproducer privately. Never upload confidential survey data,
credentials or unredacted logs, even in private reports.
