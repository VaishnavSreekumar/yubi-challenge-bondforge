# BondForge

![Coverage](https://img.shields.io/badge/coverage-%E2%89%A590%25-brightgreen)
![Python](https://img.shields.io/badge/python-3.12-blue)

Deterministic, high-precision bond pricing engine for the **Yubi Engineering Campus Challenge (Problem 1)**.

## Quick Start (One Command)

On Linux / macOS / WSL / Git Bash:

```bash
make run
```

This builds the pinned multi-stage Docker image and runs the full pipeline on `data/samples/`, writing outputs to `artifacts/` and printing total elapsed time.

### Windows PowerShell / Raw Docker Fallback

On Windows PowerShell:

```powershell
.\scripts\run.ps1
```

Or using raw Docker commands directly:

```bash
docker build -t bondforge:latest .
docker run --rm -v "$(pwd)/data:/app/data:ro" -v "$(pwd)/artifacts:/app/artifacts" bondforge:latest run --input data/samples --out artifacts/
```

## Development & Verification

Requires `uv` (managing Python 3.12):

```bash
uv sync --frozen
make verify   # ruff check, ruff format --check, mypy --strict, pytest
```

## Architecture

- `src/bondforge/conventions/` — Day-count fractions, business-day rules, holiday calendars
- `src/bondforge/schedule/` — Coupon & redemption cash-flow schedule generation
- `src/bondforge/instruments/` — Instrument models
- `src/bondforge/pricing/` — Reference `decimal.Decimal` (`prec=34, ROUND_HALF_EVEN`) pricing engine
- `src/bondforge/curves/` — Yield curves & discounting
- `src/bondforge/demand/` — Price elasticity of demand models
- `src/bondforge/fastpath/` — Vectorized NumPy fast path
- `src/bondforge/io/` — Pydantic v2 schema & zero-float JSON/YAML loaders
- `src/bondforge/cli/` — Typer CLI (`bondforge`)
- `src/bondforge/report/` — Report generation

## License

MIT — see [LICENSE](LICENSE).
