"""Curve-based bond pricing and Z-spread / G-spread / I-spread calculations."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from bondforge.curves.bootstrap import ZeroCurve, act365f_time
from bondforge.instruments.cashflows import CashFlow
from bondforge.io.schema import DECIMAL_CONTEXT, TermSheet
from bondforge.pricing.engine import (
    PriceResult,
    PricingInputError,
    YieldConvergenceError,
    YieldResult,
    compute_accrued_interest,
)
from bondforge.schedule.generator import FREQUENCY_PER_YEAR


def _curve_future_terms(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    curve: ZeroCurve,
    settlement_date: date,
) -> tuple[list[tuple[Decimal, Decimal]], bool]:
    """Return list of (t_from_settle_act365f, cash_amount) and ex-dividend flag."""
    if settlement_date < curve.curve_date:
        raise PricingInputError(
            f"settlement_date ({settlement_date}) precedes curve_date ({curve.curve_date})"
        )
    accrued, ex_div = compute_accrued_interest(sheet, cash_flows, settlement_date)
    _ = accrued

    future_flows = [
        cf for cf in cash_flows if (cf.unadjusted_end or cf.accrual_end) > settlement_date
    ]
    if not future_flows:
        raise PricingInputError(
            f"no remaining cash flows after settlement_date ({settlement_date})"
        )

    terms: list[tuple[Decimal, Decimal]] = []
    for idx, cf in enumerate(future_flows):
        cf_date = cf.unadjusted_end or cf.accrual_end
        t_cf = act365f_time(curve.curve_date, cf_date)
        amt = (
            cf.principal if (idx == 0 and ex_div) else DECIMAL_CONTEXT.add(cf.coupon, cf.principal)
        )
        terms.append((t_cf, amt))
    return terms, ex_div


def pv_on_curve(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    curve: ZeroCurve,
    settlement_date: date,
    *,
    z_spread_val: Decimal = Decimal(0),
) -> PriceResult:
    """Price a bond off a continuous ACT/365F ZeroCurve with optional continuous Z-spread."""
    terms, ex_div = _curve_future_terms(sheet, cash_flows, curve, settlement_date)
    accrued, _ = compute_accrued_interest(sheet, cash_flows, settlement_date)

    t_settle = act365f_time(curve.curve_date, settlement_date)
    if t_settle == Decimal(0):
        df_settle = Decimal(1)
    else:
        r_s = DECIMAL_CONTEXT.add(curve.zero_rate_at_time(t_settle), z_spread_val)
        df_settle = DECIMAL_CONTEXT.exp(
            DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(r_s, t_settle))
        )

    pv_at_curve = Decimal(0)
    for t_cf, amt in terms:
        r_cf = DECIMAL_CONTEXT.add(curve.zero_rate_at_time(t_cf), z_spread_val)
        df_cf = DECIMAL_CONTEXT.exp(DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(r_cf, t_cf)))
        pv_at_curve = DECIMAL_CONTEXT.add(pv_at_curve, DECIMAL_CONTEXT.multiply(amt, df_cf))

    dirty_price = DECIMAL_CONTEXT.divide(pv_at_curve, df_settle)
    clean_price = DECIMAL_CONTEXT.subtract(dirty_price, accrued)
    dirty_price = DECIMAL_CONTEXT.add(clean_price, accrued)

    hundred = Decimal(100)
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


def z_spread(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    curve: ZeroCurve,
    clean_price_pct: Decimal,
    settlement_date: date,
    *,
    tol_pct: Decimal = Decimal("1e-13"),
    max_iter: int = 100,
) -> YieldResult:
    """Solve for constant continuous Z-spread matching clean_price_pct."""
    if clean_price_pct <= Decimal(0):
        raise PricingInputError(f"clean_price_pct ({clean_price_pct}) must be > 0")

    terms, _ = _curve_future_terms(sheet, cash_flows, curve, settlement_date)
    accrued, _ = compute_accrued_interest(sheet, cash_flows, settlement_date)
    hundred = Decimal(100)
    accrued_pct = DECIMAL_CONTEXT.multiply(
        DECIMAL_CONTEXT.divide(accrued, sheet.face_value), hundred
    )
    target_dirty_pct = DECIMAL_CONTEXT.add(clean_price_pct, accrued_pct)
    t_settle = act365f_time(curve.curve_date, settlement_date)
    scale = DECIMAL_CONTEXT.divide(hundred, sheet.face_value)

    def eval_err_and_deriv(z: Decimal) -> tuple[Decimal, Decimal]:
        pv = Decimal(0)
        deriv = Decimal(0)
        for t_cf, amt in terms:
            dt = DECIMAL_CONTEXT.subtract(t_cf, t_settle)
            r_cf = curve.zero_rate_at_time(t_cf)
            if t_settle == Decimal(0):
                exponent = DECIMAL_CONTEXT.minus(
                    DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.add(r_cf, z), t_cf)
                )
            else:
                r_s = curve.zero_rate_at_time(t_settle)
                base_exponent = DECIMAL_CONTEXT.subtract(
                    DECIMAL_CONTEXT.multiply(r_s, t_settle),
                    DECIMAL_CONTEXT.multiply(r_cf, t_cf),
                )
                exponent = DECIMAL_CONTEXT.subtract(base_exponent, DECIMAL_CONTEXT.multiply(z, dt))
            df = DECIMAL_CONTEXT.exp(exponent)
            pv_i = DECIMAL_CONTEXT.multiply(amt, df)
            pv = DECIMAL_CONTEXT.add(pv, pv_i)
            deriv = DECIMAL_CONTEXT.add(
                deriv, DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.minus(dt), pv_i)
            )
        dirty_pct = DECIMAL_CONTEXT.multiply(pv, scale)
        deriv_pct = DECIMAL_CONTEXT.multiply(deriv, scale)
        return DECIMAL_CONTEXT.subtract(dirty_pct, target_dirty_pct), deriv_pct

    lo = Decimal("-0.50")
    hi = Decimal("0.50")
    for _ in range(40):
        if eval_err_and_deriv(lo)[0] >= Decimal(0):
            break
        lo = DECIMAL_CONTEXT.multiply(lo, Decimal(2))
    else:
        raise YieldConvergenceError("z_spread: failed to bracket lower bound")

    for _ in range(40):
        if eval_err_and_deriv(hi)[0] <= Decimal(0):
            break
        hi = DECIMAL_CONTEXT.multiply(hi, Decimal(2))
    else:
        raise YieldConvergenceError("z_spread: failed to bracket upper bound")

    z = Decimal(0)
    if z <= lo or z >= hi:
        z = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), Decimal(2))

    used_brent = False
    two = Decimal(2)
    for it in range(1, max_iter + 1):
        err, deriv = eval_err_and_deriv(z)
        if abs(err) < tol_pct:
            return YieldResult(
                ytm=z,
                iterations=it,
                method="newton_brent" if used_brent else "newton",
                price_error_pct=err,
            )
        if err > Decimal(0):
            lo = z
        else:
            hi = z

        newton_ok = False
        if abs(deriv) > Decimal("1e-18"):
            z_new = DECIMAL_CONTEXT.subtract(z, DECIMAL_CONTEXT.divide(err, deriv))
            if lo < z_new < hi:
                z = z_new
                newton_ok = True
        if not newton_ok:
            used_brent = True
            z = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), two)

    raise YieldConvergenceError(f"z_spread failed to converge within {max_iter} iterations")


def interpolate_yield_curve(points: Sequence[tuple[date, Decimal]], target_date: date) -> Decimal:
    """Linearly interpolate a (maturity_date, yield) benchmark/swap curve."""
    if not points:
        raise ValueError("benchmark curve points must not be empty")
    ordered = sorted(points, key=lambda p: p[0])
    if target_date <= ordered[0][0]:
        return ordered[0][1]
    if target_date >= ordered[-1][0]:
        return ordered[-1][1]
    for i in range(len(ordered) - 1):
        d0, y0 = ordered[i]
        d1, y1 = ordered[i + 1]
        if d0 <= target_date <= d1:
            w = DECIMAL_CONTEXT.divide(Decimal((target_date - d0).days), Decimal((d1 - d0).days))
            return DECIMAL_CONTEXT.add(
                y0, DECIMAL_CONTEXT.multiply(w, DECIMAL_CONTEXT.subtract(y1, y0))
            )
    return ordered[-1][1]


def g_spread(
    sheet: TermSheet,
    bond_ytm: Decimal,
    gov_benchmark_points: Sequence[tuple[date, Decimal]],
) -> Decimal:
    """G-spread: bond YTM minus linearly interpolated government benchmark yield at maturity."""
    bench_y = interpolate_yield_curve(gov_benchmark_points, sheet.maturity_date)
    return DECIMAL_CONTEXT.subtract(bond_ytm, bench_y)


def i_spread(
    sheet: TermSheet,
    bond_ytm: Decimal,
    swap_curve: ZeroCurve | Sequence[tuple[date, Decimal]],
) -> Decimal:
    """I-spread: bond YTM minus interpolated swap rate (in bond's compounding convention)."""
    if isinstance(swap_curve, ZeroCurve):
        freq = FREQUENCY_PER_YEAR[sheet.frequency]
        swap_rate = swap_curve.zero_rate(sheet.maturity_date, frequency=freq if freq > 0 else None)
    else:
        swap_rate = interpolate_yield_curve(swap_curve, sheet.maturity_date)
    return DECIMAL_CONTEXT.subtract(bond_ytm, swap_rate)
