"""Deterministic cash-flow builder for fixed, zero, step-up, amortising, and discount bonds."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from bondforge.conventions.calendars import BusinessCalendar
from bondforge.conventions.daycount import DayCountContext, get_day_count
from bondforge.io.schema import DECIMAL_CONTEXT, CouponType, TermSheet
from bondforge.schedule.generator import FREQUENCY_PER_YEAR, generate_schedule


@dataclass(frozen=True, slots=True)
class CashFlow:
    """Single scheduled cash flow with accrual and outstanding principal metadata."""

    pay_date: date
    accrual_start: date
    accrual_end: date
    coupon: Decimal
    principal: Decimal
    outstanding_before: Decimal
    unadjusted_start: date | None = None
    unadjusted_end: date | None = None
    ref_start: date | None = None
    ref_end: date | None = None
    ref_periods: tuple[tuple[date, date], ...] = ()
    is_stub: bool = False
    is_redemption: bool = False


def _coupon_rate_for_period(sheet: TermSheet, period_start: date) -> Decimal:
    if sheet.coupon_type in (CouponType.ZERO, CouponType.DISCOUNT_BILL):
        return Decimal(0)
    if sheet.coupon_type == CouponType.STEP_UP:
        active_rate = sheet.step_schedule[0].coupon_rate
        for entry in sheet.step_schedule:
            if entry.effective_date <= period_start:
                active_rate = entry.coupon_rate
            else:
                break
        return active_rate
    if sheet.coupon_rate is None:
        raise ValueError(f"coupon_rate is required for {sheet.coupon_type.value}")
    return sheet.coupon_rate


def build_cash_flows(
    sheet: TermSheet,
    calendar: BusinessCalendar,
    *,
    accrual_uses_adjusted: bool = False,
) -> tuple[CashFlow, ...]:
    """Build an immutable tuple of CashFlow objects from a validated TermSheet."""
    schedule = generate_schedule(
        sheet.issue_date,
        sheet.maturity_date,
        sheet.frequency,
        calendar=calendar,
        business_day_convention=sheet.business_day_convention,
        end_of_month=sheet.end_of_month,
        stub_type=sheet.stub_type,
        accrual_uses_adjusted=accrual_uses_adjusted,
    )

    dc_calc = get_day_count(sheet.day_count)
    freq_int = FREQUENCY_PER_YEAR[sheet.frequency]

    # Map scheduled principal redemptions onto periods.
    principal_by_idx: dict[int, Decimal] = {i: Decimal(0) for i in range(len(schedule.periods))}
    if sheet.redemption_schedule:
        for red in sheet.redemption_schedule:
            placed = False
            for idx, period in enumerate(schedule.periods):
                if period.unadjusted_end >= red.date:
                    principal_by_idx[idx] = DECIMAL_CONTEXT.add(principal_by_idx[idx], red.amount)
                    placed = True
                    break
            if not placed:
                last = len(schedule.periods) - 1
                principal_by_idx[last] = DECIMAL_CONTEXT.add(principal_by_idx[last], red.amount)
    else:
        principal_by_idx[len(schedule.periods) - 1] = sheet.face_value

    flows: list[CashFlow] = []
    outstanding = sheet.face_value
    for idx, period in enumerate(schedule.periods):
        rate = _coupon_rate_for_period(sheet, period.unadjusted_start)
        ctx = DayCountContext(
            ref_start=period.ref_start,
            ref_end=period.ref_end,
            frequency=freq_int if freq_int > 0 else None,
            is_termination=period.is_redemption,
            ref_periods=period.ref_periods,
        )
        yf = dc_calc.year_fraction(period.accrual_start, period.accrual_end, ctx)
        coupon_amt = (
            Decimal(0)
            if rate == Decimal(0)
            else DECIMAL_CONTEXT.multiply(
                DECIMAL_CONTEXT.multiply(outstanding, rate),
                yf,
            )
        )
        principal_amt = principal_by_idx[idx]
        flows.append(
            CashFlow(
                pay_date=period.payment_date,
                accrual_start=period.accrual_start,
                accrual_end=period.accrual_end,
                coupon=coupon_amt,
                principal=principal_amt,
                outstanding_before=outstanding,
                unadjusted_start=period.unadjusted_start,
                unadjusted_end=period.unadjusted_end,
                ref_start=period.ref_start,
                ref_end=period.ref_end,
                ref_periods=period.ref_periods,
                is_stub=period.is_stub,
                is_redemption=period.is_redemption,
            )
        )
        outstanding = DECIMAL_CONTEXT.subtract(outstanding, principal_amt)

    return tuple(flows)
