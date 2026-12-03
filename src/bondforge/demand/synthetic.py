"""Seeded synthetic investor & constant-elasticity bid generators (tests & demos only)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal

import numpy as np

from bondforge.demand.orderbook import BidEntry
from bondforge.instruments.cashflows import CashFlow
from bondforge.io.schema import DECIMAL_CONTEXT, TermSheet
from bondforge.pricing.engine import price_from_yield


def generate_constant_elasticity_bids(
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    settlement_date: date,
    *,
    elasticity: float = -3.5,
    n_investors: int = 2500,
    mean_lots: float = 20.0,
    yield_grid: Sequence[Decimal] | None = None,
    seed: int = 0,
    price_cache: dict[Decimal, Decimal] | None = None,
) -> tuple[list[BidEntry], dict[Decimal, Decimal]]:
    """Generate IID investor bids from Q(P) ~ P^elasticity (no clamping) for calibration."""
    if elasticity >= 0.0:
        raise ValueError("elasticity must be < 0 for downward-sloping demand")

    if yield_grid is None:
        yield_grid = [
            DECIMAL_CONTEXT.add(
                Decimal("0.0600"), DECIMAL_CONTEXT.multiply(Decimal(i), Decimal("0.00125"))
            )
            for i in range(17)
        ]

    cache = (
        dict(price_cache)
        if price_cache is not None
        else {
            y: price_from_yield(sheet, cash_flows, y, settlement_date).dirty_price
            for y in yield_grid
        }
    )

    ordered_yields = sorted(yield_grid)
    prices = np.array([float(cache[y]) for y in ordered_yields], dtype=np.float64)
    q_cum = prices**elasticity
    probs = np.empty_like(q_cum)
    probs[0] = q_cum[0]
    probs[1:] = q_cum[1:] - q_cum[:-1]
    probs /= probs.sum()

    rng = np.random.default_rng(seed)
    lvls = rng.choice(len(ordered_yields), size=n_investors, p=probs)
    lots_arr = np.maximum(1, rng.poisson(lam=mean_lots, size=n_investors))
    base_ts = datetime(2026, 12, 1, 9, 0, 0)

    bids = [
        BidEntry(
            investor_id=f"CAL_{i:04d}",
            lots=int(lots_arr[i]),
            bid_yield=ordered_yields[int(lvls[i])],
            timestamp=base_ts + timedelta(seconds=i),
        )
        for i in range(n_investors)
    ]
    return bids, cache


def generate_lognormal_investor_bids(
    *,
    benchmark_yield: Decimal = Decimal("0.0700"),
    n_investors: int = 40,
    mean_spread_bps: float = 15.0,
    spread_sigma: float = 0.4,
    mean_lots: float = 50.0,
    seed: int = 123,
) -> list[BidEntry]:
    """Generate heterogeneous investor bids with log-normal yield spreads (demos/stress only)."""
    rng = np.random.default_rng(seed)
    base_ts = datetime(2026, 12, 1, 9, 0, 0)
    spreads_bps = rng.lognormal(mean=np.log(mean_spread_bps), sigma=spread_sigma, size=n_investors)
    lots_arr = np.maximum(1, rng.poisson(lam=mean_lots, size=n_investors))

    bids: list[BidEntry] = []
    for i in range(n_investors):
        # Round spread to nearest 0.5 bp (0.00005)
        bps_q = round(float(spreads_bps[i]) * 2.0) / 2.0
        y = DECIMAL_CONTEXT.add(
            benchmark_yield,
            DECIMAL_CONTEXT.divide(Decimal(str(bps_q)), Decimal(10000)),
        )
        bids.append(
            BidEntry(
                investor_id=f"INV_{i:03d}",
                lots=int(lots_arr[i]),
                bid_yield=y,
                timestamp=base_ts + timedelta(seconds=i * 15),
            )
        )
    return bids
