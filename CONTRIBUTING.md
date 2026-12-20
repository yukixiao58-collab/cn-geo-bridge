# Contributing to CN-Geo-Bridge

Keep changes within the sixteen tools and profile scope in [SPEC.md](SPEC.md)
and follow [AGENTS.md](AGENTS.md). Discuss scope changes in an issue first.

## Safe examples

Use invented coordinates, project names and IDs. Never attach confidential
or unredacted survey files, sidecars, screenshots, paths, API keys or logs.
Create a small synthetic example from scratch. Include the package version,
OS, command or MCP arguments, expected result and observed result. Follow
[SECURITY.md](SECURITY.md) for vulnerabilities.

## Development

Use Python 3.11+ and uv. From the repository root run

```sh
uv sync --locked
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run --locked pytest -W error -q
uv build
```

Pytest clears its temporary directory. Keep real data outside `.pytest_tmp/`.
When changing dependencies, update both `pyproject.toml` and `uv.lock`.

## Pull requests

- Keep parsing, calculations and validation deterministic. Mock any optional
  transcription endpoint in tests.
- Preserve read-only inputs and require confirmation before replacing a
  separate output. Test failure paths and original file bytes.
- Include pytest coverage and a synthetic fixture in `sample_data/` for core
  processing changes. Document test cases and boundaries in [VALIDATION.md](VALIDATION.md).
- Explain the change, compatibility impact and checks run. Review the diff
  for secrets, real locations and generated files before submission.
