# Project Engineering Rules

## Tech Stack & Packaging
- Language: Python 3.11+
- Package manager: `uv` (always maintain `pyproject.toml` and `uv.lock`, support zero-config run via `uvx` or `uv run`).
- Code style: modular, typed (type hints + Pydantic models for structured outputs), beginner-readable with concise docstrings.

## Hard Constraints (DO NOT VIOLATE)
1. **Deterministic vs. AI Separation**: All math, coordinate transformations, depth/interval checks, and file format parsing MUST be written in pure deterministic Python with unit tests (`pytest`). NEVER ask an LLM to calculate numbers or coordinates.
2. **Read-Only Safety Gate**: Never modify or overwrite user input files in place. Always read original files in read-only mode and write outputs to a new file or dedicated output directory. Any batch overwrite requires explicit user confirmation.
3. **Offline/Local LLM Ready**: Any LLM call MUST use an OpenAI-compatible client interface with configurable `base_url`, `api_key`, and `model` (via `.env` or CLI args), so it works seamlessly with local Ollama models for confidential engineering data.
4. **No Over-Engineering**: Stick strictly to the MVP scope in `SPEC.md`. Do not add databases, user auth, heavy web frameworks, or unrequested abstractions.
5. **Verifiable Delivery**: Every core processing function must include at least one `pytest` unit test and a desensitized sample file in `sample_data/`. Maintain a `VALIDATION.md` documenting test cases and known boundaries.