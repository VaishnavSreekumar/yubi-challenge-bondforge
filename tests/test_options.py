"""Unit and Hypothesis invariant tests for callable YTW and puttable optimal-put yields."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from bondforge.conventions.calendars import RuleCalendar
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    OptionEntry,
    TermSheet,
)
from bondforge.pricing.options import yield_to_put, yield_to_worst

NONE_CAL = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))


def test_callable_ytw_leq_ytm_and_schedule() -> None:
    # High-coupon bond trading at a premium -> call is exercised, YTW < YTM
    sheet = TermSheet(
        issuer="Callable Corp",
        isin="IN9900000021",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2030, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.09"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        call_schedule=[
            OptionEntry(date=date(2026, 1, 15), price=Decimal("102")),
            OptionEntry(date=date(2028, 1, 15), price=Decimal("101")),
        ],
    )
    res = yield_to_worst(sheet, NONE_CAL, Decimal("108"), date(2024, 1, 15))
    assert res.ytw <= res.ytm_to_maturity
    assert res.worst_type == "call"
    assert res.worst_date == date(2026, 1, 15)
    assert res.schedule_to_worst[-1].pay_date == date(2026, 1, 15)
    assert res.schedule_to_worst[-1].principal == Decimal("102")


def test_puttable_optimal_geq_ytm() -> None:
    # Discount bond with par put -> investor puts early, optimal_put_yield > YTM
    sheet = TermSheet(
        issuer="Puttable Corp",
        isin="IN9900000021",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2030, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.05"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        put_schedule=[
            OptionEntry(date=date(2026, 1, 15), price=Decimal("100")),
            OptionEntry(date=date(2028, 1, 15), price=Decimal("100")),
        ],
    )
    res = yield_to_put(sheet, NONE_CAL, Decimal("92"), date(2024, 1, 15))
    assert res.optimal_put_yield >= res.ytm_to_maturity
    assert res.optimal_date == date(2026, 1, 15)


@given(
    clean_pct_bps=st.integers(min_value=8000, max_value=12500),
    call_price=st.integers(min_value=98, max_value=105),
)
def test_property_callable_ytw_and_puttable_ytp_invariants(
    clean_pct_bps: int, call_price: int
) -> None:
    clean_pct = DECIMAL_CONTEXT.divide(Decimal(clean_pct_bps), Decimal(100))
    opt = [
        OptionEntry(date=date(2026, 1, 15), price=Decimal(call_price)),
        OptionEntry(date=date(2028, 1, 15), price=Decimal("100")),
    ]
    callable_sheet = TermSheet(
        issuer="Prop Call",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 1, 15),
        maturity_date=date(2030, 1, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.08"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        call_schedule=opt,
    )
    ytw_res = yield_to_worst(callable_sheet, NONE_CAL, clean_pct, date(2024, 1, 15))
    assert ytw_res.ytw <= ytw_res.ytm_to_maturity

    puttable_sheet = callable_sheet.model_copy(update={"call_schedule": [], "put_schedule": opt})
    ytp_res = yield_to_put(puttable_sheet, NONE_CAL, clean_pct, date(2024, 1, 15))
    assert ytp_res.optimal_put_yield >= ytp_res.ytm_to_maturity
