"""Deterministic coupon and redemption schedule generator."""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from bondforge.conventions.calendars import BusinessCalendar, get_adjuster
from bondforge.io.schema import BusinessDayConvention, Frequency, StubType

FREQUENCY_PER_YEAR: dict[Frequency, int] = {
    Frequency.ZERO: 0,
    Frequency.ANNUAL: 1,
    Frequency.SEMI_ANNUAL: 2,
    Frequency.QUARTERLY: 4,
    Frequency.MONTHLY: 12,
}


@dataclass(frozen=True, slots=True)
class SchedulePeriod:
    """Single accrual/payment period in a bond schedule."""

    period_index: int
    unadjusted_start: date
    unadjusted_end: date
    adjusted_start: date
    adjusted_end: date
    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    ref_periods: tuple[tuple[date, date], ...]
    is_stub: bool
    is_redemption: bool


@dataclass(frozen=True, slots=True)
class BondSchedule:
    """Complete ordered cash-flow schedule for a bond."""

    issue_date: date
    maturity_date: date
    frequency: Frequency
    periods: tuple[SchedulePeriod, ...]


def _is_eom(d: date) -> bool:
    return d.day == monthrange(d.year, d.month)[1]


def _add_months(anchor: date, months: int, *, end_of_month: bool) -> date:
    total_months = anchor.year * 12 + (anchor.month - 1) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    last_day = monthrange(year, month)[1]
    day = last_day if (end_of_month and _is_eom(anchor)) else min(anchor.day, last_day)
    return date(year, month, day)


def _build_backward_boundaries(
    issue_date: date,
    maturity_date: date,
    step_months: int,
    stub_type: StubType,
    *,
    end_of_month: bool,
) -> list[tuple[date, date, tuple[tuple[date, date], ...], bool]]:
    """Return list of (start, end, ref_periods, is_stub) moving backward from maturity."""
    raw_boundaries: list[date] = [maturity_date]
    k = 1
    while True:
        prev_d = _add_months(maturity_date, -k * step_months, end_of_month=end_of_month)
        raw_boundaries.append(prev_d)
        if prev_d <= issue_date:
            break
        k += 1

    raw_boundaries.reverse()
    # raw_boundaries[0] <= issue_date < raw_boundaries[1] <= ... <= maturity_date
    notional_first = raw_boundaries[0]
    aligned = notional_first == issue_date

    if not aligned and stub_type == StubType.NONE:
        raise ValueError(
            f"issue_date ({issue_date}) does not align with backward schedule from "
            f"maturity_date ({maturity_date}) for stub_type='none'"
        )

    periods: list[tuple[date, date, tuple[tuple[date, date], ...], bool]] = []
    if aligned:
        for i in range(len(raw_boundaries) - 1):
            s, e = raw_boundaries[i], raw_boundaries[i + 1]
            periods.append((s, e, ((s, e),), False))
        return periods

    # Unaligned: notional_first < issue_date < raw_boundaries[1]
    if stub_type == StubType.LONG_FIRST and len(raw_boundaries) >= 3:
        second_boundary = raw_boundaries[2]
        first_boundary = raw_boundaries[1]
        refs = ((notional_first, first_boundary), (first_boundary, second_boundary))
        periods.append((issue_date, second_boundary, refs, True))
        start_idx = 2
    else:
        first_boundary = raw_boundaries[1]
        periods.append((issue_date, first_boundary, ((notional_first, first_boundary),), True))
        start_idx = 1

    for i in range(start_idx, len(raw_boundaries) - 1):
        s, e = raw_boundaries[i], raw_boundaries[i + 1]
        periods.append((s, e, ((s, e),), False))
    return periods


