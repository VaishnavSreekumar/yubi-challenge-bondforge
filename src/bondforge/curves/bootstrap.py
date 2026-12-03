"""Continuous ACT/365F zero-rate curve, interpolation, and sequential bootstrapping."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from bondforge.conventions.calendars import BusinessCalendar
from bondforge.instruments.cashflows import CashFlow, build_cash_flows
from bondforge.io.market import QuoteType
from bondforge.io.schema import DECIMAL_CONTEXT, TermSheet
from bondforge.pricing.engine import compute_accrued_interest, price_from_yield


class InterpolationMethod(StrEnum):
    """Supported zero-curve interpolation methods."""

    LINEAR_ZERO = "linear_zero"
    LOG_LINEAR_DF = "log_linear_df"
    MONOTONE_CUBIC_LOG_DF = "monotone_cubic_log_df"


class CurveBootstrapError(RuntimeError):
    """Raised when sequential curve bootstrapping fails to bracket or converge."""


class CurveConvergenceError(CurveBootstrapError):
    """Raised when Gauss-Seidel curve refinement fails to converge within max_sweeps."""


def act365f_time(start: date, end: date) -> Decimal:
    """Compute ACT/365F year fraction between two dates in Decimal."""
    if end < start:
        raise ValueError(f"end ({end}) precedes start ({start})")
    return DECIMAL_CONTEXT.divide(Decimal((end - start).days), Decimal(365))


def periodic_to_continuous(rate_periodic: Decimal, frequency: int) -> Decimal:
    """Convert periodic-compounded rate (frequency f) to continuous rate: f * ln(1 + r/f)."""
    if frequency <= 0:
        raise ValueError("frequency must be > 0")
    f_dec = Decimal(frequency)
    base = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.divide(rate_periodic, f_dec))
    if base <= Decimal(0):
        raise ValueError(f"invalid periodic rate {rate_periodic} for frequency {frequency}")
    return DECIMAL_CONTEXT.multiply(f_dec, DECIMAL_CONTEXT.ln(base))


def continuous_to_periodic(rate_continuous: Decimal, frequency: int) -> Decimal:
    """Convert continuous rate to periodic-compounded rate: f * (exp(r/f) - 1)."""
    if frequency <= 0:
        raise ValueError("frequency must be > 0")
    f_dec = Decimal(frequency)
    exp_term = DECIMAL_CONTEXT.exp(DECIMAL_CONTEXT.divide(rate_continuous, f_dec))
    return DECIMAL_CONTEXT.multiply(f_dec, DECIMAL_CONTEXT.subtract(exp_term, Decimal(1)))


def _compute_fritsch_carlson_tangents(
    xs: Sequence[Decimal], ys: Sequence[Decimal]
) -> tuple[Decimal, ...]:
    """Compute Fritsch-Carlson monotone cubic Hermite tangents for (xs, ys)."""
    n = len(xs)
    if n < 2:
        return (Decimal(0),) * n
    if n == 2:
        slope = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.subtract(ys[1], ys[0]),
            DECIMAL_CONTEXT.subtract(xs[1], xs[0]),
        )
        return (slope, slope)

    deltas: list[Decimal] = []
    for k in range(n - 1):
        h_k = DECIMAL_CONTEXT.subtract(xs[k + 1], xs[k])
        deltas.append(DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.subtract(ys[k + 1], ys[k]), h_k))

    m: list[Decimal] = [Decimal(0)] * n
    m[0] = deltas[0]
    m[-1] = deltas[-1]
    two = Decimal(2)
    for k in range(1, n - 1):
        d_prev, d_next = deltas[k - 1], deltas[k]
        if (d_prev > 0 and d_next > 0) or (d_prev < 0 and d_next < 0):
            m[k] = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(d_prev, d_next), two)
        else:
            m[k] = Decimal(0)

    nine = Decimal(9)
    three = Decimal(3)
    for k in range(n - 1):
        d_k = deltas[k]
        if d_k == Decimal(0):
            m[k] = Decimal(0)
            m[k + 1] = Decimal(0)
            continue
        alpha = DECIMAL_CONTEXT.divide(m[k], d_k)
        beta = DECIMAL_CONTEXT.divide(m[k + 1], d_k)
        sq_sum = DECIMAL_CONTEXT.add(
            DECIMAL_CONTEXT.multiply(alpha, alpha),
            DECIMAL_CONTEXT.multiply(beta, beta),
        )
        if sq_sum > nine:
            tau = DECIMAL_CONTEXT.divide(three, DECIMAL_CONTEXT.sqrt(sq_sum))
            m[k] = DECIMAL_CONTEXT.multiply(tau, m[k])
            m[k + 1] = DECIMAL_CONTEXT.multiply(tau, m[k + 1])

    return tuple(m)


def _locate_interval(xs: Sequence[Decimal], x: Decimal) -> int:
    for idx in range(len(xs) - 1):
        if xs[idx] <= x <= xs[idx + 1]:
            return idx
    return len(xs) - 2


@dataclass(frozen=True, slots=True)
class ZeroCurve:
    """Continuously compounded ACT/365F zero-rate curve in pure Decimal."""

    curve_date: date
    times: tuple[Decimal, ...]
    zero_rates: tuple[Decimal, ...]
    log_dfs: tuple[Decimal, ...]
    interpolation: InterpolationMethod
    _tangents: tuple[Decimal, ...] = ()
    sweeps_used: int = 1
    max_reprice_residual: Decimal = Decimal(0)

    @classmethod
    def from_zero_rates(
        cls,
        curve_date: date,
        node_dates: Sequence[date],
        zero_rates: Sequence[Decimal],
        interpolation: InterpolationMethod = InterpolationMethod.LOG_LINEAR_DF,
    ) -> ZeroCurve:
        """Construct a ZeroCurve from node dates and continuous ACT/365F zero rates."""
        if len(node_dates) != len(zero_rates) or not node_dates:
            raise ValueError("node_dates and zero_rates must be non-empty and equal length")

        pairs = sorted(zip(node_dates, zero_rates, strict=True), key=lambda p: p[0])
        times: list[Decimal] = [Decimal(0)]
        rates: list[Decimal] = [pairs[0][1]]
        log_dfs: list[Decimal] = [Decimal(0)]

        prev_d = curve_date
        for d, r in pairs:
            if d <= prev_d:
                raise ValueError(
                    f"node dates must be strictly after curve_date and increasing: {d}"
                )
            t = act365f_time(curve_date, d)
            times.append(t)
            rates.append(r)
            log_dfs.append(DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(r, t)))
            prev_d = d

        tangents = (
            _compute_fritsch_carlson_tangents(times, log_dfs)
            if interpolation == InterpolationMethod.MONOTONE_CUBIC_LOG_DF
            else ()
        )
        return cls(
            curve_date=curve_date,
            times=tuple(times),
            zero_rates=tuple(rates),
            log_dfs=tuple(log_dfs),
            interpolation=interpolation,
            _tangents=tangents,
        )

    @classmethod
    def from_discount_factors(
        cls,
        curve_date: date,
        node_dates: Sequence[date],
        discount_factors: Sequence[Decimal],
        interpolation: InterpolationMethod = InterpolationMethod.LOG_LINEAR_DF,
    ) -> ZeroCurve:
        """Construct a ZeroCurve from node dates and discount factors."""
        if len(node_dates) != len(discount_factors) or not node_dates:
            raise ValueError("node_dates and discount_factors must be non-empty and equal length")
        rates: list[Decimal] = []
        for d, df in zip(node_dates, discount_factors, strict=True):
            if df <= Decimal(0):
                raise ValueError(f"discount factor must be > 0, got {df}")
            t = act365f_time(curve_date, d)
            r = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.ln(df)), t)
            rates.append(r)
        return cls.from_zero_rates(curve_date, node_dates, rates, interpolation=interpolation)

    def zero_rate_at_time(self, t: Decimal) -> Decimal:
        """Evaluate continuous zero rate r(t) at ACT/365F time t >= 0."""
        if t < Decimal(0):
            raise ValueError(f"time t ({t}) must be >= 0")
        if t == Decimal(0):
            return self.zero_rates[1] if len(self.zero_rates) > 1 else self.zero_rates[0]

        if t <= self.times[1]:
            if self.interpolation == InterpolationMethod.LINEAR_ZERO:
                return self.zero_rates[1]
            # For log-DF methods on [0, t_1], ln(DF) is linear/Hermite from 0
            return DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(self.log_df_at_time(t)), t)

        if t >= self.times[-1]:
            return self.zero_rates[-1]

        if self.interpolation == InterpolationMethod.LINEAR_ZERO:
            i = _locate_interval(self.times, t)
            t0, t1 = self.times[i], self.times[i + 1]
            r0, r1 = self.zero_rates[i], self.zero_rates[i + 1]
            w = DECIMAL_CONTEXT.divide(
                DECIMAL_CONTEXT.subtract(t, t0), DECIMAL_CONTEXT.subtract(t1, t0)
            )
            return DECIMAL_CONTEXT.add(
                r0, DECIMAL_CONTEXT.multiply(w, DECIMAL_CONTEXT.subtract(r1, r0))
            )

        return DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(self.log_df_at_time(t)), t)

    def log_df_at_time(self, t: Decimal) -> Decimal:
        """Evaluate ln(DF(t)) at ACT/365F time t >= 0."""
        if t < Decimal(0):
            raise ValueError(f"time t ({t}) must be >= 0")
        if t == Decimal(0):
            return Decimal(0)

        if self.interpolation == InterpolationMethod.LINEAR_ZERO:
            r = self.zero_rate_at_time(t)
            return DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(r, t))

        if t >= self.times[-1]:
            return DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.multiply(self.zero_rates[-1], t))

        i = _locate_interval(self.times, t)
        t0, t1 = self.times[i], self.times[i + 1]
        y0, y1 = self.log_dfs[i], self.log_dfs[i + 1]
        h = DECIMAL_CONTEXT.subtract(t1, t0)
        s = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.subtract(t, t0), h)

        if self.interpolation == InterpolationMethod.LOG_LINEAR_DF:
            return DECIMAL_CONTEXT.add(
                y0, DECIMAL_CONTEXT.multiply(s, DECIMAL_CONTEXT.subtract(y1, y0))
            )

        # Fritsch-Carlson cubic Hermite evaluation
        m0, m1 = self._tangents[i], self._tangents[i + 1]
        s2 = DECIMAL_CONTEXT.multiply(s, s)
        s3 = DECIMAL_CONTEXT.multiply(s2, s)
        two = Decimal(2)
        three = Decimal(3)

        h00 = DECIMAL_CONTEXT.add(
            DECIMAL_CONTEXT.subtract(
                DECIMAL_CONTEXT.multiply(two, s3), DECIMAL_CONTEXT.multiply(three, s2)
            ),
            Decimal(1),
        )
        h10 = DECIMAL_CONTEXT.add(
            DECIMAL_CONTEXT.subtract(s3, DECIMAL_CONTEXT.multiply(two, s2)), s
        )
        h01 = DECIMAL_CONTEXT.subtract(
            DECIMAL_CONTEXT.multiply(three, s2), DECIMAL_CONTEXT.multiply(two, s3)
        )
        h11 = DECIMAL_CONTEXT.subtract(s3, s2)

        term0 = DECIMAL_CONTEXT.multiply(h00, y0)
        term1 = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(h10, h), m0)
        term2 = DECIMAL_CONTEXT.multiply(h01, y1)
        term3 = DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(h11, h), m1)
        return DECIMAL_CONTEXT.add(
            DECIMAL_CONTEXT.add(term0, term1),
            DECIMAL_CONTEXT.add(term2, term3),
        )

    def df(self, target_date: date) -> Decimal:
        """Discount factor DF(curve_date, target_date)."""
        t = act365f_time(self.curve_date, target_date)
        return DECIMAL_CONTEXT.exp(self.log_df_at_time(t))

    def zero_rate(self, target_date: date, frequency: int | None = None) -> Decimal:
        """Zero rate at target_date (continuous if frequency is None, else periodic)."""
        t = act365f_time(self.curve_date, target_date)
        r_cont = self.zero_rate_at_time(t)
        if frequency is None:
            return r_cont
        return continuous_to_periodic(r_cont, frequency)

    def forward_rate(self, d1: date, d2: date) -> Decimal:
        """Continuously compounded forward rate over [d1, d2]."""
        if d2 <= d1:
            raise ValueError(f"d2 ({d2}) must be strictly after d1 ({d1})")
        t1 = act365f_time(self.curve_date, d1)
        t2 = act365f_time(self.curve_date, d2)
        ln_df1 = self.log_df_at_time(t1)
        ln_df2 = self.log_df_at_time(t2)
        return DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.subtract(ln_df1, ln_df2),
            DECIMAL_CONTEXT.subtract(t2, t1),
        )


@dataclass(frozen=True, slots=True)
class CalibrationInstrument:
    """Single instrument + market quote used to bootstrap a ZeroCurve."""

    sheet: TermSheet
    quote_type: QuoteType
    quote_value: Decimal


def _target_dirty_price(
    sheet: TermSheet,
    flows: Sequence[CashFlow],
    quote_type: QuoteType,
    quote_value: Decimal,
    curve_date: date,
) -> Decimal:
    if quote_type == QuoteType.PAR_RATE:
        # Instrument is priced at par (100% clean) with coupon_rate = quote_value
        accrued, _ = compute_accrued_interest(sheet, flows, curve_date)
        return DECIMAL_CONTEXT.add(sheet.face_value, accrued)
    if quote_type == QuoteType.CLEAN_PRICE:
        accrued, _ = compute_accrued_interest(sheet, flows, curve_date)
        clean = DECIMAL_CONTEXT.divide(
            DECIMAL_CONTEXT.multiply(quote_value, sheet.face_value), Decimal(100)
        )
        return DECIMAL_CONTEXT.add(clean, accrued)
    return price_from_yield(sheet, flows, quote_value, curve_date).dirty_price


def _solve_node_rate(
    curve_date: date,
    node_dates: list[date],
    node_rates: list[Decimal],
    idx: int,
    future_flows: Sequence[CashFlow],
    target_dirty: Decimal,
    interpolation: InterpolationMethod,
    isin: str,
    tol: Decimal,
    max_iter: int,
) -> Decimal:
    """Solve for continuous zero rate at node_dates[idx] matching target_dirty."""
    mat_date = node_dates[idx]
    t_mat = act365f_time(curve_date, mat_date)

    if len(future_flows) == 1:
        amt = DECIMAL_CONTEXT.add(future_flows[0].coupon, future_flows[0].principal)
        df_mat = DECIMAL_CONTEXT.divide(target_dirty, amt)
        if df_mat <= Decimal(0):
            raise CurveBootstrapError(f"{isin}: non-positive implied DF {df_mat}")
        return DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.minus(DECIMAL_CONTEXT.ln(df_mat)), t_mat)

    def pv_err(r_candidate: Decimal) -> Decimal:
        trial_rates = list(node_rates)
        trial_rates[idx] = r_candidate
        cand_curve = ZeroCurve.from_zero_rates(
            curve_date, node_dates, trial_rates, interpolation=interpolation
        )
        pv = Decimal(0)
        for cf in future_flows:
            cf_date = cf.unadjusted_end or cf.accrual_end
            amt = DECIMAL_CONTEXT.add(cf.coupon, cf.principal)
            pv = DECIMAL_CONTEXT.add(pv, DECIMAL_CONTEXT.multiply(amt, cand_curve.df(cf_date)))
        return DECIMAL_CONTEXT.subtract(pv, target_dirty)

    lo = Decimal("-0.20")
    hi = Decimal("0.50")
    for _ in range(40):
        if pv_err(lo) >= Decimal(0):
            break
        lo = DECIMAL_CONTEXT.multiply(lo, Decimal(2))
    else:
        raise CurveBootstrapError(f"{isin}: failed to bracket lower zero rate")

    for _ in range(40):
        if pv_err(hi) <= Decimal(0):
            break
        hi = DECIMAL_CONTEXT.multiply(hi, Decimal(2))
    else:
        raise CurveBootstrapError(f"{isin}: failed to bracket upper zero rate")

    two = Decimal(2)
    r_cur = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), two)
    eps = Decimal("1e-9")
    for _ in range(max_iter):
        err = pv_err(r_cur)
        if abs(err) < tol:
            return r_cur
        if err > Decimal(0):
            lo = r_cur
        else:
            hi = r_cur

        err_eps = pv_err(DECIMAL_CONTEXT.add(r_cur, eps))
        deriv = DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.subtract(err_eps, err), eps)
        r_next = None
        if abs(deriv) > Decimal("1e-18"):
            cand = DECIMAL_CONTEXT.subtract(r_cur, DECIMAL_CONTEXT.divide(err, deriv))
            if lo < cand < hi:
                r_next = cand
        r_cur = (
            r_next
            if r_next is not None
            else DECIMAL_CONTEXT.divide(DECIMAL_CONTEXT.add(lo, hi), two)
        )

    if abs(pv_err(r_cur)) < tol:
        return r_cur
    raise CurveBootstrapError(f"{isin}: bootstrap failed to converge within {max_iter} iterations")


def bootstrap_zero_curve(
    curve_date: date,
    instruments: Sequence[CalibrationInstrument],
    calendar: BusinessCalendar,
    *,
    interpolation: InterpolationMethod = InterpolationMethod.LOG_LINEAR_DF,
    tol: Decimal = Decimal("1e-13"),
    max_iter: int = 100,
    max_sweeps: int = 15,
) -> ZeroCurve:
    """Sequentially bootstrap a continuous ACT/365F ZeroCurve from calibration instruments."""
    if not instruments:
        raise ValueError("at least one calibration instrument is required")

    ordered = sorted(instruments, key=lambda item: item.sheet.maturity_date)
    prepared: list[tuple[str, date, list[CashFlow], Decimal]] = []
    for item in ordered:
        sheet = (
            item.sheet.model_copy(update={"coupon_rate": item.quote_value})
            if item.quote_type == QuoteType.PAR_RATE
            else item.sheet
        )
        flows = build_cash_flows(sheet, calendar)
        future_flows = [cf for cf in flows if (cf.unadjusted_end or cf.accrual_end) > curve_date]
        if not future_flows:
            raise CurveBootstrapError(f"{sheet.isin}: no cash flows after curve_date {curve_date}")
        target_dirty = _target_dirty_price(
            sheet, flows, item.quote_type, item.quote_value, curve_date
        )
        prepared.append((sheet.isin, sheet.maturity_date, future_flows, target_dirty))

    node_dates: list[date] = []
    node_rates: list[Decimal] = []
    for isin, mat_date, future_flows, target_dirty in prepared:
        node_dates.append(mat_date)
        node_rates.append(Decimal("0.05"))
        idx = len(node_dates) - 1
        node_rates[idx] = _solve_node_rate(
            curve_date,
            node_dates,
            node_rates,
            idx,
            future_flows,
            target_dirty,
            interpolation,
            isin,
            tol,
            max_iter,
        )

    # Non-local cubic Hermite tangents depend on adjacent nodes; refine with Gauss-Seidel sweeps.
    sweeps_used = 1
    max_err = Decimal(0)
    if interpolation == InterpolationMethod.MONOTONE_CUBIC_LOG_DF and len(prepared) > 2:
        for sweep in range(1, max_sweeps + 1):
            sweeps_used = sweep
            curve = ZeroCurve.from_zero_rates(
                curve_date, node_dates, node_rates, interpolation=interpolation
            )
            max_err = Decimal(0)
            for idx, (isin, _, future_flows, target_dirty) in enumerate(prepared):
                pv = Decimal(0)
                for cf in future_flows:
                    cf_date = cf.unadjusted_end or cf.accrual_end
                    amt = DECIMAL_CONTEXT.add(cf.coupon, cf.principal)
                    pv = DECIMAL_CONTEXT.add(pv, DECIMAL_CONTEXT.multiply(amt, curve.df(cf_date)))
                err = abs(DECIMAL_CONTEXT.subtract(pv, target_dirty))
                if err > max_err:
                    max_err = err
                if err >= tol:
                    node_rates[idx] = _solve_node_rate(
                        curve_date,
                        node_dates,
                        node_rates,
                        idx,
                        future_flows,
                        target_dirty,
                        interpolation,
                        isin,
                        tol,
                        max_iter,
                    )
            if max_err < tol:
                break
        else:
            raise CurveConvergenceError(
                f"Gauss-Seidel bootstrap did not converge within {max_sweeps} sweeps "
                f"(max_reprice_residual={max_err})"
            )

    final_curve = ZeroCurve.from_zero_rates(
        curve_date, node_dates, node_rates, interpolation=interpolation
    )
    return ZeroCurve(
        curve_date=final_curve.curve_date,
        times=final_curve.times,
        zero_rates=final_curve.zero_rates,
        log_dfs=final_curve.log_dfs,
        interpolation=final_curve.interpolation,
        _tangents=final_curve._tangents,
        sweeps_used=sweeps_used,
        max_reprice_residual=max_err,
    )
