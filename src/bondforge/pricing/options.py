"""Deterministic yield-to-call, yield-to-worst, and puttable-bond yield analysis."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from bondforge.conventions.calendars import BusinessCalendar
from bondforge.conventions.daycount import DayCountContext, get_day_count
from bondforge.instruments.cashflows import CashFlow, build_cash_flows
from bondforge.io.schema import DECIMAL_CONTEXT, OptionEntry, TermSheet
from bondforge.pricing.engine import PricingInputError, yield_from_price
from bondforge.schedule.generator import FREQUENCY_PER_YEAR


@dataclass(frozen=True, slots=True)
class ExerciseYield:
    """Yield solved assuming exercise on a single call or put date."""

    exercise_date: date
    exercise_price_pct: Decimal
    ytm: Decimal
    iterations: int
    schedule: tuple[CashFlow, ...]


@dataclass(frozen=True, slots=True)
class YieldToWorstResult:
    """Deterministic yield-to-worst analysis for a callable (or option-free) bond."""

    ytm_to_maturity: Decimal
    ytw: Decimal
    worst_date: date
    worst_type: str
    schedule_to_worst: tuple[CashFlow, ...]
    call_yields: tuple[ExerciseYield, ...]


@dataclass(frozen=True, slots=True)
class PuttableYieldResult:
    """Deterministic investor-optimal put yield analysis for a puttable bond."""

    ytm_to_maturity: Decimal
    optimal_put_yield: Decimal
    optimal_date: date
    schedule_to_optimal: tuple[CashFlow, ...]
    put_yields: tuple[ExerciseYield, ...]


def _truncate_flows_to_exercise(
    sheet: TermSheet,
    base_flows: Sequence[CashFlow],
    entry: OptionEntry,
) -> tuple[TermSheet, tuple[CashFlow, ...]]:
    """Truncate cash flows at unadjusted exercise date with redemption at entry.price (%)."""
    ex_date = entry.date
    redemption_amt = DECIMAL_CONTEXT.divide(
        DECIMAL_CONTEXT.multiply(sheet.face_value, entry.price), Decimal(100)
    )
    dc_calc = get_day_count(sheet.day_count)
    freq_int = FREQUENCY_PER_YEAR[sheet.frequency]

    truncated: list[CashFlow] = []
    for cf in base_flows:
        u_start = cf.unadjusted_start or cf.accrual_start
        u_end = cf.unadjusted_end or cf.accrual_end
        if u_end < ex_date:
            truncated.append(cf)
        elif u_end == ex_date:
            truncated.append(
                CashFlow(
                    pay_date=ex_date,
                    accrual_start=cf.accrual_start,
                    accrual_end=cf.accrual_end,
                    coupon=cf.coupon,
                    principal=redemption_amt,
                    outstanding_before=cf.outstanding_before,
                    unadjusted_start=u_start,
                    unadjusted_end=ex_date,
                    ref_start=cf.ref_start,
                    ref_end=cf.ref_end,
                    ref_periods=cf.ref_periods,
                    is_stub=cf.is_stub,
                    is_redemption=True,
                )
            )
            break
        else:
            # Exercise occurs inside [u_start, u_end)
            ctx = DayCountContext(
                ref_start=cf.ref_start,
                ref_end=cf.ref_end,
                frequency=freq_int if freq_int > 0 else None,
                is_termination=True,
                ref_periods=cf.ref_periods,
            )
            full_yf = dc_calc.year_fraction(u_start, u_end, ctx)
            part_yf = dc_calc.year_fraction(u_start, ex_date, ctx)
            pro_coupon = (
                DECIMAL_CONTEXT.multiply(cf.coupon, DECIMAL_CONTEXT.divide(part_yf, full_yf))
                if full_yf > Decimal(0)
                else Decimal(0)
            )
            truncated.append(
                CashFlow(
                    pay_date=ex_date,
                    accrual_start=u_start,
                    accrual_end=ex_date,
                    coupon=pro_coupon,
                    principal=redemption_amt,
                    outstanding_before=cf.outstanding_before,
                    unadjusted_start=u_start,
                    unadjusted_end=ex_date,
                    ref_start=cf.ref_start,
                    ref_end=cf.ref_end,
                    ref_periods=cf.ref_periods,
                    is_stub=True,
                    is_redemption=True,
                )
            )
            break

    ex_sheet = sheet.model_copy(update={"maturity_date": ex_date})
    return ex_sheet, tuple(truncated)


def yield_to_worst(
    sheet: TermSheet,
    calendar: BusinessCalendar,
    clean_price_pct: Decimal,
    settlement_date: date,
) -> YieldToWorstResult:
    """Compute YTM, YTC per future call date, and deterministic Yield-to-Worst."""
    base_flows = build_cash_flows(sheet, calendar)
    ytm_res = yield_from_price(sheet, base_flows, clean_price_pct, settlement_date)

    call_yields: list[ExerciseYield] = []
    for entry in sheet.call_schedule:
        if entry.date <= settlement_date:
            continue
        ex_sheet, ex_flows = _truncate_flows_to_exercise(sheet, base_flows, entry)
        try:
            y_res = yield_from_price(ex_sheet, ex_flows, clean_price_pct, settlement_date)
        except PricingInputError:
            continue
        call_yields.append(
            ExerciseYield(
                exercise_date=entry.date,
                exercise_price_pct=entry.price,
                ytm=y_res.ytm,
                iterations=y_res.iterations,
                schedule=ex_flows,
            )
        )

    best_ytw = ytm_res.ytm
    worst_date = sheet.maturity_date
    worst_type = "maturity"
    worst_schedule = base_flows

    for c in call_yields:
        if c.ytm < best_ytw:
            best_ytw = c.ytm
            worst_date = c.exercise_date
            worst_type = "call"
            worst_schedule = c.schedule

    return YieldToWorstResult(
        ytm_to_maturity=ytm_res.ytm,
        ytw=best_ytw,
        worst_date=worst_date,
        worst_type=worst_type,
        schedule_to_worst=worst_schedule,
        call_yields=tuple(call_yields),
    )


def yield_to_put(
    sheet: TermSheet,
    calendar: BusinessCalendar,
    clean_price_pct: Decimal,
    settlement_date: date,
) -> PuttableYieldResult:
    """Compute YTM, YTP per future put date, and investor-optimal put yield."""
    base_flows = build_cash_flows(sheet, calendar)
    ytm_res = yield_from_price(sheet, base_flows, clean_price_pct, settlement_date)

    put_yields: list[ExerciseYield] = []
    for entry in sheet.put_schedule:
        if entry.date <= settlement_date:
            continue
        ex_sheet, ex_flows = _truncate_flows_to_exercise(sheet, base_flows, entry)
        try:
            y_res = yield_from_price(ex_sheet, ex_flows, clean_price_pct, settlement_date)
        except PricingInputError:
            continue
        put_yields.append(
            ExerciseYield(
                exercise_date=entry.date,
                exercise_price_pct=entry.price,
                ytm=y_res.ytm,
                iterations=y_res.iterations,
                schedule=ex_flows,
            )
        )

    best_ytp = ytm_res.ytm
    opt_date = sheet.maturity_date
    opt_schedule = base_flows

    for p in put_yields:
        if p.ytm > best_ytp:
            best_ytp = p.ytm
            opt_date = p.exercise_date
            opt_schedule = p.schedule

    return PuttableYieldResult(
        ytm_to_maturity=ytm_res.ytm,
        optimal_put_yield=best_ytp,
        optimal_date=opt_date,
        schedule_to_optimal=opt_schedule,
        put_yields=tuple(put_yields),
    )