def _build_forward_boundaries(
    issue_date: date,
    maturity_date: date,
    step_months: int,
    stub_type: StubType,
    *,
    end_of_month: bool,
) -> list[tuple[date, date, tuple[tuple[date, date], ...], bool]]:
    """Return list of (start, end, ref_periods, is_stub) moving forward from issue."""
    raw_boundaries: list[date] = [issue_date]
    k = 1
    while True:
        next_d = _add_months(issue_date, k * step_months, end_of_month=end_of_month)
        raw_boundaries.append(next_d)
        if next_d >= maturity_date:
            break
        k += 1

    notional_last = raw_boundaries[-1]
    aligned = notional_last == maturity_date

    if aligned:
        return [
            (
                raw_boundaries[i],
                raw_boundaries[i + 1],
                ((raw_boundaries[i], raw_boundaries[i + 1]),),
                False,
            )
            for i in range(len(raw_boundaries) - 1)
        ]

    periods: list[tuple[date, date, tuple[tuple[date, date], ...], bool]] = []
    if stub_type == StubType.LONG_LAST and len(raw_boundaries) >= 3:
        end_regular_idx = len(raw_boundaries) - 3
        for i in range(end_regular_idx):
            s, e = raw_boundaries[i], raw_boundaries[i + 1]
            periods.append((s, e, ((s, e),), False))
        prev_b = raw_boundaries[-3]
        mid_b = raw_boundaries[-2]
        refs = ((prev_b, mid_b), (mid_b, notional_last))
        periods.append((prev_b, maturity_date, refs, True))
    else:
        end_regular_idx = len(raw_boundaries) - 2
        for i in range(end_regular_idx):
            s, e = raw_boundaries[i], raw_boundaries[i + 1]
            periods.append((s, e, ((s, e),), False))
        prev_b = raw_boundaries[-2]
        periods.append((prev_b, maturity_date, ((prev_b, notional_last),), True))

    return periods


def generate_schedule(
    issue_date: date,
    maturity_date: date,
    frequency: Frequency,
    *,
    calendar: BusinessCalendar,
    business_day_convention: BusinessDayConvention = BusinessDayConvention.UNADJUSTED,
    end_of_month: bool = False,
    stub_type: StubType = StubType.NONE,
    accrual_uses_adjusted: bool = False,
) -> BondSchedule:
    """Generate a deterministic bond accrual and payment schedule."""
    if maturity_date <= issue_date:
        raise ValueError(
            f"maturity_date ({maturity_date}) must be strictly after issue_date ({issue_date})"
        )

    adjuster = get_adjuster(business_day_convention)
    freq_per_year = FREQUENCY_PER_YEAR[frequency]

    if freq_per_year == 0:
        adj_start = adjuster.adjust(issue_date, calendar, is_redemption=False)
        adj_end = adjuster.adjust(maturity_date, calendar, is_redemption=True)
        acc_start = adj_start if accrual_uses_adjusted else issue_date
        acc_end = adj_end if accrual_uses_adjusted else maturity_date
        period = SchedulePeriod(
            period_index=0,
            unadjusted_start=issue_date,
            unadjusted_end=maturity_date,
            adjusted_start=adj_start,
            adjusted_end=adj_end,
            accrual_start=acc_start,
            accrual_end=acc_end,
            payment_date=adj_end,
            ref_start=issue_date,
            ref_end=maturity_date,
            ref_periods=((issue_date, maturity_date),),
            is_stub=False,
            is_redemption=True,
        )
        return BondSchedule(
            issue_date=issue_date,
            maturity_date=maturity_date,
            frequency=frequency,
            periods=(period,),
        )

    step_months = 12 // freq_per_year
    if stub_type in (StubType.SHORT_LAST, StubType.LONG_LAST):
        raw_periods = _build_forward_boundaries(
            issue_date, maturity_date, step_months, stub_type, end_of_month=end_of_month
        )
    else:
        raw_periods = _build_backward_boundaries(
            issue_date, maturity_date, step_months, stub_type, end_of_month=end_of_month
        )

    schedule_periods: list[SchedulePeriod] = []
    last_idx = len(raw_periods) - 1
    for idx, (u_start, u_end, ref_periods, is_stub) in enumerate(raw_periods):
        is_redemption = idx == last_idx
        adj_start = adjuster.adjust(u_start, calendar, is_redemption=False)
        adj_end = adjuster.adjust(u_end, calendar, is_redemption=is_redemption)
        acc_start = adj_start if accrual_uses_adjusted else u_start
        acc_end = adj_end if accrual_uses_adjusted else u_end
        schedule_periods.append(
            SchedulePeriod(
                period_index=idx,
                unadjusted_start=u_start,
                unadjusted_end=u_end,
                adjusted_start=adj_start,
                adjusted_end=adj_end,
                accrual_start=acc_start,
                accrual_end=acc_end,
                payment_date=adj_end,
                ref_start=ref_periods[0][0],
                ref_end=ref_periods[-1][1],
                ref_periods=ref_periods,
                is_stub=is_stub,
                is_redemption=is_redemption,
            )
        )

    return BondSchedule(
        issue_date=issue_date,
        maturity_date=maturity_date,
        frequency=frequency,
        periods=tuple(schedule_periods),
    )
