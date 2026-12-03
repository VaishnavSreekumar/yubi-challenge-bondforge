# AI Audit Log

This log records any bugs, wrong formulas, or wrong assumptions produced by AI assistance during development that were caught by tests or review, along with the fix and guarding test. Entries are never fabricated.

| Date | Phase | What was wrong | How detected | Fix | Guarding test |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-12-03 | Phase 1 | `pyproject.toml` declared `readme = "README.md"` before `README.md` was created, breaking `hatchling` editable build. | `uv sync --frozen` failed with `OSError: Readme file does not exist: README.md`. | Created `README.md` and re-ran `uv sync --frozen`. | `uv sync --frozen` in CI `verify` job |
| 2026-12-03 | Phase 1 | 4 lines in `src/bondforge/io/loader.py` and `schema.py` exceeded the 100-char limit (`E501`), and 3 files needed formatting. | `uv run ruff check .` and `uv run ruff format --check .`. | Ran `uv run ruff format .` and verified clean lint/format. | `ruff check .` and `ruff format --check .` in CI `verify` job |
| 2026-12-03 | Phase 1 | Unescaped `[0]` in `pytest.raises(..., match="call_schedule[0].date")` acted as a regex character class instead of literal `[0]`. | `pytest` failed on `test_malformed_term_sheets_rejected[<lambda>-call_schedule[0].date]`. | Escaped regex to `r"call_schedule\[0\]\.date"`. | `tests/test_schema.py::test_malformed_term_sheets_rejected` |
