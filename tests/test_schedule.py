"""Unit and Hypothesis property tests for bond cash-flow schedule generation."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from bondforge.conventions.calendars import RuleCalendar, load_calendar_registry
from bondforge.conventions.daycount import DayCountContext, get_day_count
from bondforge.io.loader import load_term_sheets_from_dir
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    DayCount,
    Frequency,
    StubType,
)
from bondforge.schedule.generator import FREQUENCY_PER_YEAR, generate_schedule

CALENDARS_DIR = Path(__file__).resolve().parents[1] / "data" / "calendars"
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"


def test_sample_term_sheets_generate_valid_schedules() -> None:
    calendars = load_calendar_registry(CALENDARS_DIR)
    for _, sheet in load_term_sheets_from_dir(SAMPLES_DIR):
        cal = calendars[sheet.calendar]
        sched = generate_schedule(
            sheet.issue_date,
            sheet.maturity_date,
            sheet.frequency,
            calendar=cal,
            business_day_convention=sheet.business_day_convention,
            end_of_month=sheet.end_of_month,
            stub_type=sheet.stub_type,
        )
        assert sched.periods[0].unadjusted_start == sheet.issue_date
        assert sched.periods[-1].unadjusted_end == sheet.maturity_date
        assert sched.periods[-1].is_redemption is True


def test_sebi_corp_unadjusted_coupon_accrual_unaffected_by_holiday() -> None:
    """Moving a coupon payment date on a holiday does not change the unadjusted coupon accrual."""
    cal = RuleCalendar(
        name="IN_TEST",
        valid_from=date(2024, 1, 1),
        valid_to=date(2027, 12, 31),
        holidays=frozenset({date(2025, 8, 15)}),
    )
    sched = generate_schedule(
        date(2024, 8, 15),
        date(2026, 8, 15),
        Frequency.ANNUAL,
        calendar=cal,
        business_day_convention=BusinessDayConvention.SEBI_CORP,
    )
    # Period 0 ends 2025-08-15 (holiday -> Following moves to 2025-08-18 after weekend)
    p0 = sched.periods[0]
    assert p0.unadjusted_end == date(2025, 8, 15)
    assert p0.payment_date == date(2025, 8, 18)
    assert p0.accrual_start == date(2024, 8, 15)
    assert p0.accrual_end == date(2025, 8, 15)

    # Accrual fraction uses unadjusted dates -> exactly 365/365 = 1
    yf = get_day_count(DayCount.ACT_ACT_IN_CORP).year_fraction(p0.accrual_start, p0.accrual_end)
    assert yf == Decimal(1)

    # Period 1 ends 2026-08-15 (Saturday -> redemption moves Preceding to Friday 2026-08-14)
    p1 = sched.periods[1]
    assert p1.is_redemption is True
    assert p1.unadjusted_end == date(2026, 8, 15)
    assert p1.payment_date == date(2026, 8, 14)


def test_icma_regular_period_exact_one_over_frequency() -> None:
    cal = load_calendar_registry(CALENDARS_DIR)["US_NYSE"]
    for freq in (Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY):
        sched = generate_schedule(
            date(2024, 5, 15),
            date(2026, 5, 15),
            freq,
            calendar=cal,
            business_day_convention=BusinessDayConvention.FOLLOWING,
        )
        f_int = FREQUENCY_PER_YEAR[freq]
        expected = DECIMAL_CONTEXT.divide(Decimal(1), Decimal(f_int))
        calc = get_day_count(DayCount.ACT_ACT_ICMA)
        for period in sched.periods:
            ctx = DayCountContext(
                ref_start=period.ref_start,
                ref_end=period.ref_end,
                frequency=f_int,
                ref_periods=period.ref_periods,
            )
            assert calc.year_fraction(period.accrual_start, period.accrual_end, ctx) == expected


@given(
    issue=st.dates(min_value=date(2022, 1, 1), max_value=date(2030, 12, 31)),
    span_days=st.integers(min_value=400, max_value=3000),
    freq=st.sampled_from(
        [
            Frequency.ANNUAL,
            Frequency.SEMI_ANNUAL,
            Frequency.QUARTERLY,
            Frequency.MONTHLY,
            Frequency.ZERO,
        ]
    ),
    stub=st.sampled_from(
        [StubType.SHORT_FIRST, StubType.LONG_FIRST, StubType.SHORT_LAST, StubType.LONG_LAST]
    ),
    eom=st.booleans(),
    conv=st.sampled_from(
        [
            BusinessDayConvention.UNADJUSTED,
            BusinessDayConvention.FOLLOWING,
            BusinessDayConvention.MODIFIED_FOLLOWING,
            BusinessDayConvention.PRECEDING,
            BusinessDayConvention.SEBI_CORP,
        ]
    ),
)
def test_property_schedule_invariants(
    issue: date,
    span_days: int,
    freq: Frequency,
    stub: StubType,
    eom: bool,
    conv: BusinessDayConvention,
) -> None:
    maturity = issue + timedelta(days=span_days)
    cal = RuleCalendar(
        name="PROP",
        valid_from=date(2020, 1, 1),
        valid_to=date(2042, 12, 31),
        holidays=frozenset({date(2025, 1, 1), date(2026, 12, 25)}),
    )
    sched = generate_schedule(
        issue,
        maturity,
        freq,
        calendar=cal,
        business_day_convention=conv,
        end_of_month=eom,
        stub_type=stub,
    )
    assert len(sched.periods) >= 1
    assert sched.periods[0].unadjusted_start == issue
    assert sched.periods[-1].unadjusted_end == maturity
    assert sched.periods[-1].is_redemption is True

    seen_ends: set[date] = set()
    for i, period in enumerate(sched.periods):
        assert period.unadjusted_end > period.unadjusted_start
        assert period.unadjusted_end not in seen_ends
        seen_ends.add(period.unadjusted_end)
        if i > 0:
            assert period.unadjusted_start == sched.periods[i - 1].unadjusted_end
        if conv != BusinessDayConvention.UNADJUSTED:
            assert cal.is_business_day(period.payment_date)
