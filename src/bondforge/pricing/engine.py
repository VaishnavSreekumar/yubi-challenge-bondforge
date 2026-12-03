"""Reference Decimal bond pricing, safeguarded Newton-Brent yield solver, and risk measures."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from bondforge.conventions.daycount import DayCountContext, get_day_count
from bondforge.instruments.cashflows import CashFlow
from bondforge.io.schema import DECIMAL_CONTEXT, CouponType, Frequency, TermSheet
from bondforge.schedule.generator import FREQUENCY_PER_YEAR


class PricingInputError(ValueError):
    """Raised when settlement date or price input is outside valid instrument bounds."""


class InvalidYieldError(ValueError):
    """Raised when a yield violates compounding domain constraints (1 + y/f <= 0)."""


class YieldConvergenceError(RuntimeError):
    """Raised when the yield solver cannot bracket or converge within max_iter."""


@dataclass(frozen=True, slots=True)
class PriceResult:
    """Full-precision Decimal pricing output."""

    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    dirty_pct: Decimal
    clean_pct: Decimal
    accrued_pct: Decimal
    is_ex_dividend: bool


@dataclass(frozen=True, slots=True)
class YieldResult:
    """Safeguarded yield-to-maturity solver output."""

    ytm: Decimal
    iterations: int
    method: str
    price_error_pct: Decimal


@dataclass(frozen=True, slots=True)
class RiskResult:
    """Analytic and bump-and-reprice fixed-income risk measures."""

    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    dv01: Decimal
    dv01_pct: Decimal
    effective_duration: Decimal


def _validate_settlement(sheet: TermSheet, settlement_date: date) -> None:
    if settlement_date < sheet.issue_date:
        raise PricingInputError(
            f"settlement_date ({settlement_date}) precedes issue_date ({sheet.issue_date})"
        )
    if settlement_date >= sheet.maturity_date:
        raise PricingInputError(
            f"settlement_date ({settlement_date}) must precede "
            f"maturity_date ({sheet.maturity_date})"
        )


def _effective_frequency(sheet: TermSheet) -> int:
    freq = FREQUENCY_PER_YEAR[sheet.frequency]
    return freq if freq > 0 else 1


def _period_context(sheet: TermSheet, cf: CashFlow) -> DayCountContext:
    freq_int = FREQUENCY_PER_YEAR[sheet.frequency]
    return DayCountContext(
        ref_start=cf.ref_start,
        ref_end=cf.ref_end,
        frequency=freq_int if freq_int > 0 else None,
        is_termination=cf.is_redemption,
        ref_periods=cf.ref_periods,
    )


def _find_active_flow(
    cash_flows: Sequence[CashFlow], settlement_date: date
) -> tuple[int, CashFlow]:
    for idx, cf in enumerate(cash_flows):
        u_end = cf.unadjusted_end or cf.accrual_end
        if u_end > settlement_date:
            return idx, cf
    raise PricingInputError(f"no remaining cash flows after settlement_date ({settlement_date})")


def _is_in_ex_dividend(sheet: TermSheet, active_cf: CashFlow, settlement_date: date) -> bool:
    if sheet.record_date_days <= 0 or active_cf.coupon == Decimal(0):
        return False
    u_end = active_cf.unadjusted_end or active_cf.accrual_end
    record_date = u_end - timedelta(days=sheet.record_date_days)
    return record_date <= settlement_date < u_end


def compute_accrued_interest(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    settlement_date: date,
) -> tuple[Decimal, bool]:
    """Compute accrued interest in currency and whether settlement is ex-dividend."""
    _validate_settlement(sheet, settlement_date)
    if sheet.coupon_type in (CouponType.ZERO, CouponType.DISCOUNT_BILL):
        return Decimal(0), False

    _, active_cf = _find_active_flow(cash_flows, settlement_date)
    if active_cf.coupon == Decimal(0):
        return Decimal(0), False

    dc_calc = get_day_count(sheet.day_count)
    ctx = _period_context(sheet, active_cf)
    u_start = active_cf.unadjusted_start or active_cf.accrual_start
    u_end = active_cf.unadjusted_end or active_cf.accrual_end

    if settlement_date <= u_start:
        return Decimal(0), False

    full_yf = dc_calc.year_fraction(u_start, u_end, ctx)
    if full_yf <= Decimal(0):
        return Decimal(0), False

    ex_div = _is_in_ex_dividend(sheet, active_cf, settlement_date)
    if ex_div:
        rem_yf = dc_calc.year_fraction(settlement_date, u_end, ctx)
        frac = DECIMAL_CONTEXT.divide(rem_yf, full_yf)
        accrued = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.minus(active_cf.coupon), frac)
        return accrued, True

    accrued_yf = dc_calc.year_fraction(u_start, settlement_date, ctx)
    frac = DECIMAL_CONTEXT.divide(accrued_yf, full_yf)
    return DECIMAL_CONTEXT.multiply(active_cf.coupon, frac), False


def _validate_yield_domain(sheet: TermSheet, ytm: Decimal, settlement_date: date) -> None:
    if not ytm.is_finite():
        raise InvalidYieldError(f"yield must be finite, got {ytm!r}")
    if sheet.coupon_type == CouponType.DISCOUNT_BILL:
        days = Decimal((sheet.maturity_date - settlement_date).days)
        base = DECIMAL_CONTEXT.add(
            Decimal(1),
            DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.multiply(ytm, days), Decimal(365)),
        )
        if base <= Decimal(0):
            raise InvalidYieldError(f"invalid T-bill yield {ytm}: 1 + y*days/365 = {base} <= 0")
        return

    freq = Decimal(_effective_frequency(sheet))
    base = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.divide(ytm, freq))
    if base <= Decimal(0):
        raise InvalidYieldError(f"invalid yield {ytm}: 1 + y/f = {base} <= 0")


def _street_cashflow_terms(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    settlement_date: date,
) -> tuple[list[tuple[Decimal, Decimal]], bool]:
    """Return list of (t_in_periods, cash_amount) and ex-dividend flag."""
    start_idx, active_cf = _find_active_flow(cash_flows, settlement_date)
    future_flows = list(cash_flows[start_idx:])
    ex_div = _is_in_ex_dividend(sheet, active_cf, settlement_date)

    dc_calc = get_day_count(sheet.day_count)
    ctx_0 = _period_context(sheet, active_cf)
    u_start_0 = active_cf.unadjusted_start or active_cf.accrual_start
    u_end_0 = active_cf.unadjusted_end or active_cf.accrual_end

    if sheet.coupon_type == CouponType.ZERO and sheet.frequency == Frequency.ZERO:
        # Zero-coupon bond: single maturity flow with annual compounding exponent = yf(settle, mat)
        yf_rem = dc_calc.year_fraction(settlement_date, sheet.maturity_date, ctx_0)
        return [(yf_rem, active_cf.principal)], False

    full_yf = dc_calc.year_fraction(u_start_0, u_end_0, ctx_0)
    rem_yf = dc_calc.year_fraction(settlement_date, u_end_0, ctx_0)
    w = DECIMAL_CONTEXT.divide(rem_yf, full_yf)

    terms: list[tuple[Decimal, Decimal]] = []
    for k, cf in enumerate(future_flows):
        t_k = DECIMAL_CONTEXT.add(w, Decimal(k))
        amt = cf.principal if (k == 0 and ex_div) else DECIMAL_CONTEXT.add(cf.coupon, cf.principal)
        terms.append((t_k, amt))
    return terms, ex_div


def price_from_yield(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    ytm: Decimal,
    settlement_date: date,
) -> PriceResult:
    """Compute dirty/clean/accrued price from yield-to-maturity in pure Decimal."""
    _validate_settlement(sheet, settlement_date)
    _validate_yield_domain(sheet, ytm, settlement_date)

    hundred = Decimal(100)
    if sheet.coupon_type == CouponType.DISCOUNT_BILL:
        days = Decimal((sheet.maturity_date - settlement_date).days)
        denom = DECIMAL_CONTEXT.add(
            Decimal(1),
            DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.multiply(ytm, days), Decimal(365)),
        )
        dirty_price = DECIMAL_CONTEXT.divide(sheet.face_value, denom)
        accrued = Decimal(0)
        clean_price = dirty_price
        dirty_pct = DECIMAL_CONTEXT.multiply(
            DECIMAL_CONTEXT.divide(dirty_price, sheet.face_value), hundred
        )
        return PriceResult(
            dirty_price=dirty_price,
            clean_price=clean_price,
            accrued_interest=accrued,
            dirty_pct=dirty_pct,
            clean_pct=dirty_pct,
            accrued_pct=Decimal(0),
            is_ex_dividend=False,
        )

    accrued, ex_div = compute_accrued_interest(sheet, cash_flows, settlement_date)
    terms, _ = _street_cashflow_terms(sheet, cash_flows, settlement_date)

    if len(terms) == 1 and sheet.money_market_final_period:
        _, active_cf = _find_active_flow(cash_flows, settlement_date)
        dc_calc = get_day_count(sheet.day_count)
        u_end_0 = active_cf.unadjusted_end or active_cf.accrual_end
        yf_rem = dc_calc.year_fraction(settlement_date, u_end_0, _period_context(sheet, active_cf))
        mm_denom = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.multiply(ytm, yf_rem))
        if mm_denom <= Decimal(0):
            raise InvalidYieldError(f"invalid money-market yield {ytm}: 1 + y*yf = {mm_denom} <= 0")
        dirty_price = DECIMAL_CONTEXT.divide(terms[0][1], mm_denom)
    else:
        freq = Decimal(_effective_frequency(sheet))
        base = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.divide(ytm, freq))
        dirty_price = Decimal(0)
        for t_k, amt in terms:
            df_k = DECIMAL_CONTEXT.power(base, DECIMAL_CONTEXT.minus(t_k))
            dirty_price = DECIMAL_CONTEXT.add(dirty_price, DECIMAL_CONTEXT.multiply(amt, df_k))

    clean_price = DECIMAL_CONTEXT.subtract(dirty_price, accrued)
    dirty_price = DECIMAL_CONTEXT.add(clean_price, accrued)
    dirty_pct = DECIMAL_CONTEXT.multiply(
        DECIMAL_CONTEXT.divide(dirty_price, sheet.face_value), hundred
    )
    accrued_pct = DECIMAL_CONTEXT.multiply(
        DECIMAL_CONTEXT.divide(accrued, sheet.face_value), hundred
    )
    clean_pct = DECIMAL_CONTEXT.subtract(dirty_pct, accrued_pct)
    dirty_pct = DECIMAL_CONTEXT.add(clean_pct, accrued_pct)

    return PriceResult(
        dirty_price=dirty_price,
        clean_price=clean_price,
        accrued_interest=accrued,
        dirty_pct=dirty_pct,
        clean_pct=clean_pct,
        accrued_pct=accrued_pct,
        is_ex_dividend=ex_div,
    )


def _dirty_pct_and_deriv(
    sheet: TermSheet,
    terms: Sequence[tuple[Decimal, Decimal]],
    ytm: Decimal,
) -> tuple[Decimal, Decimal]:
    """Return (dirty_pct, d(dirty_pct)/d(ytm)) for street-convention discounting."""
    freq = Decimal(_effective_frequency(sheet))
    base = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.divide(ytm, freq))
    hundred = Decimal(100)

    dirty = Decimal(0)
    deriv = Decimal(0)
    for t_k, amt in terms:
        df_k = DECIMAL_CONTEXT.power(base, DECIMAL_CONTEXT.minus(t_k))
        pv_k = DECIMAL_CONTEXT.multiply(amt, df_k)
        dirty = DECIMAL_CONTEXT.add(dirty, pv_k)
        # d(pv_k)/dy = -(t_k / (f * base)) * pv_k
        factor = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.minus(t_k),
            DECIMAL_CONTEXT.multiply(freq, base),
        )
        deriv = DECIMAL_CONTEXT.add(deriv, DECIMAL_CONTEXT.multiply(pv_k, factor))

    scale = DECIMAL_CONTEXT.divide(hundred, sheet.face_value)
    return DECIMAL_CONTEXT.multiply(dirty, scale), DECIMAL_CONTEXT.multiply(deriv, scale)


def yield_from_price(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    clean_price_pct: Decimal,
    settlement_date: date,
    *,
    tol_pct: Decimal = Decimal("1e-15"),
    max_iter: int = 100,
) -> YieldResult:
    """Solve for yield-to-maturity from clean price (% of face) using Newton-Raphson + Brent."""
    _validate_settlement(sheet, settlement_date)
    if clean_price_pct <= Decimal(0):
        raise PricingInputError(f"clean_price_pct ({clean_price_pct}) must be > 0")

    if sheet.coupon_type == CouponType.DISCOUNT_BILL:
        days = Decimal((sheet.maturity_date - settlement_date).days)
        hundred = Decimal(100)
        ytm = DECIMAL_CONTEXT.multiply(
            DECIMAL_CONTEXT.divide(
                DECIMAL_CONTEXT.subtract(hundred, clean_price_pct), clean_price_pct
            ),
            DECIMAL_CONTEXT.divide(Decimal(365), days),
        )
        check = price_from_yield(sheet, cash_flows, ytm, settlement_date)
        err = DECIMAL_CONTEXT.subtract(check.clean_pct, clean_price_pct)
        return YieldResult(ytm=ytm, iterations=0, method="closed_form", price_error_pct=err)

    accrued, _ = compute_accrued_interest(sheet, cash_flows, settlement_date)
    accrued_pct = DECIMAL_CONTEXT.multiply(
        DECIMAL_CONTEXT.divide(accrued, sheet.face_value), Decimal(100)
    )
    target_dirty_pct = DECIMAL_CONTEXT.add(clean_price_pct, accrued_pct)
    if target_dirty_pct <= Decimal(0):
        raise PricingInputError(f"implied dirty price % ({target_dirty_pct}) must be > 0")

    terms, _ = _street_cashflow_terms(sheet, cash_flows, settlement_date)
    if len(terms) == 1 and sheet.money_market_final_period:
        _, active_cf = _find_active_flow(cash_flows, settlement_date)
        dc_calc = get_day_count(sheet.day_count)
        u_end_0 = active_cf.unadjusted_end or active_cf.accrual_end
        yf_rem = dc_calc.year_fraction(settlement_date, u_end_0, _period_context(sheet, active_cf))
        target_dirty = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.multiply(target_dirty_pct, sheet.face_value), Decimal(100)
        )
        ytm = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.subtract(DECIMAL_CONTEXT.divide(terms[0][1], target_dirty), Decimal(1)),
            yf_rem,
        )
        check = price_from_yield(sheet, cash_flows, ytm, settlement_date)
        err = DECIMAL_CONTEXT.subtract(check.clean_pct, clean_price_pct)
        return YieldResult(ytm=ytm, iterations=0, method="closed_form_mm", price_error_pct=err)

    freq = Decimal(_effective_frequency(sheet))
    domain_floor = DECIMAL_CONTEXT.add(DECIMAL_CONTEXT.minus(freq), Decimal("1e-9"))

    def eval_err(y: Decimal) -> tuple[Decimal, Decimal]:
        dpct, deriv = _dirty_pct_and_deriv(sheet, terms, y)
        return DECIMAL_CONTEXT.subtract(dpct, target_dirty_pct), deriv

    # Bracket [lo, hi] strictly inside (domain_floor, +inf) with err(lo) >= 0 >= err(hi)
    lo = max(domain_floor, Decimal("-0.25"))
    hi = Decimal("0.50")
    for _ in range(60):
        err_lo, _ = eval_err(lo)
        if err_lo >= Decimal(0):
            break
        lo = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, domain_floor), Decimal(2))
    else:
        raise YieldConvergenceError("failed to find lower yield bracket inside valid domain")

    for _ in range(60):
        err_hi, _ = eval_err(hi)
        if err_hi <= Decimal(0):
            break
        hi = DECIMAL_CONTEXT.multiply(hi, Decimal(2))
    else:
        raise YieldConvergenceError("failed to find upper yield bracket")

    # Initial guess
    guess = sheet.coupon_rate if sheet.coupon_rate is not None else Decimal("0.05")
    if guess <= lo or guess >= hi:
        guess = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), Decimal(2))

    y = guess
    used_brent = False
    two = Decimal(2)

    for it in range(1, max_iter + 1):
        err, deriv = eval_err(y)
        if abs(err) < tol_pct:
            method = "newton_brent" if used_brent else "newton"
            return YieldResult(ytm=y, iterations=it, method=method, price_error_pct=err)

        if err > Decimal(0):
            lo = y
        else:
            hi = y

        newton_ok = False
        if abs(deriv) > Decimal("1e-18"):
            y_new = DECIMAL_CONTEXT.subtract(y, DECIMAL_CONTEXT.divide(err, deriv))
            if lo < y_new < hi:
                y = y_new
                newton_ok = True

        if not newton_ok:
            used_brent = True
            y = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), two)

    # Final check on midpoint before failing
    err, _ = eval_err(y)
    if abs(err) < tol_pct:
        return YieldResult(
            ytm=y,
            iterations=max_iter,
            method="newton_brent" if used_brent else "newton",
            price_error_pct=err,
        )
    raise YieldConvergenceError(
        f"yield solver failed to converge within {max_iter} iterations (last |err|={abs(err)})"
    )


def risk_measures(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    ytm: Decimal,
    settlement_date: date,
) -> RiskResult:
    """Compute Macaulay/modified duration, convexity, analytic DV01, and +-1bp eff. duration."""
    _validate_settlement(sheet, settlement_date)
    _validate_yield_domain(sheet, ytm, settlement_date)

    base_price = price_from_yield(sheet, cash_flows, ytm, settlement_date)
    dirty = base_price.dirty_price
    dirty_pct = base_price.dirty_pct
    bump = Decimal("0.0001")

    if sheet.coupon_type == CouponType.DISCOUNT_BILL:
        days = Decimal((sheet.maturity_date - settlement_date).days)
        t_years = DECIMAL_CONTEXT.divide(days, Decimal(365))
        denom = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.multiply(ytm, t_years))
        mod_dur = DECIMAL_CONTEXT.divide(t_years, denom)
        two_t_sq = DECIMAL_CONTEXT.multiply(Decimal(2), DECIMAL_CONTEXT.multiply(t_years, t_years))
        convexity = DECIMAL_CONTEXT.divide(two_t_sq, DECIMAL_CONTEXT.multiply(denom, denom))
    else:
        terms, _ = _street_cashflow_terms(sheet, cash_flows, settlement_date)
        freq = Decimal(_effective_frequency(sheet))
        base = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.divide(ytm, freq))

        weighted_t = Decimal(0)
        weighted_conv = Decimal(0)
        for t_k, amt in terms:
            df_k = DECIMAL_CONTEXT.power(base, DECIMAL_CONTEXT.minus(t_k))
            pv_k = DECIMAL_CONTEXT.multiply(amt, df_k)
            t_years_k = DECIMAL_CONTEXT.divide(t_k, freq)
            weighted_t = DECIMAL_CONTEXT.add(weighted_t, DECIMAL_CONTEXT.multiply(t_years_k, pv_k))
            t_plus_1 = DECIMAL_CONTEXT.add(t_k, Decimal(1))
            weighted_conv = DECIMAL_CONTEXT.add(
                weighted_conv,
                DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(t_k, t_plus_1), pv_k),
            )

        t_years = DECIMAL_CONTEXT.divide(weighted_t, dirty)
        mod_dur = DECIMAL_CONTEXT.divide(t_years, base)
        conv_denom = DECIMAL_CONTEXT.multiply(
            dirty,
            DECIMAL_CONTEXT.multiply(
                DECIMAL_CONTEXT.multiply(freq, freq),
                DECIMAL_CONTEXT.multiply(base, base),
            ),
        )
        convexity = DECIMAL_CONTEXT.divide(weighted_conv, conv_denom)

    dv01 = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(mod_dur, dirty), bump)
    dv01_pct = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(mod_dur, dirty_pct), bump)

    p_up = price_from_yield(sheet, cash_flows, DECIMAL_CONTEXT.add(ytm, bump), settlement_date)
    p_dn = price_from_yield(sheet, cash_flows, DECIMAL_CONTEXT.subtract(ytm, bump), settlement_date)
    eff_dur = DECIMAL_CONTEXT.divide(
        DECIMAL_CONTEXT.subtract(p_dn.dirty_price, p_up.dirty_price),
        DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(Decimal(2), dirty), bump),
    )

    return RiskResult(
        macaulay_duration=t_years,
        modified_duration=mod_dur,
        convexity=convexity,
        dv01=dv01,
        dv01_pct=dv01_pct,
        effective_duration=eff_dur,
    )
