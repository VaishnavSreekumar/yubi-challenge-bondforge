# BondForge

Deterministic `decimal.Decimal` (`prec=34, ROUND_HALF_EVEN`) bond pricing, curve bootstrapping, EBP book-building, and vectorized `float64` batch pricing engine (Python 3.12).

- **One command:** `make run` (or `.\scripts\run.ps1` on Windows PowerShell) — builds the pinned Docker image and runs the full pipeline on `data/samples/` in `< 60s`.
- **Outputs in `artifacts/`:** `validated_term_sheets.json`, `pricing.json`, `bookbuild.json`, `benchmarks.json`, `evaluation_report.json`, and self-contained `report.html`.
- **Reviewer checklist & proof matrix:** see [REVIEWER_GUIDE.md](REVIEWER_GUIDE.md).

---

## Overview

BondForge separates exact `Decimal` reference valuation from a vectorized NumPy `float64` pricing kernel backed by an explicit scope dispatcher and differential parity checks (`< 1e-9` across 10,000 bonds). All inputs are validated at the boundary with strict Pydantic v2 models and zero-float JSON/YAML parsing; core pricing, scheduling, day-count, curve, and book-building functions are pure and deterministic.

## Expected Output & Run Time

Running `make run` (or `.\scripts\run.ps1`) executes `bondforge run --input data/samples --out artifacts/` inside the pinned runtime container (`python:3.12-slim` by `sha256` digest, no network access) and writes:

- `artifacts/validated_term_sheets.json` — validated Pydantic term sheets (`6` sample instruments).
- `artifacts/pricing.json` — full-precision `Decimal` pricing, risk measures, and `full_precision_sha256` determinism hash.
- `artifacts/bookbuild.json` — EBP allotment, cut-off yield/price, point/arc/yield elasticity, and 2,000-resample bootstrap CI for `orderbook_01_in_gsec.csv` and `orderbook_02_in_corp_ncd.csv`.
- `artifacts/benchmarks.json` — quick-mode latency, throughput, and routing split (full `N=10,000` baseline in `evidence/benchmarks.json`: `1,328,950 bonds/s` pricing-only / `33,788 bonds/s` end-to-end, `1,169.8x` vs. extrapolated reference).
- `artifacts/evaluation_report.json` & `artifacts/report.html` — machine-readable summary and offline HTML report with inline SVG charts, QuantLib parity table, and JUnit-backed invariant board.

In full benchmark mode (`uv run bondforge bench`, `evidence/benchmarks.json`), `N=1,000,000` achieves `1,509,733 bonds/s` pricing-only (`1,329.0x` vs. extrapolated reference `880.27 us/bond`), `31,944 bonds/s` end-to-end (`30.64 us/bond` cache build), and `1514.17 MB` peak `tracemalloc` memory (`100.0%` fast path).

## Architecture

```mermaid
flowchart LR
    TS["Term Sheet (JSON/YAML)<br/>bondforge.io"] --> SCH["Schedule Generator<br/>bondforge.schedule"]
    CAL["Holiday Calendars & Conventions<br/>bondforge.conventions"] --> SCH
    SCH --> CF["Cash-Flow Matrix<br/>bondforge.instruments"]
    CF --> REF["Reference Decimal Engine<br/>bondforge.pricing"]
    CF --> FAST["Vectorized float64 FastPath<br/>bondforge.fastpath"]
    MKT["Market Quotes (CSV/JSON)<br/>bondforge.io"] --> CRV["Zero-Curve Bootstrap & Spreads<br/>bondforge.curves"]
    REF --> ANA["Risk, YTW/YTP, Demand & Elasticity<br/>bondforge.pricing / bondforge.demand"]
    FAST --> ANA
    CRV --> ANA
    ANA --> RPT["Evaluation JSON & SVG HTML Report<br/>bondforge.report"]
```

## Module Map

