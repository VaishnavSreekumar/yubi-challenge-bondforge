"""Demand curve construction, cut-off yield discovery, and exact EBP allotment."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from bondforge.demand.orderbook import AllotmentMode, BidEntry, OrderBook, TieBreakMode
from bondforge.instruments.cashflows import CashFlow
from bondforge.io.schema import DECIMAL_CONTEXT, TermSheet
from bondforge.pricing.engine import price_from_yield


@dataclass(frozen=True, slots=True)
class DemandPoint:
    """Single step on the cumulative demand curve Q(y) / Q(P)."""

    bid_yield: Decimal
    dirty_price: Decimal
    level_lots: int
    cumulative_lots: int


@dataclass(frozen=True, slots=True)
class BidAllotment:
    """Allotment result for a single investor bid."""

    investor_id: str
    bid_lots: int
    bid_yield: Decimal
    timestamp: datetime
    allotted_lots: int
    clearing_yield: Decimal


@dataclass(frozen=True, slots=True)
class BookBuildResult:
    """Complete EBP book-building cut-off and allotment output."""

    isin: str
    settlement_date: date
    target_lots: int
    total_demand_lots: int
    total_allotted_lots: int
    bid_to_cover: Decimal
    cut_off_yield: Decimal
    cut_off_dirty_price: Decimal
    weighted_avg_yield: Decimal
    allotment_mode: AllotmentMode
    tie_break_mode: TieBreakMode
    demand_curve: tuple[DemandPoint, ...]
    allotments: tuple[BidAllotment, ...]


def price_distinct_yields(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    bids: Sequence[BidEntry],
    settlement_date: date,
) -> dict[Decimal, Decimal]:
    """Price each distinct bid yield once with the Decimal engine and cache yield -> dirty_price."""
    distinct = sorted({b.bid_yield for b in bids})
    return {
        y: price_from_yield(sheet, cash_flows, y, settlement_date).dirty_price for y in distinct
    }


def build_demand_curve(
    bids: Sequence[BidEntry],
    price_cache: dict[Decimal, Decimal],
) -> tuple[DemandPoint, ...]:
    """Aggregate bids into cumulative demand Q(y) / Q(P) ordered by ascending yield."""
    lots_by_yield: dict[Decimal, int] = defaultdict(int)
    for b in bids:
        lots_by_yield[b.bid_yield] += b.lots

    points: list[DemandPoint] = []
    cum = 0
    for y in sorted(lots_by_yield):
        lvl = lots_by_yield[y]
        cum += lvl
        points.append(
            DemandPoint(
                bid_yield=y,
                dirty_price=price_cache[y],
                level_lots=lvl,
                cumulative_lots=cum,
            )
        )
    return tuple(points)


def _pro_rata_largest_remainder(
    marginal_bids: Sequence[BidEntry],
    remaining_lots: int,
) -> dict[int, int]:
    """Deterministic Hamilton largest-remainder integer lot allocation (row-order invariant)."""
    total_marginal = sum(b.lots for b in marginal_bids)
    indexed = list(enumerate(marginal_bids))
    floors: dict[int, int] = {}
    remainders: list[tuple[int, str, datetime, int]] = []

    allocated_floor = 0
    for orig_idx, b in indexed:
        num = b.lots * remaining_lots
        fl = num // total_marginal
        rem = num % total_marginal
        floors[orig_idx] = fl
        allocated_floor += fl
        remainders.append((-rem, b.investor_id, b.timestamp, orig_idx))

    leftover = remaining_lots - allocated_floor
    remainders.sort()
    for i in range(leftover):
        _, _, _, orig_idx = remainders[i]
        floors[orig_idx] += 1
    return floors


def allocate_book(
    order_book: OrderBook,
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    *,
    include_green_shoe: bool = False,
    price_cache: dict[Decimal, Decimal] | None = None,
) -> BookBuildResult:
    """Discover cut-off yield and compute deterministic allotments for an OrderBook."""
    cache = (
        price_cache
        if price_cache is not None
        else price_distinct_yields(sheet, cash_flows, order_book.bids, order_book.settlement_date)
    )
    demand_curve = build_demand_curve(order_book.bids, cache)

    target_lots = order_book.issue_lots + (order_book.green_shoe_lots if include_green_shoe else 0)
    total_demand = demand_curve[-1].cumulative_lots
    total_to_allot = min(target_lots, total_demand)

    # Cut-off yield is the lowest yield at which cumulative demand >= total_to_allot
    cut_off_point = demand_curve[-1]
    for pt in demand_curve:
        if pt.cumulative_lots >= total_to_allot:
            cut_off_point = pt
            break
    cut_off_y = cut_off_point.bid_yield

    strictly_below_bids = [b for b in order_book.bids if b.bid_yield < cut_off_y]
    marginal_bids = [b for b in order_book.bids if b.bid_yield == cut_off_y]
    above_bids = [b for b in order_book.bids if b.bid_yield > cut_off_y]

    below_total = sum(b.lots for b in strictly_below_bids)
    remaining_lots = total_to_allot - below_total

    allotments: list[BidAllotment] = []
    for b in strictly_below_bids:
        clr_y = (
            cut_off_y if order_book.allotment_mode == AllotmentMode.UNIFORM_YIELD else b.bid_yield
        )
        allotments.append(
            BidAllotment(
                investor_id=b.investor_id,
                bid_lots=b.lots,
                bid_yield=b.bid_yield,
                timestamp=b.timestamp,
                allotted_lots=b.lots,
                clearing_yield=clr_y,
            )
        )

    if remaining_lots >= sum(b.lots for b in marginal_bids):
        marginal_alloc = {i: b.lots for i, b in enumerate(marginal_bids)}
    elif order_book.tie_break_mode == TieBreakMode.TIME_PRIORITY:
        # Sort by (timestamp, investor_id) for strict row-order invariance
        ordered_marginal = sorted(
            enumerate(marginal_bids),
            key=lambda item: (item[1].timestamp, item[1].investor_id),
        )
        marginal_alloc = {i: 0 for i in range(len(marginal_bids))}
        rem = remaining_lots
        for orig_idx, b in ordered_marginal:
            give = min(b.lots, rem)
            marginal_alloc[orig_idx] = give
            rem -= give
    else:
        marginal_alloc = _pro_rata_largest_remainder(marginal_bids, remaining_lots)

    for idx, b in enumerate(marginal_bids):
        clr_y = (
            cut_off_y if order_book.allotment_mode == AllotmentMode.UNIFORM_YIELD else b.bid_yield
        )
        allotments.append(
            BidAllotment(
                investor_id=b.investor_id,
                bid_lots=b.lots,
                bid_yield=b.bid_yield,
                timestamp=b.timestamp,
                allotted_lots=marginal_alloc[idx],
                clearing_yield=clr_y,
            )
        )

    for b in above_bids:
        allotments.append(
            BidAllotment(
                investor_id=b.investor_id,
                bid_lots=b.lots,
                bid_yield=b.bid_yield,
                timestamp=b.timestamp,
                allotted_lots=0,
                clearing_yield=cut_off_y,
            )
        )

    # Canonical sort so output is 100% row-order invariant
    allotments.sort(key=lambda a: (a.bid_yield, a.timestamp, a.investor_id, a.bid_lots))

    total_allotted = sum(a.allotted_lots for a in allotments)
    if order_book.allotment_mode == AllotmentMode.UNIFORM_YIELD or total_allotted == 0:
        wavg_yield = cut_off_y
    else:
        weighted_sum = Decimal(0)
        for a in allotments:
            if a.allotted_lots > 0:
                weighted_sum = DECIMAL_CONTEXT.add(
                    weighted_sum,
                    DECIMAL_CONTEXT.multiply(Decimal(a.allotted_lots), a.clearing_yield),
                )
        wavg_yield = DECIMAL_CONTEXT.divide(weighted_sum, Decimal(total_allotted))

    bid_to_cover = DECIMAL_CONTEXT.divide(Decimal(total_demand), Decimal(target_lots))
    return BookBuildResult(
        isin=order_book.isin,
        settlement_date=order_book.settlement_date,
        target_lots=target_lots,
        total_demand_lots=total_demand,
        total_allotted_lots=total_allotted,
        bid_to_cover=bid_to_cover,
        cut_off_yield=cut_off_y,
        cut_off_dirty_price=cache[cut_off_y],
        weighted_avg_yield=wavg_yield,
        allotment_mode=order_book.allotment_mode,
        tie_break_mode=order_book.tie_break_mode,
        demand_curve=demand_curve,
        allotments=tuple(allotments),
    )
