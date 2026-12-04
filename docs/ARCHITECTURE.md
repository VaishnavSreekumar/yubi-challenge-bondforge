# BondForge Architecture

## 1. Design Principles

1. **Pure core, I/O at edges:** `conventions`, `schedule`, `instruments`, `pricing`, `curves`, `demand`, and `fastpath` contain pure functions over immutable dataclasses or frozen Pydantic models. File parsing and writing live strictly in `io/`, `cli/`, and `report/`.
2. **Decimal-first reference path:** All monetary quantities, coupon rates, yields, year fractions, and discount factors in the reference engine use `decimal.Decimal` with `Context(prec=34, rounding=ROUND_HALF_EVEN)` (`DECIMAL_CONTEXT`). Python `float` is rejected at JSON/YAML parse time (`parse_float=Decimal` / `SafeLoader` float-tag rejection).
3. **Explicit fast-path boundary:** `bondforge.fastpath` converts precomputed cash-flow schedules into dense NumPy `float64` matrices keyed by term-sheet hash, routing irregular stubs and `money_market_final_period` instruments back to the `Decimal` reference engine.

## 2. Data Model

```
TermSheet (frozen Pydantic v2)
  ├─► SchedulePeriod[] (date intervals, ref periods, stub flags)
  │     └─► CashFlow[] (pay_date, accrual_start/end, coupon, principal, outstanding_before)
  │           ├─► PricingResult / RiskMeasures (Decimal dirty/clean/accrued, dur, conv, DV01)
  │           └─► FastPathBatch (dense float64 matrices, cached by term-sheet SHA-256)
  ├─► MarketQuoteRecord[] + QA flags (stale, crossed, negative, duplicate)
  │     └─► ZeroCurve (ACT/365F continuous rates, log-DFs, Fritsch-Carlson tangents)
  └─► OrderBook + BidEntry[]
        └─► BookBuildResult (exact integer lots) + ElasticityResult (float64 bootstrap CI)
```

## 3. Typed Error Model

Malformed inputs or numerical edge cases never surface raw tracebacks from the CLI:

- `BondForgeInputError` (`bondforge.io.loader`): malformed JSON/YAML, unsupported floats, schema/ISIN validation failures, invalid CSV order books.
- `CalendarCoverageError` (`bondforge.conventions.calendars`): date outside loaded calendar coverage bounds.
- `InvalidYieldError`, `PricingInputError`, `YieldConvergenceError` (`bondforge.pricing.engine`): non-finite or out-of-domain yields/prices or solver non-convergence.
- `CurveBootstrapError`, `CurveConvergenceError` (`bondforge.curves.bootstrap`): unbracketed node rate or Gauss-Seidel sweep limit (`max_sweeps`) exceeded.
- `InsufficientDemandLevelsError`, `UndefinedYieldElasticityError` (`bondforge.demand.elasticity`): `< 3` distinct price levels or zero cut-off yield.

## 4. Determinism Strategy

- **Reference & book-building artifacts** (`validated_term_sheets.json`, `pricing.json`, `bookbuild.json`): sorted JSON keys (`sort_keys=True`), fixed seed (`seed=42`) for bootstrap resampling, deterministic tie-breaking (`time_priority` / `pro_rata`), and SHA-256 hashes (`full_precision_sha256`) computed over canonical compact JSON.
- **Chunked multiprocessing:** `bondforge.fastpath` preserves input row order across worker chunks so multi-process and single-process outputs are bit-identical.
- **Canonical report hashing:** `evaluation_report.json` and `report.html` include runtime metadata that naturally varies across machines and invocations. `canonical_evaluation_payload()` strips the following volatile fields before hashing:
  - `git_sha`
  - `generated_at_utc`
  - `run_time_sec`
  - `junit_timestamp`
  - `benchmarks`

## 5. 10x Scale Plan (1M → 10M+ Bonds)

1. **Chunked streaming (`chunk_size`):** `price_batch_fast` already supports bounded-memory chunked evaluation (`< 500 MB` `tracemalloc` peak for `1,000,000` bonds). At 10M+ bonds, stream term-sheet batches from Parquet/Arrow IPC directly through fixed-size chunks (`chunk_size=100_000`) without materializing all `TermSheet` objects simultaneously.
2. **Persistent cash-flow matrix cache:** Persist `(term_sheet_sha256 -> CashFlowMatrix)` in memory-mapped NumPy/Arrow buffers so market-tick repricing skips Python schedule construction completely (`~28-30 us/bond` saved).
3. **Compiled inner kernel:** Move the dense `(N, K)` discount loop and Newton-Raphson yield solver to a C/Cython or Rust (`PyO3`) SIMD kernel, releasing the GIL across worker threads without IPC pickling overhead.