| Module | Responsibility |
| :--- | :--- |
| [src/bondforge/conventions/](src/bondforge/conventions) | Day-count fractions (`ACT/ACT_ICMA`, `ACT/ACT_IN_CORP`, `30/360*`, `ACT/365F`, `ACT/360`), business-day rules (`sebi_corp`), file-backed calendars |
| [src/bondforge/schedule/](src/bondforge/schedule) | Coupon & redemption schedule generation (annual, semi, quarterly, monthly, zero; EOM; short/long stubs) |
| [src/bondforge/instruments/](src/bondforge/instruments) | Cash-flow builder (fixed, zero, step-up, amortising, discount-bill) and out-of-sample term-sheet generator |
| [src/bondforge/pricing/](src/bondforge/pricing) | Exact `Decimal(prec=34)` reference pricer, ex-dividend accrued, Newton-Brent yield solver, DV01/convexity, callable YTW & puttable YTP |
| [src/bondforge/curves/](src/bondforge/curves) | Continuous ACT/365F `ZeroCurve`, sequential/Gauss-Seidel bootstrapping (`linear_zero`, `log_linear_df`, `monotone_cubic_log_df`), Z/G/I spreads |
| [src/bondforge/demand/](src/bondforge/demand) | EBP order-book validation, deterministic allotment (`uniform_yield`, `multiple_yield`), arc/point/yield elasticity, 2,000-resample bootstrap CI |
| [src/bondforge/fastpath/](src/bondforge/fastpath) | Cached NumPy `float64` batch pricer, scope dispatcher with reference fallback, chunked multiprocessing, benchmark harness |
| [src/bondforge/io/](src/bondforge/io) | Strict Pydantic v2 `TermSheet`, zero-float JSON/YAML parser, market-quote QA |
| [src/bondforge/cli/](src/bondforge/cli) | Typer CLI (`run`, `price`, `bench`, `report`, `gen`, `invariants`) |
| [src/bondforge/report/](src/bondforge/report) | Inline SVG chart generators, JUnit-backed invariant board, `evaluation_report.json` & `report.html` renderer |

## Running Tests, Benchmarks & Oracle

Requires `uv` (Python 3.12):

```bash
uv sync --frozen
make verify                           # ruff check, ruff format --check, mypy --strict, pytest + junit.xml
uv run pytest -m stress -v            # 1M chunked fastpath (< 500 MB), 50k ref, 5k generated sheets
uv run bondforge bench                # full benchmark -> artifacts/benchmarks.json & benchmarks/RESULTS.md
uv run bondforge report               # render artifacts/report.html & artifacts/evaluation_report.json
uv sync --frozen --group test-oracle  # install QuantLib oracle group
uv run pytest tests/oracle -m oracle  # QuantLib parity suite -> artifacts/parity.json
```

## Supported Conventions Matrix

| Dimension | Supported Values | Reference |
| :--- | :--- | :--- |
| Day Counts | `ACT/ACT_ICMA`, `ACT/ACT_ISDA`, `ACT/ACT_IN_CORP`, `ACT/365F`, `ACT/360`, `30/360`, `30E/360`, `30E/360_ISDA` | ISDA 2006 §4.16, ICMA Rule 251, RBI G-Sec primer (`30/360`; month-end variant assumed, ADR-0003); SEBI rule to be verified (ADR-0003) |
| Business-Day Rules | `following`, `modified_following`, `preceding`, `modified_preceding`, `unadjusted`, `sebi_corp` | [docs/adr/0003-indian-market-conventions.md](docs/adr/0003-indian-market-conventions.md) |
| Frequencies | `annual` (1), `semi_annual` (2), `quarterly` (4), `monthly` (12), `zero` (0) | [src/bondforge/io/schema.py](src/bondforge/io/schema.py) |
| Coupon / Structure | `fixed`, `zero`, `step_up`, `amortising`, `discount_bill`, callable, puttable, ex-dividend (`record_date_days`) | [src/bondforge/instruments/cashflows.py](src/bondforge/instruments/cashflows.py) |
| Curve Interpolation | `linear_zero`, `log_linear_df`, `monotone_cubic_log_df` (Fritsch-Carlson) | [docs/adr/0005-curve-interpolation-choice.md](docs/adr/0005-curve-interpolation-choice.md) |
| Book-Building Modes | `uniform_yield`, `multiple_yield` with `pro_rata` / `time_priority` tie-breaking | [docs/adr/0006-book-building-and-elasticity-model.md](docs/adr/0006-book-building-and-elasticity-model.md) |

## License

MIT — see [LICENSE](LICENSE).
