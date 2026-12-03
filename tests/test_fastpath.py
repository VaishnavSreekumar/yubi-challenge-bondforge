"""Differential parity, scope-dispatcher, Hypothesis, and multiprocessing tests for fastpath."""

from __future__ import annotations

import time
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from bondforge.conventions.calendars import RuleCalendar
from bondforge.fastpath.engine import (
    build_fast_batch,
    is_fastpath_supported,
    price_batch,
    yield_batch,
)
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    RedemptionEntry,
    StepRateEntry,
    StubType,
    TermSheet,
)
from bondforge.pricing.engine import price_from_yield, yield_from_price

NONE_CAL = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))


def _build_diverse_sheet_pool(rng: np.random.Generator, n_sheets: int = 120) -> list[TermSheet]:
    pool: list[TermSheet] = []
    freqs = [Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]
    dcs = [DayCount.THIRTY_E_360, DayCount.ACT_365F, DayCount.ACT_ACT_ICMA]

    for i in range(n_sheets):
        kind = i % 6
        years = int(rng.integers(2, 16))
        issue = date(2024, 1, 15)
        mat = date(2024 + years, 1, 15)
        freq = freqs[int(rng.integers(0, len(freqs)))]
        dc = dcs[int(rng.integers(0, len(dcs)))]
        rate = Decimal(str(round(float(rng.uniform(0.01, 0.14)), 4)))

        if kind == 0:  # fixed
            pool.append(
                TermSheet(
                    issuer=f"Pool_{i}",
                    isin="IN9900000013",
                    currency="INR",
                    face_value=Decimal("100"),
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.FIXED,
                    coupon_rate=rate,
                    frequency=freq,
                    day_count=dc,
                    business_day_convention=BusinessDayConvention.UNADJUSTED,
                    calendar="NONE",
                )
            )
        elif kind == 1:  # ex-dividend fixed
            pool.append(
                TermSheet(
                    issuer=f"Pool_{i}",
                    isin="IN9900000013",
                    currency="INR",
                    face_value=Decimal("100"),
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.FIXED,
                    coupon_rate=rate,
                    frequency=freq,
                    day_count=dc,
                    business_day_convention=BusinessDayConvention.UNADJUSTED,
                    calendar="NONE",
                    record_date_days=10,
                )
            )
        elif kind == 2:  # amortising
            pool.append(
                TermSheet(
                    issuer=f"Pool_{i}",
                    isin="IN9900000039",
                    currency="INR",
                    face_value=Decimal("100"),
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.AMORTISING,
                    coupon_rate=rate,
                    frequency=Frequency.ANNUAL,
                    day_count=DayCount.ACT_365F,
                    business_day_convention=BusinessDayConvention.UNADJUSTED,
                    calendar="NONE",
                    redemption_schedule=[
                        RedemptionEntry(date=date(2025, 1, 15), amount=Decimal("40")),
                        RedemptionEntry(date=mat, amount=Decimal("60")),
                    ],
                )
            )
        elif kind == 3:  # step-up
            pool.append(
                TermSheet(
                    issuer=f"Pool_{i}",
                    isin="IN9900000021",
                    currency="INR",
                    face_value=Decimal("100"),
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.STEP_UP,
                    step_schedule=[
                        StepRateEntry(effective_date=issue, coupon_rate=rate),
                        StepRateEntry(
                            effective_date=date(2025, 1, 15),
                            coupon_rate=rate + Decimal("0.01"),
                        ),
                    ],
                    frequency=Frequency.ANNUAL,
                    day_count=DayCount.THIRTY_E_360,
                    business_day_convention=BusinessDayConvention.UNADJUSTED,
                    calendar="NONE",
                )
            )
        elif kind == 4:  # zero
            pool.append(
                TermSheet(
                    issuer=f"Pool_{i}",
                    isin="IN9900000013",
                    currency="INR",
                    face_value=Decimal("100"),
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.ZERO,
                    frequency=Frequency.ZERO,
                    day_count=DayCount.ACT_365F,
                    business_day_convention=BusinessDayConvention.UNADJUSTED,
                    calendar="NONE",
                )
            )
        else:  # discount-bill
            pool.append(
                TermSheet(
                    issuer=f"Pool_{i}",
                    isin="IN9900000047",
                    currency="INR",
                    face_value=Decimal("100"),
                    issue_date=issue,
                    maturity_date=issue + timedelta(days=int(rng.integers(30, 365))),
                    coupon_type=CouponType.DISCOUNT_BILL,
                    frequency=Frequency.ZERO,
                    day_count=DayCount.ACT_365F,
                    business_day_convention=BusinessDayConvention.UNADJUSTED,
                    calendar="NONE",
                )
            )
    return pool


