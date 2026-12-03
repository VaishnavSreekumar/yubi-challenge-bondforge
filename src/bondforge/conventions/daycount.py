"""Decimal day-count fraction calculators behind a Protocol and registry."""

from __future__ import annotations

from calendar import isleap, monthrange
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from bondforge.io.schema import DECIMAL_CONTEXT, DayCount


@dataclass(frozen=True, slots=True)
class DayCountContext:
    """Optional period context required by reference-period or termination-aware day counts."""

    ref_start: date | None = None
    ref_end: date | None = None
    frequency: int | None = None
    is_termination: bool = False
    ref_periods: Sequence[tuple[date, date]] | None = None


class DayCountCalculator(Protocol):
    """Protocol implemented by all BondForge day-count fraction calculators."""

    name: str

    def year_fraction(
        self, start: date, end: date, ctx: DayCountContext | None = None
    ) -> Decimal: ...


def _validate_date_order(start: date, end: date) -> None:
    if end < start:
        raise ValueError(f"end date ({end}) must not precede start date ({start})")


def _is_end_of_month(d: date) -> bool:
    return d.day == monthrange(d.year, d.month)[1]


class Act360:
    """Actual/360 day-count convention."""

    name = DayCount.ACT_360.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        return DECIMAL_CONTEXT.divide(Decimal((end - start).days), Decimal(360))


class Act365F:
    """Actual/365 Fixed day-count convention."""

    name = DayCount.ACT_365F.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        return DECIMAL_CONTEXT.divide(Decimal((end - start).days), Decimal(365))


class Act364:
    """Actual/364 day-count convention (used for certain T-bills and money-market instruments)."""

    name = DayCount.ACT_364.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        return DECIMAL_CONTEXT.divide(Decimal((end - start).days), Decimal(364))


class ActActISDA:
    """Actual/Actual (ISDA 2006 Section 4.16(b)) day-count convention."""

    name = DayCount.ACT_ACT_ISDA.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        if start == end:
            return Decimal(0)

        total = Decimal(0)
        for year in range(start.year, end.year + 1):
            seg_start = max(start, date(year, 1, 1))
            seg_end = min(end, date(year + 1, 1, 1))
            if seg_end > seg_start:
                days = Decimal((seg_end - seg_start).days)
                denom = Decimal(366 if isleap(year) else 365)
                total = DECIMAL_CONTEXT.add(total, DECIMAL_CONTEXT.divide(days, denom))
        return total


class ActActICMA:
    """Actual/Actual (ICMA Rule 251 / ISDA 2006 Section 4.16(c)) day-count convention."""

    name = DayCount.ACT_ACT_ICMA.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        if start == end:
            return Decimal(0)
        if ctx is None or ctx.frequency is None or ctx.frequency <= 0:
            raise ValueError("ACT/ACT_ICMA requires DayCountContext with frequency > 0")

        freq = Decimal(ctx.frequency)
        if ctx.ref_periods:
            total = Decimal(0)
            for r_start, r_end in ctx.ref_periods:
                if r_end <= r_start:
                    raise ValueError(f"invalid reference period ({r_start}, {r_end})")
                seg_start = max(start, r_start)
                seg_end = min(end, r_end)
                if seg_end > seg_start:
                    num = Decimal((seg_end - seg_start).days)
                    denom = DECIMAL_CONTEXT.multiply(freq, Decimal((r_end - r_start).days))
                    total = DECIMAL_CONTEXT.add(total, DECIMAL_CONTEXT.divide(num, denom))
            return total

        if ctx.ref_start is None or ctx.ref_end is None or ctx.ref_end <= ctx.ref_start:
            raise ValueError(
                "ACT/ACT_ICMA requires valid (ref_start, ref_end) or ref_periods in DayCountContext"
            )
        num = Decimal((end - start).days)
        denom = DECIMAL_CONTEXT.multiply(freq, Decimal((ctx.ref_end - ctx.ref_start).days))
        return DECIMAL_CONTEXT.divide(num, denom)


class Thirty360BondBasis:
    """30/360 Bond Basis (US, ISDA 2006 Section 4.16(f))."""

    name = DayCount.THIRTY_360.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        d1 = 30 if start.day == 31 else start.day
        d2 = 30 if (end.day == 31 and d1 == 30) else end.day
        days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
        return DECIMAL_CONTEXT.divide(Decimal(days), Decimal(360))


class ThirtyE360:
    """30E/360 Eurobond Basis (ISDA 2006 Section 4.16(g))."""

    name = DayCount.THIRTY_E_360.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        d1 = 30 if start.day == 31 else start.day
        d2 = 30 if end.day == 31 else end.day
        days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
        return DECIMAL_CONTEXT.divide(Decimal(days), Decimal(360))


class ThirtyE360ISDA:
    """30E/360 (ISDA 2006 Section 4.16(h)) with Feb-end and termination-date rules."""

    name = DayCount.THIRTY_E_360_ISDA.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        is_term = ctx.is_termination if ctx is not None else False
        d1 = 30 if _is_end_of_month(start) else start.day
        d2 = 30 if _is_end_of_month(end) and not (is_term and end.month == 2) else end.day
        days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
        return DECIMAL_CONTEXT.divide(Decimal(days), Decimal(360))


class ActActIndianCorp:
    """Indian corporate debt ACT/ACT: days / 366 if period includes Feb 29, else days / 365."""

    name = DayCount.ACT_ACT_IN_CORP.value

    def year_fraction(self, start: date, end: date, ctx: DayCountContext | None = None) -> Decimal:
        _validate_date_order(start, end)
        if start == end:
            return Decimal(0)

        includes_feb29 = any(
            isleap(y) and start < date(y, 2, 29) <= end for y in range(start.year, end.year + 1)
        )
        denom = Decimal(366 if includes_feb29 else 365)
        return DECIMAL_CONTEXT.divide(Decimal((end - start).days), denom)


DAY_COUNT_REGISTRY: dict[DayCount, DayCountCalculator] = {
    DayCount.ACT_360: Act360(),
    DayCount.ACT_365F: Act365F(),
    DayCount.ACT_364: Act364(),
    DayCount.ACT_ACT_ISDA: ActActISDA(),
    DayCount.ACT_ACT_ICMA: ActActICMA(),
    DayCount.THIRTY_360: Thirty360BondBasis(),
    DayCount.THIRTY_E_360: ThirtyE360(),
    DayCount.THIRTY_E_360_ISDA: ThirtyE360ISDA(),
    DayCount.ACT_ACT_IN_CORP: ActActIndianCorp(),
}


def get_day_count(convention: DayCount | str) -> DayCountCalculator:
    """Look up a day-count calculator by enum or canonical string name."""
    key = DayCount(convention) if isinstance(convention, str) else convention
    return DAY_COUNT_REGISTRY[key]
