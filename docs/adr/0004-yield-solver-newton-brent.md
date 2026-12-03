# ADR-0004: Street-Convention Fractional Period & Safeguarded Newton-Brent Yield Solver

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

Pricing fixed-income instruments between coupon dates requires a single, consistent definition of fractional periods across dirty price, accrued interest, and analytic risk sensitivities, as well as a yield-to-maturity solver that never diverges or exits the real-valued compounding domain.

## Decision

1. **Unadjusted fractional first period (`w`):**
   - For a settlement date inside an active coupon period `[u_start, u_end)` (unadjusted coupon dates):
     $$w = \frac{\text{DCF}(\text{settle}, u_{\text{end}})}{\text{DCF}(u_{\text{start}}, u_{\text{end}})}$$
     computed with the bond's own day-count convention (and period `DayCountContext`).
   - Subsequent cash flows `k = 0, 1, ...` are discounted at `t_k = w + k` compounding periods. Adjusted dates govern when cash is paid, while unadjusted periods govern accrual, discounting, and analytic duration/convexity/DV01.
2. **Ex-dividend / record-date handling & clean-price identity:**
   - When `record_date_days > 0` and `u_end - record_date_days <= settle < u_end`, the buyer does not receive the upcoming coupon: that coupon is excluded from dirty-price PV and `accrued = -coupon * w` (in `(-coupon, 0]`).
   - `clean_price` is computed as `dirty_price - accrued`, and `dirty_price` is then re-anchored to `clean_price + accrued` under `prec=34` to eliminate 1-ULP scale-rounding drift. Thus `dirty == clean + accrued` holds **by construction** (the market definition of clean price), while independent correctness of `dirty`, `clean`, and `accrued` is proved against hand-computed examples.
3. **Domain guards:**
   - Any yield with `1 + y/f <= 0` (or `1 + y*days/365 <= 0` for `discount-bill`) is rejected with `InvalidYieldError` before calling `Decimal.power`.
4. **Safeguarded Newton-Brent solver:**
   - Bracket `[lo, hi]` strictly inside `(-f + 1e-9, +inf)`.
   - Use Newton-Raphson with analytic derivative `dP/dy`; if a step leaves `(lo, hi)` or the derivative is near zero, fall back to bisection/Brent on `[lo, hi]`.
   - Converge to `|price_error_pct| < 1e-15` per 100 face (strictly stronger than the `1e-12` price-error mandate so yield round-trip holds within `1e-12` even on 1-month bonds) within `max_iter=100` (reporting `iterations` and `method`), or raise `YieldConvergenceError`.
   - `discount-bill` uses the exact RBI `ACT/365F` closed form `y = ((100 - P) / P) * (365 / days)`.

## Consequences

- `dirty == clean + accrued` is an exact `Decimal` identity.
- Analytic DV01 matches bump-and-reprice to `< 1e-6` relative error.
- Solver cannot hang, divide by zero, or step into complex-valued `1 + y/f <= 0`.
