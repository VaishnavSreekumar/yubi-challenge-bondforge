# ADR-0007: Dual-Engine Architecture (`Decimal` Reference vs NumPy `float64` Fast Path)

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

Fixed-income valuation requires exact `Decimal` (`prec=34, ROUND_HALF_EVEN`) arithmetic for auditability and zero binary rounding drift, while portfolio/risk stress runs require high throughput across 100k–1M+ bonds.

## Decisions

### 1. Single Source of Truth for Cash-Flow Conventions
- Cash-flow schedules and day-count fractions are **never** duplicated in the fast path. `build_fast_batch` calls `get_cached_cash_flows` (backed by Phase 3 `build_cash_flows` and cached by canonical term-sheet SHA-256) and packs precomputed amounts and exponents into padded NumPy `float64` arrays + boolean masks.

### 2. Explicit Scope Dispatcher
- The fast path supports `fixed`, `step-up`, `amortising`, `zero`, `discount-bill`, and `record_date_days > 0` (ex-dividend).
- Bonds with irregular stubs (`any(cf.is_stub)`) or `money_market_final_period` on a single remaining period are routed explicitly to the reference `Decimal` engine. Routing counts (`fast_count`, `reference_fallback_count`, `fast_pct`) are reported in `BatchPriceResult` and `benchmarks.json`.

### 3. Parity & Determinism Scope
- Differential parity is enforced across 10,000+ diverse bonds and 300 Hypothesis adversarial cases: `|fast - reference| < 1e-9` per 100 face for price and `< 1e-9` for yield.
- **Determinism hashes** (`full_precision_sha256`) apply strictly to `Decimal` outputs (`validated_term_sheets.json`, `pricing.json`, `bookbuild.json`). `benchmarks.json` (wall-clock timings) is excluded from determinism hashes, and `float64` fast-path outputs are verified by numerical tolerance (`< 1e-9`) rather than bit-exact hashes (since SIMD/BLAS reduction order can vary across CPUs).

### 4. 10x-Scale Bottlenecks & Remedies
- Current bottlenecks at 1M+ heterogeneous bonds are Python-side `build_fast_batch` matrix packing and NumPy temporary array allocations.
- **Remedies for 10x+ further scale:** (a) Rust/PyO3 or Numba fused Newton/PV kernels (eliminating intermediate `(N, M)` allocations), (b) Apache Arrow columnar input (zero-copy ingestion without Pydantic per-row overhead), and (c) horizontal sharding across workers/nodes.
