# ADR-0003: Indian Fixed-Income Market Conventions (G-Sec, T-Bills & Corporate NCDs)

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

Indian fixed-income instruments follow distinct conventions for Government Securities (G-Secs), Treasury Bills (T-Bills), and Corporate Non-Convertible Debentures (NCDs), particularly around 30/360 day-count rules, money-market ACT/365F yields, leap-year ACT/ACT denominators, and holiday payment-date adjustments.

## Decisions

### 1. Indian Corporate Debt (`ACT/ACT_IN_CORP` & `sebi_corp`)
*(Circular reference: to be verified against the SEBI master circular for debt securities.)*

- **Day count (`ACT/ACT_IN_CORP`):** Interest is computed as `actual_days / 366` when the interest period `(start, end]` includes February 29 of a leap year, and `actual_days / 365` otherwise.
  - **Non-additivity:** Unlike `ACT/360`, `ACT/365F`, `ACT/364`, and `ACT/ACT_ISDA`, `ACT/ACT_IN_CORP` is **not** additive across sub-periods when a split crosses February 29 (e.g., `[2024-01-01, 2024-02-28]` uses `/365`, whereas `[2024-02-28, 2024-03-15]` and `[2024-01-01, 2024-03-15]` use `/366`).
- **Holiday adjustment (`sebi_corp`):**
  - A **coupon payment date** falling on a holiday/weekend moves to the **next working day** (`Following`).
  - A **redemption (maturity) date** falling on a holiday/weekend moves to the **previous working day** (`Preceding`), with interest accrued to that day.
- **Unadjusted coupon amounts:** Coupon amounts are computed on **unadjusted** accrual dates (`accrual_uses_adjusted=False`); moving a coupon payment date due to a holiday does not change the coupon amount.

### 2. Indian Government Securities (`30E/360`)
- The RBI G-Sec primer (`https://rbi.org.in/scripts/FAQView.aspx?Id=79`, Q22 and Q25) specifies `30/360` for dated Government Securities, but does **not** specify the month-end / February variant.
- We chose **`30E/360`** (ISDA 2006 Section 4.16(g): symmetric `d1 = 30 if d1 == 31`, `d2 = 30 if d2 == 31`) because it treats start and end 31st dates uniformly without coupling `d2` to `d1`. This is an explicit assumption and is configurable per term sheet (`30/360`, `30E/360`, or `30E/360_ISDA`). `data/samples/01_in_gsec_30_360_semi.json` uses `30E/360`.

### 3. Indian Treasury Bills (`ACT/365F`)
- Per the RBI G-Sec primer (`https://rbi.org.in/scripts/FAQView.aspx?Id=79`), Treasury Bills follow the money-market **`ACT/365F`** convention:
  $$\text{yield} = \frac{100 - P}{P} \times \frac{365}{\text{days to maturity}}$$
- `ACT/364` is retained in `DAY_COUNT_REGISTRY` only as a generic convention and is never used for Indian T-bills. `data/samples/04_in_364d_tbill_discount.json` uses `ACT/365F`.

### 4. Explicit Calendar Coverage
- Every holiday calendar YAML (`data/calendars/*.yaml`) declares `[valid_from, valid_to]`. Querying or adjusting a date outside this range raises `CalendarCoverageError` rather than silently treating the date as holiday-free.

## Consequences

- `ACT/ACT_IN_CORP` is excluded from the universal ACT-additivity property test and explicitly tested for non-additivity across Feb 29.
- `generate_schedule` passes `is_redemption=True` on the final period so `sebi_corp` adjusts coupons `Following` and redemption `Preceding` automatically.