def test_scope_dispatcher_routing() -> None:
    """Verify fastpath handles fixed/amortising/bill/ex-div and falls back for stubs/MM."""
    rng = np.random.default_rng(7)
    pool = _build_diverse_sheet_pool(rng, n_sheets=6)  # one of each supported kind
    settles = [date(2024, 6, 15)] * 5 + [date(2024, 2, 1)]

    # Add 2 fallback instruments: short_first stub and money_market_final_period
    stub_sheet = TermSheet(
        issuer="Stub",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 3, 1),
        maturity_date=date(2026, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.08"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        stub_type=StubType.SHORT_FIRST,
    )
    mm_sheet = TermSheet(
        issuer="MM",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.08"),
        frequency=Frequency.ANNUAL,
        day_count=DayCount.ACT_365F,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        money_market_final_period=True,
    )

    sup_stub, reason_stub = is_fastpath_supported(
        stub_sheet, build_cash_flows(stub_sheet, NONE_CAL), date(2024, 6, 15)
    )
    assert sup_stub is False and reason_stub == "irregular_stub"

    sup_mm, reason_mm = is_fastpath_supported(
        mm_sheet, build_cash_flows(mm_sheet, NONE_CAL), date(2024, 6, 15)
    )
    assert sup_mm is False and reason_mm == "money_market_final_period"

    all_sheets = [*pool, stub_sheet, mm_sheet]
    all_settles = [*settles, date(2024, 6, 15), date(2024, 6, 15)]
    yields = [0.07] * len(all_sheets)
    res = price_batch(all_sheets, yields, all_settles, NONE_CAL)
    assert res.fast_count == 6
    assert res.reference_fallback_count == 2


def test_differential_parity_10000_bonds() -> None:
    """10,000-bond parity: |fast - reference| < 1e-9 for price and yield."""
    t0 = time.perf_counter()
    rng = np.random.default_rng(2026)
    pool = _build_diverse_sheet_pool(rng, n_sheets=120)
    n_bonds = 10_000

    idx = rng.integers(0, len(pool), size=n_bonds)
    sheets = [pool[int(i)] for i in idx]
    yields = rng.uniform(-0.005, 0.25, size=n_bonds)
    settles = [
        s.issue_date
        + timedelta(days=int(rng.integers(0, max(1, (s.maturity_date - s.issue_date).days - 10))))
        for s in sheets
    ]

    batch = build_fast_batch(sheets, settles, NONE_CAL)
    fast_p = price_batch(sheets, yields, settles, NONE_CAL)

    # Compare all 10,000 prices against Decimal reference
    ref_clean_pcts = np.zeros(n_bonds, dtype=np.float64)
    for i in range(n_bonds):
        sh = sheets[i]
        fl = build_cash_flows(sh, NONE_CAL) if i < 0 else None
        _ = fl
    # Reuse cached flows inside batch or build once per pool sheet
    flow_cache = {id(s): build_cash_flows(s, NONE_CAL) for s in pool}
    max_price_err = 0.0
    for i in range(n_bonds):
        sh = sheets[i]
        y_dec = Decimal(str(float(yields[i])))
        p_ref = price_from_yield(sh, flow_cache[id(sh)], y_dec, settles[i])
        ref_clean = float(p_ref.clean_pct)
        ref_clean_pcts[i] = ref_clean
        err = abs(float(fast_p.clean_pct[i]) - ref_clean)
        if err > max_price_err:
            max_price_err = err

    assert max_price_err < 1e-9

    # Yield parity across all 10,000 bonds (recovering original yields from ref clean prices)
    fast_y = yield_batch(sheets, ref_clean_pcts, settles, NONE_CAL)
    max_yield_err = float(np.max(np.abs(fast_y.ytm - yields)))
    assert max_yield_err < 1e-9

    # Direct yield_from_price comparison on first 200 bonds
    for i in range(200):
        sh = sheets[i]
        ref_y = yield_from_price(
            sh, flow_cache[id(sh)], Decimal(str(float(ref_clean_pcts[i]))), settles[i]
        )
        assert abs(float(fast_y.ytm[i]) - float(ref_y.ytm)) < 1e-9

    elapsed = time.perf_counter() - t0
    print(
        f"\n[parity 10k] max_price_err={max_price_err:.2e}, "
        f"max_yield_err={max_yield_err:.2e}, elapsed={elapsed:.2f}s"
    )
    assert batch.n_total == n_bonds


