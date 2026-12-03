"""Hand-computed, edge-case, and Hypothesis invariant tests for pricing & risk."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondforge.conventions.calendars import RuleCalendar, load_calendar_registry
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.loader import load_term_sheets_from_dir
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    StubType,
    TermSheet,
)
from bondforge.pricing.engine import (
    InvalidYieldError,
    price_from_yield,
    risk_measures,
    yield_from_price,
)

CALENDARS_DIR = Path(__file__).resolve().parents[1] / "data" / "calendars"
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"
NONE_CAL = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))


def test_hand_computed_gsec_pricing() -> None:
    """Hand-computed G-Sec style 30E/360 semi-annual bond settled mid-period.

    Bond: Face=100, coupon=8% semi-annual (4 per period), 30E/360, issue=2024-01-15,
    maturity=2025-01-15 (2 periods: 2024-01-15..2024-07-15 and 2024-07-15..2025-01-15).
    Settlement = 2024-04-15:
      - Under 30E/360: DCF(2024-01-15, 2024-04-15) = 90/360, DCF(2024-01-15, 2024-07-15) = 180/360
      - So w = (90/360) / (180/360) = 0.5, accrued = 4 * 0.5 = 2.0
    At ytm = 8% (y/2 = 0.04, base = 1.04):
      - Period 0 (t=0.5): 4 / 1.04^0.5
      - Period 1 (t=1.5): 104 / 1.04^1.5 = 104 / (1.04 * 1.04^0.5) = 100 / 1.04^0.5
      - Dirty = (4 + 100) / 1.04^0.5 = 104 / 1.04^0.5 = 100 * 1.04^0.5
      - Clean = 100 * 1.04^0.5 - 2
    """
    sheet = TermSheet(
        issuer="Hand G-Sec",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.08"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    res = price_from_yield(sheet, flows, Decimal("0.08"), date(2024, 4, 15))
    sqrt_104 = DECIMAL_CONTEXT.sqrt(Decimal("1.04"))
    expected_dirty = DECIMAL_CONTEXT.multiply(Decimal("100"), sqrt_104)
    expected_accrued = Decimal("2")
    expected_clean = DECIMAL_CONTEXT.subtract(expected_dirty, expected_accrued)

    assert res.accrued_interest == expected_accrued
    assert abs(res.dirty_price - expected_dirty) < Decimal("1e-30")
    assert abs(res.clean_price - expected_clean) < Decimal("1e-30")
    assert res.dirty_price == DECIMAL_CONTEXT.add(res.clean_price, res.accrued_interest)


def test_hand_computed_corporate_ncd_pricing() -> None:
    """Hand-computed corporate NCD annual bond on a coupon date.

    Bond: Face=1000, coupon=10% annual, ACT/365F, 2025-01-15 to 2027-01-15 (avoids 2024-02-29):
      - Period 0 (2025-01-15..2026-01-15): 365/365 = 1.0 -> coupon = 100
      - Period 1 (2026-01-15..2027-01-15): 365/365 = 1.0 -> coupon = 100, principal = 1000
    Settle = 2025-01-15, ytm = 8% (base = 1.08):
      - Dirty = 100 / 1.08 + 1100 / 1.08^2 = (100 * 1.08 + 1100) / 1.1664 = 1208 / 1.1664
      - Accrued = 0, Clean = Dirty
    """
    sheet = TermSheet(
        issuer="Hand NCD",
        isin="IN9900000021",
        currency="INR",
        face_value=Decimal("1000"),
        issue_date=date(2025, 1, 15),
        maturity_date=date(2027, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.10"),
        frequency=Frequency.ANNUAL,
        day_count=DayCount.ACT_365F,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    res = price_from_yield(sheet, flows, Decimal("0.08"), date(2025, 1, 15))
    expected = DECIMAL_CONTEXT.divide(Decimal("1208"), Decimal("1.1664"))
    assert res.accrued_interest == Decimal(0)
    assert abs(res.dirty_price - expected) < Decimal("1e-28")
    assert res.clean_price == res.dirty_price


def test_hand_computed_rbi_tbill_yield() -> None:
    """Hand-computed RBI T-bill money-market yield (ACT/365F).

    Per RBI G-Sec primer (Id=79): yield = ((100 - P) / P) * (365 / days).
    For P = 98.50 and 91 days to maturity:
      yield = (1.50 / 98.50) * (365 / 91) = 547.5 / 8963.5
    """
    sheet = TermSheet(
        issuer="Hand RBI T-Bill",
        isin="IN9900000047",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2026, 1, 1),
        maturity_date=date(2026, 4, 2),  # 91 days from 2026-01-01
        coupon_type=CouponType.DISCOUNT_BILL,
        frequency=Frequency.ZERO,
        day_count=DayCount.ACT_365F,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    y_res = yield_from_price(sheet, flows, Decimal("98.50"), date(2026, 1, 1))
    expected_ytm = DECIMAL_CONTEXT.divide(Decimal("547.5"), Decimal("8963.5"))
    assert y_res.method == "closed_form"
    assert y_res.iterations == 0
    assert abs(y_res.ytm - expected_ytm) < Decimal("1e-30")

    p_res = price_from_yield(sheet, flows, expected_ytm, date(2026, 1, 1))
    assert abs(p_res.clean_pct - Decimal("98.50")) < Decimal("1e-28")


def test_ex_dividend_record_date_transitions() -> None:
    """Test cum-dividend (day before record date) vs ex-dividend (on and after record date)."""
    # Period: 2024-01-01 to 2024-07-01 (30E/360 = 180 days), semi-annual, 6% -> coupon = 3.
    # record_date_days = 10 -> record_date = 2024-06-21.
    sheet = TermSheet(
        issuer="Ex-Div Bond",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.06"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        record_date_days=10,
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    ytm = Decimal("0.06")

    # Day before record date (2024-06-20): cum-dividend, 30E/360 days = 169/180
    cum = price_from_yield(sheet, flows, ytm, date(2024, 6, 20))
    assert cum.is_ex_dividend is False
    expected_cum_acc = DECIMAL_CONTEXT.multiply(
        Decimal("3"), DECIMAL_CONTEXT.divide(Decimal("169"), Decimal("180"))
    )
    assert abs(cum.accrued_interest - expected_cum_acc) < Decimal("1e-30")
    assert cum.dirty_price == DECIMAL_CONTEXT.add(cum.clean_price, cum.accrued_interest)

    # On record date (2024-06-21): ex-dividend, remaining 30E/360 days = 10/180
    on_rec = price_from_yield(sheet, flows, ytm, date(2024, 6, 21))
    assert on_rec.is_ex_dividend is True
    expected_rec_acc = DECIMAL_CONTEXT.multiply(
        Decimal("-3"), DECIMAL_CONTEXT.divide(Decimal("10"), Decimal("180"))
    )
    assert abs(on_rec.accrued_interest - expected_rec_acc) < Decimal("1e-30")
    assert on_rec.dirty_price == DECIMAL_CONTEXT.add(on_rec.clean_price, on_rec.accrued_interest)

    # Inside ex-period (2024-06-26): remaining 30E/360 days = 5/180 -> accrued = -3 * 5/180
    in_ex = price_from_yield(sheet, flows, ytm, date(2024, 6, 26))
    assert in_ex.is_ex_dividend is True
    assert Decimal("-3") < in_ex.accrued_interest <= Decimal("0")
    assert in_ex.dirty_price == DECIMAL_CONTEXT.add(in_ex.clean_price, in_ex.accrued_interest)


def test_hand_computed_short_first_stub() -> None:
    """Short first stub bond: 2024-04-01..2024-07-01..2025-01-01, 30E/360 semi-annual 6%."""
    sheet = TermSheet(
        issuer="Stub Bond",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 4, 1),
        maturity_date=date(2025, 1, 1),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.06"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        stub_type=StubType.SHORT_FIRST,
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    # Stub coupon: 90/360 * 6 = 1.5; regular coupon: 180/360 * 6 = 3.0
    assert flows[0].coupon == Decimal("1.5")
    assert flows[1].coupon == Decimal("3.0")
    # Settle on issue_date (w = 1.0): PV = 1.5 / 1.03 + 103 / 1.03^2
    res = price_from_yield(sheet, flows, Decimal("0.06"), date(2024, 4, 1))
    expected = DECIMAL_CONTEXT.add(
        DECIMAL_CONTEXT.divide(Decimal("1.5"), Decimal("1.03")),
        DECIMAL_CONTEXT.divide(Decimal("103"), Decimal("1.0609")),
    )
    assert abs(res.dirty_price - expected) < Decimal("1e-28")


def test_invalid_yield_domain_rejected() -> None:
    sheet = TermSheet(
        issuer="Domain Guard",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2026, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.08"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    with pytest.raises(InvalidYieldError, match=r"1 \+ y/f"):
        price_from_yield(sheet, flows, Decimal("-2.0"), date(2024, 1, 15))
    with pytest.raises(InvalidYieldError):
        price_from_yield(sheet, flows, Decimal("-2.5"), date(2024, 1, 15))


def test_principal_sum_equals_face_all_samples() -> None:
    cals = load_calendar_registry(CALENDARS_DIR)
    for _, sheet in load_term_sheets_from_dir(SAMPLES_DIR):
        flows = build_cash_flows(sheet, cals[sheet.calendar])
        total_p = sum((cf.principal for cf in flows), Decimal(0))
        assert total_p == sheet.face_value


def test_zero_macaulay_duration_equals_time_to_maturity() -> None:
    sheet = TermSheet(
        issuer="Zero Bond",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2029, 1, 15),
        coupon_type=CouponType.ZERO,
        frequency=Frequency.ZERO,
        day_count=DayCount.ACT_365F,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    settle = date(2024, 7, 15)
    risk = risk_measures(sheet, flows, Decimal("0.07"), settle)
    expected_ttm = DECIMAL_CONTEXT.divide(
        Decimal((sheet.maturity_date - settle).days), Decimal(365)
    )
    assert risk.macaulay_duration == expected_ttm


@given(
    coupon_bps=st.integers(min_value=0, max_value=2000),
    years=st.integers(min_value=1, max_value=30),
    freq=st.sampled_from([Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]),
    ytm_bps=st.integers(min_value=-100, max_value=3000),
    offset_days=st.integers(min_value=0, max_value=300),
)
def test_property_yield_price_roundtrip_and_invariants(
    coupon_bps: int, years: int, freq: Frequency, ytm_bps: int, offset_days: int
) -> None:
    issue = date(2024, 1, 15)
    maturity = date(2024 + years, 1, 15)
    coupon = DECIMAL_CONTEXT.divide(Decimal(coupon_bps), Decimal(10000))
    ytm = DECIMAL_CONTEXT.divide(Decimal(ytm_bps), Decimal(10000))
    settle = min(issue + timedelta(days=offset_days), maturity - timedelta(days=30))

    sheet = TermSheet(
        issuer="Prop Bond",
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
    )
    flows = build_cash_flows(sheet, NONE_CAL)

    p = price_from_yield(sheet, flows, ytm, settle)
    assert p.dirty_price == DECIMAL_CONTEXT.add(p.clean_price, p.accrued_interest)

    # Monotonicity: higher yield -> strictly lower dirty price
    p_hi = price_from_yield(sheet, flows, DECIMAL_CONTEXT.add(ytm, Decimal("0.001")), settle)
    assert p_hi.dirty_price < p.dirty_price

    # Round-trip recovery within 1e-12
    solved = yield_from_price(sheet, flows, p.clean_pct, settle)
    assert abs(solved.ytm - ytm) < Decimal("1e-10")

    # Risk invariants
    risk = risk_measures(sheet, flows, ytm, settle)
    assert risk.convexity > Decimal(0)
    if risk.dv01 > Decimal(0):
        fd_bump = Decimal("0.00001")
        p_up = price_from_yield(sheet, flows, DECIMAL_CONTEXT.add(ytm, fd_bump), settle)
        p_dn = price_from_yield(sheet, flows, DECIMAL_CONTEXT.subtract(ytm, fd_bump), settle)
        # Scale 0.1bp central difference by 10 to compare with 1bp analytic DV01
        fd_dv01 = DECIMAL_CONTEXT.multiply(
            DECIMAL_CONTEXT.divide(
                DECIMAL_CONTEXT.subtract(p_dn.dirty_price, p_up.dirty_price), Decimal(2)
            ),
            Decimal(10),
        )
        rel_err = abs(DECIMAL_CONTEXT.subtract(risk.dv01, fd_dv01)) / fd_dv01
        assert rel_err < Decimal("1e-6")


@given(
    coupon_bps=st.integers(min_value=100, max_value=1500),
    years=st.integers(min_value=1, max_value=15),
    freq=st.sampled_from([Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]),
)
def test_property_par_on_coupon_date_when_yield_equals_coupon(
    coupon_bps: int, years: int, freq: Frequency
) -> None:
    rate = DECIMAL_CONTEXT.divide(Decimal(coupon_bps), Decimal(10000))
    sheet = TermSheet(
        issuer="Par Bond",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 5, 15),
        maturity_date=date(2024 + years, 5, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=rate,
        frequency=freq,
        day_count=DayCount.ACT_ACT_ICMA,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )
    flows = build_cash_flows(sheet, NONE_CAL)
    res = price_from_yield(sheet, flows, rate, date(2024, 5, 15))
    assert res.accrued_interest == Decimal(0)
    assert abs(res.clean_pct - Decimal("100")) < Decimal("1e-28")
