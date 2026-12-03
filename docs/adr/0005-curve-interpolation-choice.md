# ADR-0005: Zero-Curve Conventions, Fritsch-Carlson Interpolation & Deterministic YTW

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

Curve-based bond pricing, spread analytics, and callable/puttable yield analysis require unambiguous definitions for curve time/compounding, interpolation monotonicity, sequential bootstrap locality, and the boundary between deterministic yield-to-worst and stochastic option-adjusted valuation.

## Decisions

### 1. Curve Time & Compounding Conventions
- `ZeroCurve` stores **continuously compounded zero rates** `r(t)` against **`ACT/365F`** year fractions `t = (d - curve_date).days / 365`:
  $$\text{DF}(t) = \exp(-r(t) \cdot t)$$
- Explicit conversion helpers `periodic_to_continuous(r, f) = f * ln(1 + r/f)` and `continuous_to_periodic(r, f) = f * (exp(r/f) - 1)` are provided in `src/bondforge/curves/bootstrap.py`.
- **Z-spread** is a constant `z` added to the continuously compounded zero rate: $\text{DF}_z(t) = \exp(-(r(t) + z) \cdot t)$.
- **G-spread** is bond YTM minus the linearly interpolated government benchmark yield at maturity; **I-spread** is bond YTM minus the interpolated swap/par rate in the bond's own compounding convention.

### 2. Interpolation: Fritsch-Carlson Monotone Cubic Hermite on `ln(DF)`
- Supported methods: `linear_zero`, `log_linear_df`, and `monotone_cubic_log_df` (Fritsch-Carlson monotone cubic Hermite interpolation on `ln(DF)`).
- **Why Fritsch-Carlson over Hagan-West monotone-convex:** Fritsch-Carlson guarantees monotonicity of `ln(DF)` on every monotone interval, so strictly positive input forward rates produce strictly positive interpolated forward rates, while being closed-form and straightforward to verify in pure `Decimal` (`prec=34`). Hagan-West piecewise-quadratic forward interpolation is a natural future extension if $C^1$ forward-rate smoothness is required.

### 3. Deterministic YTW / YTP Scope & Hull-White Extension Path
- `yield_to_worst` and `yield_to_put` compute deterministic yields to each unadjusted exercise date using the schedule's exercise price (`% of face_value`), returning `YTW = min(YTM, *YTCs)` and `YTP_opt = max(YTM, *YTPs)`.
- **Out of scope:** Call notice periods and Bermudan/American stochastic exercise value are out of scope for Phase 4.
- **Hull-White extension path:** A 1-factor Hull-White trinomial tree ($dr = (\theta(t) - a r)\,dt + \sigma\,dW$) calibrated to `ZeroCurve.df(t)` with backward induction (`max(hold_value, call_price)` / `min`) would price Bermudan exercise and Option-Adjusted Spread (OAS).

## Consequences

- Sequential bootstrapping preserves strict locality: perturbing instrument $k$ leaves all nodes $< T_k$ bit-identical.
- Equivalence with Phase 3 `price_from_yield` holds when curve DFs match `(1 + y/f)^(-n_i)` at coupon dates, whereas an `ACT/365F` curve at nominal `y` differs due to time-measure and compounding-basis differences.