@settings(max_examples=300, deadline=None)
@given(
    coupon_bps=st.integers(min_value=0, max_value=2000),
    years=st.integers(min_value=1, max_value=30),
    freq=st.sampled_from([Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]),
    ytm_bps=st.integers(min_value=-50, max_value=2500),
    offset_days=st.integers(min_value=0, max_value=300),
    ex_div_days=st.sampled_from([0, 10]),
    use_stub=st.booleans(),
)
def test_hypothesis_adversarial_fastpath_parity(
    coupon_bps: int,
    years: int,
    freq: Frequency,
    ytm_bps: int,
    offset_days: int,
    ex_div_days: int,
    use_stub: bool,
) -> None:
    issue = date(2024, 2, 1) if use_stub else date(2024, 1, 15)
    maturity = date(2024 + years, 1, 15)
    settle = min(issue + timedelta(days=offset_days), maturity - timedelta(days=20))
    coupon = DECIMAL_CONTEXT.divide(Decimal(coupon_bps), Decimal(10000))
    ytm = DECIMAL_CONTEXT.divide(Decimal(ytm_bps), Decimal(10000))

    sheet = TermSheet(
        issuer="Adv Parity",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=issue,
        maturity_date=maturity,
        coupon_type=CouponType.FIXED,
        coupon_rate=coupon,
        frequency=freq,
        day_count=DayCount.ACT_365F,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        stub_type=StubType.SHORT_FIRST if use_stub else StubType.NONE,
        record_date_days=ex_div_days,
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    p_ref = price_from_yield(sheet, flows, ytm, settle)
    p_fast = price_batch([sheet], [float(ytm)], settle, NONE_CAL)
    assert abs(float(p_fast.clean_pct[0]) - float(p_ref.clean_pct)) < 1e-9

    y_fast = yield_batch([sheet], [float(p_ref.clean_pct)], settle, NONE_CAL)
    assert abs(float(y_fast.ytm[0]) - float(ytm)) < 1e-9


def test_multiprocessing_matches_single_process() -> None:
    """Chunked multiprocessing fan-out must match single-process results identically."""
    rng = np.random.default_rng(99)
    pool = _build_diverse_sheet_pool(rng, n_sheets=12)
    sheets = [pool[i % len(pool)] for i in range(200)]
    yields = rng.uniform(0.02, 0.12, size=200)
    settle = date(2024, 6, 15)

    res_single = price_batch(sheets, yields, settle, NONE_CAL, workers=1)
    res_multi = price_batch(sheets, yields, settle, NONE_CAL, workers=2)

    assert res_single.fast_count == res_multi.fast_count
    assert res_single.reference_fallback_count == res_multi.reference_fallback_count
    np.testing.assert_array_equal(res_single.dirty_price, res_multi.dirty_price)
    np.testing.assert_array_equal(res_single.clean_price, res_multi.clean_price)
    np.testing.assert_array_equal(res_single.modified_duration, res_multi.modified_duration)
    np.testing.assert_array_equal(res_single.dv01, res_multi.dv01)
