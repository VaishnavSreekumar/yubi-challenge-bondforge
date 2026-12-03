"""Tests for day-count conventions, ISDA 30/360 edge cases, calendars, and business-day rules."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondforge.conventions.calendars import (
    CalendarCoverageError,
    RuleCalendar,
    get_adjuster,
    join_calendars,
    load_calendar_registry,
    load_calendar_yaml,
)
from bondforge.conventions.daycount import DayCountContext, get_day_count
from bondforge.io.schema import DECIMAL_CONTEXT, BusinessDayConvention, DayCount

CALENDARS_DIR = Path(__file__).resolve().parents[1] / "data" / "calendars"


# Hand-computed 30/360-family edge-case table from ISDA 2006 Definitions Section 4.16.
# Format: (convention, start, end, is_termination, expected_days, isda_clause)
ISDA_30_360_CASES: list[tuple[DayCount, date, date, bool, int, str]] = [
    # --- 30/360 Bond Basis: ISDA 2006 Section 4.16(f) ---
    (
        DayCount.THIRTY_360,
        date(2024, 1, 31),
        date(2024, 3, 31),
        False,
        60,
        "4.16(f) d1=31->30, d2=31->30",
    ),
    (
        DayCount.THIRTY_360,
        date(2024, 1, 30),
        date(2024, 3, 31),
        False,
        60,
        "4.16(f) d1=30, d2=31->30",
    ),
    (
        DayCount.THIRTY_360,
        date(2024, 1, 29),
        date(2024, 3, 31),
        False,
        62,
        "4.16(f) d1=29<30 so d2=31 stays 31",
    ),
    (
        DayCount.THIRTY_360,
        date(2024, 2, 29),
        date(2024, 3, 31),
        False,
        32,
        "4.16(f) d1=29<30 so d2=31 stays 31",
    ),
    (
        DayCount.THIRTY_360,
        date(2023, 2, 28),
        date(2023, 3, 31),
        False,
        33,
        "4.16(f) d1=28<30 so d2=31 stays 31",
    ),
    (DayCount.THIRTY_360, date(2024, 2, 28), date(2024, 2, 29), False, 1, "4.16(f) intra-Feb leap"),
    (
        DayCount.THIRTY_360,
        date(2024, 1, 31),
        date(2024, 2, 29),
        False,
        29,
        "4.16(f) d1=31->30, Feb-29 unchanged",
    ),
    (
        DayCount.THIRTY_360,
        date(2023, 1, 31),
        date(2023, 2, 28),
        False,
        28,
        "4.16(f) d1=31->30, Feb-28 unchanged",
    ),
    (
        DayCount.THIRTY_360,
        date(2024, 5, 31),
        date(2024, 11, 30),
        False,
        180,
        "4.16(f) d1=31->30, d2=30",
    ),
    (
        DayCount.THIRTY_360,
        date(2024, 5, 30),
        date(2024, 5, 31),
        False,
        0,
        "4.16(f) d1=30, d2=31->30 same month",
    ),
    # --- 30E/360 Eurobond Basis: ISDA 2006 Section 4.16(g) ---
    (
        DayCount.THIRTY_E_360,
        date(2024, 1, 29),
        date(2024, 3, 31),
        False,
        61,
        "4.16(g) d1=29, d2=31->30 unconditionally",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 1, 31),
        date(2024, 3, 31),
        False,
        60,
        "4.16(g) d1=31->30, d2=31->30",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 2, 29),
        date(2024, 3, 31),
        False,
        31,
        "4.16(g) d1=29, d2=31->30",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2023, 2, 28),
        date(2023, 3, 31),
        False,
        32,
        "4.16(g) d1=28, d2=31->30",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 1, 31),
        date(2024, 2, 29),
        False,
        29,
        "4.16(g) d1=31->30, Feb-29 unchanged",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2023, 1, 31),
        date(2023, 2, 28),
        False,
        28,
        "4.16(g) d1=31->30, Feb-28 unchanged",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 4, 30),
        date(2024, 5, 31),
        False,
        30,
        "4.16(g) d1=30, d2=31->30",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 5, 30),
        date(2024, 5, 31),
        False,
        0,
        "4.16(g) d1=30, d2=31->30 same month",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 2, 15),
        date(2024, 3, 31),
        False,
        45,
        "4.16(g) mid-month to 31st",
    ),
    (
        DayCount.THIRTY_E_360,
        date(2024, 10, 31),
        date(2025, 4, 30),
        False,
        180,
        "4.16(g) cross-year 31st->30",
    ),
    # --- 30E/360 ISDA: ISDA 2006 Section 4.16(h) ---
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 2, 29),
        date(2024, 3, 31),
        False,
        30,
        "4.16(h) Feb-29 EOM->30, Mar-31 EOM->30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2023, 2, 28),
        date(2023, 3, 31),
        False,
        30,
        "4.16(h) Feb-28 EOM->30, Mar-31 EOM->30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 1, 31),
        date(2024, 2, 29),
        False,
        30,
        "4.16(h) non-termination Feb-29 EOM->30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 1, 31),
        date(2024, 2, 29),
        True,
        29,
        "4.16(h) termination Feb-29 NOT changed to 30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2023, 1, 31),
        date(2023, 2, 28),
        False,
        30,
        "4.16(h) non-termination Feb-28 EOM->30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2023, 1, 31),
        date(2023, 2, 28),
        True,
        28,
        "4.16(h) termination Feb-28 NOT changed to 30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 2, 28),
        date(2024, 3, 31),
        False,
        32,
        "4.16(h) Feb-28 in leap year is NOT EOM",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2023, 2, 28),
        date(2023, 3, 31),
        True,
        30,
        "4.16(h) termination in Mar still sets d2=30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 2, 29),
        date(2025, 2, 28),
        False,
        360,
        "4.16(h) non-termination Feb->Feb EOM->30",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 2, 29),
        date(2025, 2, 28),
        True,
        358,
        "4.16(h) termination Feb-28 stays 28",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 1, 15),
        date(2024, 2, 29),
        False,
        45,
        "4.16(h) non-termination mid-Jan to Feb-29",
    ),
    (
        DayCount.THIRTY_E_360_ISDA,
        date(2024, 1, 15),
        date(2024, 2, 29),
        True,
        44,
        "4.16(h) termination mid-Jan to Feb-29",
    ),
]


@pytest.mark.parametrize(
    ("convention", "start", "end", "is_term", "expected_days", "clause"),
    ISDA_30_360_CASES,
)
def test_isda_30_360_family_table(
    convention: DayCount,
    start: date,
    end: date,
    is_term: bool,
    expected_days: int,
    clause: str,
) -> None:
    calc = get_day_count(convention)
    ctx = DayCountContext(is_termination=is_term)
    expected = DECIMAL_CONTEXT.divide(Decimal(expected_days), Decimal(360))
    actual = calc.year_fraction(start, end, ctx)
    assert actual == expected, f"Failed {clause}: got {actual}, expected {expected}"


def test_gsec_30e_360_accrued_31_and_feb_end() -> None:
    """Indian G-Sec 30E/360 accrued fraction across a 31st-of-month and Feb-end boundary."""
    calc = get_day_count(DayCount.THIRTY_E_360)
    # 2024-01-31 -> 2024-02-29: d1=31->30, d2=29 => 30*(2-1) + (29-30) = 29 days
    assert calc.year_fraction(date(2024, 1, 31), date(2024, 2, 29)) == DECIMAL_CONTEXT.divide(
        Decimal(29), Decimal(360)
    )
    # 2024-01-29 -> 2024-03-31: d1=29, d2=31->30 => 30*(3-1) + (30-29) = 61 days
    assert calc.year_fraction(date(2024, 1, 29), date(2024, 3, 31)) == DECIMAL_CONTEXT.divide(
        Decimal(61), Decimal(360)
    )


def test_act_act_icma_regular_and_notional_stubs() -> None:
    calc = get_day_count(DayCount.ACT_ACT_ICMA)
    # Regular semi-annual period equals 1/2 exactly
    ctx_reg = DayCountContext(ref_start=date(2024, 5, 15), ref_end=date(2024, 11, 15), frequency=2)
    assert calc.year_fraction(date(2024, 5, 15), date(2024, 11, 15), ctx_reg) == Decimal("0.5")

    # Short first stub: issue 2024-07-01, first coupon 2024-11-15,
    # notional ref 2024-05-15..2024-11-15.
    # Actual days = 137, notional ref days = 184, freq = 2 => 137 / (2 * 184) = 137 / 368
    ctx_short = DayCountContext(
        ref_start=date(2024, 5, 15), ref_end=date(2024, 11, 15), frequency=2
    )
    expected_short = DECIMAL_CONTEXT.divide(Decimal(137), Decimal(368))
    assert calc.year_fraction(date(2024, 7, 1), date(2024, 11, 15), ctx_short) == expected_short

    # Long first stub: issue 2024-04-01, first coupon 2024-11-15, notional periods:
    #   [2023-11-15, 2024-05-15] (182 days), overlap [2024-04-01, 2024-05-15] = 44 days
    #   [2024-05-15, 2024-11-15] (184 days), overlap [2024-05-15, 2024-11-15] = 184 days
    #   yf = 44 / (2 * 182) + 184 / (2 * 184) = 44/364 + 0.5
    ctx_long = DayCountContext(
        frequency=2,
        ref_periods=(
            (date(2023, 11, 15), date(2024, 5, 15)),
            (date(2024, 5, 15), date(2024, 11, 15)),
        ),
    )
    expected_long = DECIMAL_CONTEXT.add(
        DECIMAL_CONTEXT.divide(Decimal(44), Decimal(364)),
        Decimal("0.5"),
    )
    assert calc.year_fraction(date(2024, 4, 1), date(2024, 11, 15), ctx_long) == expected_long


def test_act_act_in_corp_feb29_and_non_additivity() -> None:
    """Demonstrate ACT/ACT_IN_CORP leap denominator and concrete non-additivity across Feb 29."""
    calc = get_day_count(DayCount.ACT_ACT_IN_CORP)

    a = date(2024, 1, 1)
    b = date(2024, 2, 28)
    c = date(2024, 3, 15)

    # [2024-01-01, 2024-02-28] does NOT include Feb 29 -> /365
    yf_ab = calc.year_fraction(a, b)
    assert yf_ab == DECIMAL_CONTEXT.divide(Decimal(58), Decimal(365))

    # [2024-02-28, 2024-03-15] includes Feb 29 -> /366
    yf_bc = calc.year_fraction(b, c)
    assert yf_bc == DECIMAL_CONTEXT.divide(Decimal(16), Decimal(366))

    # [2024-01-01, 2024-03-15] includes Feb 29 -> /366
    yf_ac = calc.year_fraction(a, c)
    assert yf_ac == DECIMAL_CONTEXT.divide(Decimal(74), Decimal(366))

    # Non-additive across Feb 29: 58/365 + 16/366 != 74/366
    assert DECIMAL_CONTEXT.add(yf_ab, yf_bc) != yf_ac


def test_calendar_loaded_from_file_affects_adjustment(tmp_path: Path) -> None:
    """Changing the calendar YAML file changes the adjusted date (proves nothing is hardcoded)."""
    cal_a_path = tmp_path / "CAL_A.yaml"
    cal_b_path = tmp_path / "CAL_B.yaml"

    cal_a_path.write_text(
        'name: CAL_A\nvalid_from: "2024-01-01"\nvalid_to: "2025-12-31"\nholidays: []\n',
        encoding="utf-8",
    )
    cal_b_path.write_text(
        'name: CAL_B\nvalid_from: "2024-01-01"\nvalid_to: "2025-12-31"\n'
        'holidays:\n  - "2024-06-12"\n',
        encoding="utf-8",
    )

    cal_a = load_calendar_yaml(cal_a_path)
    cal_b = load_calendar_yaml(cal_b_path)
    adj = get_adjuster(BusinessDayConvention.FOLLOWING)

    target = date(2024, 6, 12)  # Wednesday
    assert adj.adjust(target, cal_a) == date(2024, 6, 12)
    assert adj.adjust(target, cal_b) == date(2024, 6, 13)


def test_calendar_coverage_error() -> None:
    registry = load_calendar_registry(CALENDARS_DIR)
    in_cal = registry["IN_MUMBAI"]
    with pytest.raises(CalendarCoverageError, match="outside calendar 'IN_MUMBAI' coverage"):
        in_cal.is_business_day(date(2055, 1, 15))
    with pytest.raises(CalendarCoverageError):
        get_adjuster(BusinessDayConvention.FOLLOWING).adjust(date(2010, 1, 1), in_cal)


def test_joint_calendar_union() -> None:
    registry = load_calendar_registry(CALENDARS_DIR)
    joint = join_calendars([registry["IN_MUMBAI"], registry["US_NYSE"]])
    # 2024-07-04 is US Independence Day (open in Mumbai, closed in NY)
    assert registry["IN_MUMBAI"].is_business_day(date(2024, 7, 4)) is True
    assert registry["US_NYSE"].is_business_day(date(2024, 7, 4)) is False
    assert joint.is_business_day(date(2024, 7, 4)) is False


def test_sebi_corp_following_coupons_preceding_redemption() -> None:
    registry = load_calendar_registry(CALENDARS_DIR)
    cal = registry["IN_MUMBAI"]
    adj = get_adjuster(BusinessDayConvention.SEBI_CORP)
    # 2024-08-15 is Thursday (Independence Day holiday in IN_MUMBAI)
    holiday = date(2024, 8, 15)
    assert adj.adjust(holiday, cal, is_redemption=False) == date(2024, 8, 16)
    assert adj.adjust(holiday, cal, is_redemption=True) == date(2024, 8, 14)


@given(
    convention=st.sampled_from(
        [
            DayCount.ACT_360,
            DayCount.ACT_365F,
            DayCount.ACT_364,
            DayCount.ACT_ACT_ISDA,
            DayCount.THIRTY_360,
            DayCount.THIRTY_E_360,
            DayCount.THIRTY_E_360_ISDA,
            DayCount.ACT_ACT_IN_CORP,
        ]
    ),
    d1=st.dates(min_value=date(2000, 1, 1), max_value=date(2040, 12, 31)),
    delta_days=st.integers(min_value=0, max_value=3650),
)
def test_property_day_count_non_negative_and_zero_for_identical_dates(
    convention: DayCount, d1: date, delta_days: int
) -> None:
    calc = get_day_count(convention)
    assert calc.year_fraction(d1, d1) == Decimal(0)
    d2 = d1 + timedelta(days=delta_days)
    assert calc.year_fraction(d1, d2) >= Decimal(0)


@given(
    convention=st.sampled_from(
        [DayCount.ACT_360, DayCount.ACT_365F, DayCount.ACT_364, DayCount.ACT_ACT_ISDA]
    ),
    a=st.dates(min_value=date(2000, 1, 1), max_value=date(2035, 12, 31)),
    ab=st.integers(min_value=0, max_value=1500),
    bc=st.integers(min_value=0, max_value=1500),
)
def test_property_additive_act_conventions(convention: DayCount, a: date, ab: int, bc: int) -> None:
    calc = get_day_count(convention)
    b = a + timedelta(days=ab)
    c = b + timedelta(days=bc)
    lhs = DECIMAL_CONTEXT.add(calc.year_fraction(a, b), calc.year_fraction(b, c))
    rhs = calc.year_fraction(a, c)
    assert abs(lhs - rhs) <= Decimal("1e-32")


@given(
    d=st.dates(min_value=date(2020, 2, 1), max_value=date(2040, 11, 30)),
    conv=st.sampled_from(
        [
            BusinessDayConvention.FOLLOWING,
            BusinessDayConvention.MODIFIED_FOLLOWING,
            BusinessDayConvention.PRECEDING,
            BusinessDayConvention.MODIFIED_PRECEDING,
        ]
    ),
)
def test_property_adjusted_date_is_business_day_and_month_bounds(
    d: date, conv: BusinessDayConvention
) -> None:
    cal = RuleCalendar(
        name="TEST",
        valid_from=date(2020, 1, 1),
        valid_to=date(2040, 12, 31),
        holidays=frozenset({date(2024, 8, 15), date(2025, 1, 1), date(2026, 12, 25)}),
    )
    adjusted = get_adjuster(conv).adjust(d, cal)
    assert cal.is_business_day(adjusted)
    if conv in (BusinessDayConvention.MODIFIED_FOLLOWING, BusinessDayConvention.MODIFIED_PRECEDING):
        assert adjusted.month == d.month
