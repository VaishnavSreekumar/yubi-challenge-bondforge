"""Vectorized NumPy float64 pricing & yield engine with explicit scope dispatcher."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import numpy as np
from numpy.typing import NDArray

from bondforge.conventions.calendars import BusinessCalendar
from bondforge.conventions.daycount import DayCountContext, get_day_count
from bondforge.instruments.cashflows import CashFlow, build_cash_flows
from bondforge.io.schema import DECIMAL_CONTEXT, CouponType, Frequency, TermSheet
from bondforge.pricing.engine import (
    compute_accrued_interest,
    price_from_yield,
    risk_measures,
    yield_from_price,
)
from bondforge.schedule.generator import FREQUENCY_PER_YEAR

Float64Array = NDArray[np.float64]
Int64Array = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

_CASHFLOW_CACHE: dict[tuple[str, str], tuple[CashFlow, ...]] = {}


def _sheet_cache_key(sheet: TermSheet, calendar: BusinessCalendar) -> tuple[str, str]:
    canonical = sheet.model_dump_json()
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return (digest, calendar.name)


def get_cached_cash_flows(sheet: TermSheet, calendar: BusinessCalendar) -> tuple[CashFlow, ...]:
    """Return cached reference CashFlow tuple for (sheet, calendar)."""
    key = _sheet_cache_key(sheet, calendar)
    cached = _CASHFLOW_CACHE.get(key)
    if cached is not None:
        return cached
    flows = build_cash_flows(sheet, calendar)
    _CASHFLOW_CACHE[key] = flows
    return flows


def clear_cashflow_cache() -> None:
    """Clear the module-level cash-flow schedule cache."""
    _CASHFLOW_CACHE.clear()


def is_fastpath_supported(
    sheet: TermSheet, flows: Sequence[CashFlow], settlement_date: date
) -> tuple[bool, str]:
    """Explicit scope dispatcher: return (supported, reason)."""
    if any(cf.is_stub for cf in flows):
        return False, "irregular_stub"
    future_flows = [cf for cf in flows if (cf.unadjusted_end or cf.accrual_end) > settlement_date]
    if (
        sheet.money_market_final_period
        and len(future_flows) == 1
        and sheet.coupon_type != CouponType.DISCOUNT_BILL
    ):
        return False, "money_market_final_period"
    return True, "fastpath"


@dataclass(frozen=True, slots=True)
class PreparedFastBatch:
    """Precomputed padded cash-flow matrices and routing metadata for N bonds."""

    n_total: int
    fast_coupon_indices: Int64Array
    fast_bill_indices: Int64Array
    fallback_indices: tuple[int, ...]
    fallback_reasons: tuple[str, ...]
    # Coupon / zero matrices (N_c, M)
    amounts: Float64Array
    exponents: Float64Array
    mask: BoolArray
    freq: Float64Array
    face: Float64Array
    accrued: Float64Array
    # Discount-bill vectors (N_b,)
    bill_days: Float64Array
    bill_face: Float64Array
    # Fallback inputs
    fallback_sheets: tuple[TermSheet, ...]
    fallback_flows: tuple[tuple[CashFlow, ...], ...]
    fallback_settles: tuple[date, ...]


@dataclass(frozen=True, slots=True)
class BatchPriceResult:
    """Vectorized batch pricing output with explicit routing split."""

    dirty_price: Float64Array
    clean_price: Float64Array
    accrued_interest: Float64Array
    dirty_pct: Float64Array
    clean_pct: Float64Array
    macaulay_duration: Float64Array
    modified_duration: Float64Array
    convexity: Float64Array
    dv01: Float64Array
    fast_count: int
    reference_fallback_count: int
    fast_pct: float


@dataclass(frozen=True, slots=True)
class BatchYieldResult:
    """Vectorized batch yield-solver output with iteration counts and routing split."""

    ytm: Float64Array
    iterations: Int64Array
    fast_count: int
    reference_fallback_count: int
    fast_pct: float


def build_fast_batch(
    sheets: Sequence[TermSheet],
    settlement_dates: Sequence[date] | date,
    calendar: BusinessCalendar,
) -> PreparedFastBatch:
    """Build padded NumPy cash-flow matrices from cached reference schedules."""
    n = len(sheets)
    settles = (
        [settlement_dates] * n if isinstance(settlement_dates, date) else list(settlement_dates)
    )
    if len(settles) != n:
        raise ValueError("settlement_dates length must match sheets length")

    coupon_idx: list[int] = []
    coupon_rows: list[tuple[list[float], list[float], float, float, float]] = []
    bill_idx: list[int] = []
    bill_rows: list[tuple[float, float]] = []
    fb_idx: list[int] = []
    fb_reasons: list[str] = []
    fb_sheets: list[TermSheet] = []
    fb_flows: list[tuple[CashFlow, ...]] = []
    fb_settles: list[date] = []

    max_len = 1
    for i, (sheet, settle) in enumerate(zip(sheets, settles, strict=True)):
        flows = get_cached_cash_flows(sheet, calendar)
        supported, reason = is_fastpath_supported(sheet, flows, settle)
        if not supported:
            fb_idx.append(i)
            fb_reasons.append(reason)
            fb_sheets.append(sheet)
            fb_flows.append(flows)
            fb_settles.append(settle)
            continue

        if sheet.coupon_type == CouponType.DISCOUNT_BILL:
            bill_idx.append(i)
            bill_rows.append((float((sheet.maturity_date - settle).days), float(sheet.face_value)))
            continue

        # Coupon or zero bond routed to matrix kernel
        start_pos = 0
        for pos, cf in enumerate(flows):
            if (cf.unadjusted_end or cf.accrual_end) > settle:
                start_pos = pos
                break
        future = flows[start_pos:]
        active_cf = future[0]
        accrued_dec, ex_div = compute_accrued_interest(sheet, flows, settle)

        dc_calc = get_day_count(sheet.day_count)
        freq_int = FREQUENCY_PER_YEAR[sheet.frequency]
        ctx_0 = DayCountContext(
            ref_start=active_cf.ref_start,
            ref_end=active_cf.ref_end,
            frequency=freq_int if freq_int > 0 else None,
            is_termination=active_cf.is_redemption,
            ref_periods=active_cf.ref_periods,
        )
        u_start_0 = active_cf.unadjusted_start or active_cf.accrual_start
        u_end_0 = active_cf.unadjusted_end or active_cf.accrual_end

        if sheet.coupon_type == CouponType.ZERO and sheet.frequency == Frequency.ZERO:
            yf_rem = dc_calc.year_fraction(settle, sheet.maturity_date, ctx_0)
            amts = [float(active_cf.principal)]
            exps = [float(yf_rem)]
            eff_freq = 1.0
        else:
            full_yf = dc_calc.year_fraction(u_start_0, u_end_0, ctx_0)
            rem_yf = dc_calc.year_fraction(settle, u_end_0, ctx_0)
            w = float(DECIMAL_CONTEXT.divide(rem_yf, full_yf))
            amts = [
                float(cf.principal if (k == 0 and ex_div) else (cf.coupon + cf.principal))
                for k, cf in enumerate(future)
            ]
            exps = [w + float(k) for k in range(len(future))]
            eff_freq = float(freq_int)

        if len(amts) > max_len:
            max_len = len(amts)
        coupon_idx.append(i)
        coupon_rows.append((amts, exps, eff_freq, float(sheet.face_value), float(accrued_dec)))

    n_c = len(coupon_idx)
    amounts_arr = np.zeros((n_c, max_len), dtype=np.float64)
    exponents_arr = np.zeros((n_c, max_len), dtype=np.float64)
    mask_arr = np.zeros((n_c, max_len), dtype=np.bool_)
    freq_arr = np.zeros(n_c, dtype=np.float64)
    face_arr = np.zeros(n_c, dtype=np.float64)
    accrued_arr = np.zeros(n_c, dtype=np.float64)

    for row_i, (amts, exps, eff_f, fc, acc) in enumerate(coupon_rows):
        m = len(amts)
        amounts_arr[row_i, :m] = amts
        exponents_arr[row_i, :m] = exps
        mask_arr[row_i, :m] = True
        freq_arr[row_i] = eff_f
        face_arr[row_i] = fc
        accrued_arr[row_i] = acc

    n_b = len(bill_idx)
    bill_days_arr = (
        np.array([r[0] for r in bill_rows], dtype=np.float64)
        if n_b
        else np.zeros(0, dtype=np.float64)
    )
    bill_face_arr = (
        np.array([r[1] for r in bill_rows], dtype=np.float64)
        if n_b
        else np.zeros(0, dtype=np.float64)
    )

    return PreparedFastBatch(
        n_total=n,
        fast_coupon_indices=np.array(coupon_idx, dtype=np.int64),
        fast_bill_indices=np.array(bill_idx, dtype=np.int64),
        fallback_indices=tuple(fb_idx),
        fallback_reasons=tuple(fb_reasons),
        amounts=amounts_arr,
        exponents=exponents_arr,
        mask=mask_arr,
        freq=freq_arr,
        face=face_arr,
        accrued=accrued_arr,
        bill_days=bill_days_arr,
        bill_face=bill_face_arr,
        fallback_sheets=tuple(fb_sheets),
        fallback_flows=tuple(fb_flows),
        fallback_settles=tuple(fb_settles),
    )


def price_prepared_batch(
    batch: PreparedFastBatch, yields: Sequence[float] | Float64Array
) -> BatchPriceResult:
    """Price a PreparedFastBatch for given yields (in decimal, e.g. 0.0718)."""
    y_all = np.asarray(yields, dtype=np.float64)
    if y_all.shape[0] != batch.n_total:
        raise ValueError("yields length must match batch.n_total")

    n = batch.n_total
    dirty = np.zeros(n, dtype=np.float64)
    clean = np.zeros(n, dtype=np.float64)
    accrued = np.zeros(n, dtype=np.float64)
    dirty_pct = np.zeros(n, dtype=np.float64)
    clean_pct = np.zeros(n, dtype=np.float64)
    mac_dur = np.zeros(n, dtype=np.float64)
    mod_dur = np.zeros(n, dtype=np.float64)
    conv = np.zeros(n, dtype=np.float64)
    dv01 = np.zeros(n, dtype=np.float64)

    if batch.fast_coupon_indices.size > 0:
        idx = batch.fast_coupon_indices
        y_c = y_all[idx]
        base = 1.0 + y_c / batch.freq
        if np.any(base <= 0.0):
            raise ValueError("invalid yield in fastpath batch: 1 + y/f <= 0")
        base_2d = base[:, None]
        dfs = np.where(batch.mask, np.power(base_2d, -batch.exponents), 0.0)
        pvs = batch.amounts * dfs
        d_c = pvs.sum(axis=1)
        c_c = d_c - batch.accrued
        t_years = batch.exponents / batch.freq[:, None]
        mac_c = (t_years * pvs).sum(axis=1) / d_c
        mod_c = mac_c / base
        conv_c = ((batch.exponents * (batch.exponents + 1.0)) * pvs).sum(axis=1) / (
            d_c * batch.freq * batch.freq * base * base
        )
        dv01_c = mod_c * d_c * 1e-4

        dirty[idx] = d_c
        clean[idx] = c_c
        accrued[idx] = batch.accrued
        dirty_pct[idx] = (d_c / batch.face) * 100.0
        clean_pct[idx] = (c_c / batch.face) * 100.0
        mac_dur[idx] = mac_c
        mod_dur[idx] = mod_c
        conv[idx] = conv_c
        dv01[idx] = dv01_c

    if batch.fast_bill_indices.size > 0:
        b_idx = batch.fast_bill_indices
        y_b = y_all[b_idx]
        t_yr_b = batch.bill_days / 365.0
        denom_b = 1.0 + y_b * t_yr_b
        if np.any(denom_b <= 0.0):
            raise ValueError("invalid T-bill yield in fastpath batch: 1 + y*days/365 <= 0")
        d_b = batch.bill_face / denom_b
        mod_b = t_yr_b / denom_b
        conv_b = (2.0 * t_yr_b * t_yr_b) / (denom_b * denom_b)

        dirty[b_idx] = d_b
        clean[b_idx] = d_b
        accrued[b_idx] = 0.0
        dirty_pct[b_idx] = (d_b / batch.bill_face) * 100.0
        clean_pct[b_idx] = dirty_pct[b_idx]
        mac_dur[b_idx] = t_yr_b
        mod_dur[b_idx] = mod_b
        conv[b_idx] = conv_b
        dv01[b_idx] = mod_b * d_b * 1e-4

    for pos, orig_i in enumerate(batch.fallback_indices):
        sh = batch.fallback_sheets[pos]
        fl = batch.fallback_flows[pos]
        st_d = batch.fallback_settles[pos]
        y_dec = Decimal(str(float(y_all[orig_i])))
        p_res = price_from_yield(sh, fl, y_dec, st_d)
        r_res = risk_measures(sh, fl, y_dec, st_d)
        dirty[orig_i] = float(p_res.dirty_price)
        clean[orig_i] = float(p_res.clean_price)
        accrued[orig_i] = float(p_res.accrued_interest)
        dirty_pct[orig_i] = float(p_res.dirty_pct)
        clean_pct[orig_i] = float(p_res.clean_pct)
        mac_dur[orig_i] = float(r_res.macaulay_duration)
        mod_dur[orig_i] = float(r_res.modified_duration)
        conv[orig_i] = float(r_res.convexity)
        dv01[orig_i] = float(r_res.dv01)

    fb_count = len(batch.fallback_indices)
    fast_count = n - fb_count
    fast_pct = (100.0 * fast_count / n) if n > 0 else 100.0
    return BatchPriceResult(
        dirty_price=dirty,
        clean_price=clean,
        accrued_interest=accrued,
        dirty_pct=dirty_pct,
        clean_pct=clean_pct,
        macaulay_duration=mac_dur,
        modified_duration=mod_dur,
        convexity=conv,
        dv01=dv01,
        fast_count=fast_count,
        reference_fallback_count=fb_count,
        fast_pct=fast_pct,
    )


def yield_prepared_batch(
    batch: PreparedFastBatch,
    clean_pcts: Sequence[float] | Float64Array,
    *,
    tol_pct: float = 1e-12,
    max_iter: int = 100,
) -> BatchYieldResult:
    """Solve yields from clean prices (% of face) using vectorized Newton + bisection fallback."""
    p_all = np.asarray(clean_pcts, dtype=np.float64)
    if p_all.shape[0] != batch.n_total:
        raise ValueError("clean_pcts length must match batch.n_total")

    n = batch.n_total
    ytms = np.zeros(n, dtype=np.float64)
    iters = np.zeros(n, dtype=np.int64)

    if batch.fast_coupon_indices.size > 0:
        idx = batch.fast_coupon_indices
        n_c = idx.size
        target_dirty_pct = p_all[idx] + (batch.accrued / batch.face) * 100.0
        scale = 100.0 / batch.face

        domain_floor = -batch.freq + 1e-9
        lo = np.maximum(domain_floor, -0.25)
        hi = np.full(n_c, 0.50, dtype=np.float64)

        def eval_vec(y_vec: Float64Array) -> tuple[Float64Array, Float64Array]:
            base = 1.0 + y_vec / batch.freq
            dfs = np.where(batch.mask, np.power(base[:, None], -batch.exponents), 0.0)
            pvs = batch.amounts * dfs
            err = pvs.sum(axis=1) * scale - target_dirty_pct
            deriv = (-(batch.exponents / (batch.freq * base)[:, None]) * pvs).sum(axis=1) * scale
            return err, deriv

        for _ in range(40):
            err_lo, _ = eval_vec(lo)
            need = err_lo < 0.0
            if not np.any(need):
                break
            lo = np.where(need, 0.5 * (lo + domain_floor), lo)

        for _ in range(40):
            err_hi, _ = eval_vec(hi)
            need = err_hi > 0.0
            if not np.any(need):
                break
            hi = np.where(need, hi * 2.0, hi)

        y = np.full(n_c, 0.06, dtype=np.float64)
        out_of_bounds = (y <= lo) | (y >= hi)
        y = np.where(out_of_bounds, 0.5 * (lo + hi), y)

        active = np.ones(n_c, dtype=np.bool_)
        it_arr = np.zeros(n_c, dtype=np.int64)

        for it in range(1, max_iter + 1):
            if not np.any(active):
                break
            err, deriv = eval_vec(y)
            conv_now = active & (np.abs(err) < tol_pct)
            it_arr = np.where(conv_now, it, it_arr)
            active = active & ~conv_now
            if not np.any(active):
                break

            lo = np.where(active & (err > 0.0), y, lo)
            hi = np.where(active & (err <= 0.0), y, hi)

            safe_deriv = np.where(np.abs(deriv) > 1e-18, deriv, 1.0)
            y_new = y - err / safe_deriv
            use_newton = active & (np.abs(deriv) > 1e-18) & (y_new > lo) & (y_new < hi)
            y_bisect = 0.5 * (lo + hi)
            y = np.where(active, np.where(use_newton, y_new, y_bisect), y)

        it_arr = np.where(active, max_iter, it_arr)
        ytms[idx] = y
        iters[idx] = it_arr

    if batch.fast_bill_indices.size > 0:
        b_idx = batch.fast_bill_indices
        p_b = p_all[b_idx]
        ytms[b_idx] = ((100.0 - p_b) / p_b) * (365.0 / batch.bill_days)
        iters[b_idx] = 0

    for pos, orig_i in enumerate(batch.fallback_indices):
        sh = batch.fallback_sheets[pos]
        fl = batch.fallback_flows[pos]
        st_d = batch.fallback_settles[pos]
        res = yield_from_price(sh, fl, Decimal(str(float(p_all[orig_i]))), st_d)
        ytms[orig_i] = float(res.ytm)
        iters[orig_i] = res.iterations

    fb_count = len(batch.fallback_indices)
    fast_count = n - fb_count
    fast_pct = (100.0 * fast_count / n) if n > 0 else 100.0
    return BatchYieldResult(
        ytm=ytms,
        iterations=iters,
        fast_count=fast_count,
        reference_fallback_count=fb_count,
        fast_pct=fast_pct,
    )


def _price_chunk_worker(
    args: tuple[list[TermSheet], list[float], list[date], BusinessCalendar],
) -> BatchPriceResult:
    sheets_c, yields_c, settles_c, cal = args
    batch = build_fast_batch(sheets_c, settles_c, cal)
    return price_prepared_batch(batch, yields_c)


def price_batch(
    sheets: Sequence[TermSheet],
    yields: Sequence[float] | Float64Array,
    settlement_dates: Sequence[date] | date,
    calendar: BusinessCalendar,
    *,
    workers: int = 1,
    chunk_size: int | None = None,
) -> BatchPriceResult:
    """Price N bonds via vectorized fastpath with optional chunked streaming & multiprocessing."""
    n = len(sheets)
    y_arr = np.asarray(yields, dtype=np.float64)
    settles = (
        [settlement_dates] * n if isinstance(settlement_dates, date) else list(settlement_dates)
    )
    if chunk_size is not None and chunk_size > 0 and n > chunk_size and workers <= 1:
        dirty = np.zeros(n, dtype=np.float64)
        clean = np.zeros(n, dtype=np.float64)
        accrued = np.zeros(n, dtype=np.float64)
        dirty_pct = np.zeros(n, dtype=np.float64)
        clean_pct = np.zeros(n, dtype=np.float64)
        mac_dur = np.zeros(n, dtype=np.float64)
        mod_dur = np.zeros(n, dtype=np.float64)
        conv = np.zeros(n, dtype=np.float64)
        dv01 = np.zeros(n, dtype=np.float64)
        fast_total = 0
        fb_total = 0
        for start in range(0, n, chunk_size):
            end = min(n, start + chunk_size)
            c_batch = build_fast_batch(sheets[start:end], settles[start:end], calendar)
            part = price_prepared_batch(c_batch, y_arr[start:end])
            dirty[start:end] = part.dirty_price
            clean[start:end] = part.clean_price
            accrued[start:end] = part.accrued_interest
            dirty_pct[start:end] = part.dirty_pct
            clean_pct[start:end] = part.clean_pct
            mac_dur[start:end] = part.macaulay_duration
            mod_dur[start:end] = part.modified_duration
            conv[start:end] = part.convexity
            dv01[start:end] = part.dv01
            fast_total += part.fast_count
            fb_total += part.reference_fallback_count
        return BatchPriceResult(
            dirty_price=dirty,
            clean_price=clean,
            accrued_interest=accrued,
            dirty_pct=dirty_pct,
            clean_pct=clean_pct,
            macaulay_duration=mac_dur,
            modified_duration=mod_dur,
            convexity=conv,
            dv01=dv01,
            fast_count=fast_total,
            reference_fallback_count=fb_total,
            fast_pct=(100.0 * fast_total / n) if n > 0 else 100.0,
        )

    if workers <= 1 or n < workers:
        batch = build_fast_batch(sheets, settles, calendar)
        return price_prepared_batch(batch, y_arr)

    mp_chunk = (n + workers - 1) // workers
    tasks = []
    for start in range(0, n, mp_chunk):
        end = min(n, start + mp_chunk)
        tasks.append(
            (list(sheets[start:end]), y_arr[start:end].tolist(), settles[start:end], calendar)
        )

    with ProcessPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(_price_chunk_worker, tasks))

    fast_total = sum(p.fast_count for p in parts)
    fb_total = sum(p.reference_fallback_count for p in parts)
    return BatchPriceResult(
        dirty_price=np.concatenate([p.dirty_price for p in parts]),
        clean_price=np.concatenate([p.clean_price for p in parts]),
        accrued_interest=np.concatenate([p.accrued_interest for p in parts]),
        dirty_pct=np.concatenate([p.dirty_pct for p in parts]),
        clean_pct=np.concatenate([p.clean_pct for p in parts]),
        macaulay_duration=np.concatenate([p.macaulay_duration for p in parts]),
        modified_duration=np.concatenate([p.modified_duration for p in parts]),
        convexity=np.concatenate([p.convexity for p in parts]),
        dv01=np.concatenate([p.dv01 for p in parts]),
        fast_count=fast_total,
        reference_fallback_count=fb_total,
        fast_pct=(100.0 * fast_total / n) if n > 0 else 100.0,
    )


def yield_batch(
    sheets: Sequence[TermSheet],
    clean_pcts: Sequence[float] | Float64Array,
    settlement_dates: Sequence[date] | date,
    calendar: BusinessCalendar,
) -> BatchYieldResult:
    """Solve yields for N bonds via vectorized fastpath with explicit fallback."""
    batch = build_fast_batch(sheets, settlement_dates, calendar)
    return yield_prepared_batch(batch, clean_pcts)
