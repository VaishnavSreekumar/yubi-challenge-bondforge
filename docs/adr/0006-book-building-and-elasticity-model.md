# ADR-0006: EBP Book-Building Allotment & Price Elasticity of Demand

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

Indian private-placement debt issuances on Electronic Book Provider (EBP) platforms collect investor bids `(investor_id, lots, bid_yield, timestamp)` to discover a cut-off yield for a target issue size (with optional green-shoe) and allocate integer lots. Alongside allotment, BondForge quantifies the price and yield elasticity of demand with bootstrap confidence intervals.

## Decisions

### 1. EBP Book-Building & Tie-Breaking
*(Specific tie-breaking rule: to be verified against current SEBI EBP guidelines.)*

- **Cumulative demand & cut-off:** Bids are aggregated into a step function $Q(y)$ ordered by ascending `bid_yield` (equivalently descending dirty price $Q(P)$). The cut-off yield $y^*$ is the lowest yield where $Q(y^*) \ge \min(\text{target\_lots}, \text{total\_demand})$.
- **Reference coupon for $Q(P)$:** In a fresh EBP issue where the coupon is set at the cut-off, $Q(P)$ is computed using the term sheet's indicative coupon; price elasticity is measured relative to that reference bond.
- **Allotment modes:** `uniform_yield` clears all allotted bids at $y^*$; `multiple_yield` clears each allotted bid at its own `bid_yield` and reports the allotment-weighted average yield.
- **Row-order invariance:** Under `pro_rata`, marginal lots at $y^*$ are allocated via Hamilton largest-remainder integer rounding with deterministic secondary key `(investor_id, timestamp)`. Under `time_priority`, marginal bids are ordered by `(timestamp, investor_id)`. Both modes are strictly invariant to input row order.

### 2. Elasticity & NumPy `float64` Statistical Estimation
- Each distinct `bid_yield` is priced **once** via the Phase 3 `Decimal` reference engine and cached (`yield -> dirty_price`).
- Log-log OLS regression ($\ln Q = a + e_P \ln P$) and the **2,000-resample investor-level bootstrap** run in `NumPy float64` with a seeded `np.random.default_rng`. The `Decimal` mandate governs cash amounts, schedules, and prices; estimating a statistical regression parameter and percentile CI is statistical inference, not money math.
- Degenerate resamples ($< 3$ distinct price levels) are skipped and counted (`skipped_resamples`); if `skipped_resamples / bootstrap_resamples > 0.05`, `ci_reliable` is flagged `False`.
- **Bootstrap limitations & remedies:**
  - The investor-level bootstrap assumes i.i.d. investors. **Concentrated books** (where a few large institutional bids hold most of the lots) violate this assumption and inflate CI widths, as demonstrated in `test_concentrated_book_limitation_evidence`; a **stratified bootstrap** (resampling within bid-size buckets) or **weighted bootstrap** is the standard remedy.
  - Slight finite-sample under-coverage of the percentile bootstrap (`0.925` empirical vs nominal `0.95` in 200-trial calibration, with false coverage at $e + 0.50$ of `0.035` and power to reject $e + 0.50$ of `0.965`) is expected; **BCa (bias-corrected and accelerated)** intervals are the standard refinement.

### 3. Duration Identity
- Using dirty price $P$ and Phase 3 modified duration $D_{\text{mod}}$ at $y^*$:
  $$\frac{dP}{dy} = -D_{\text{mod}} P \implies e_y = -e_P \, D_{\text{mod}} \, y^*, \qquad e_P = -\frac{e_y}{D_{\text{mod}} \, y^*}$$
- Yield elasticity is guarded against $y^* \le 0$ with `UndefinedYieldElasticityError`.

## Consequences

- `200` calibration trials $\times$ `2,000` bootstrap resamples execute in a few seconds in CI while keeping all bond pricing in exact `Decimal`.
- Allotment outputs are bit-identical under arbitrary permutations of input bid rows.
