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
    scale_a: float = 1e9,
    yield_grid: Sequence[Decimal] | None = None,
    bids_per_level: int = 4,
    noise_std: float = 0.05,
    seed: int = 0,
    price_cache: dict[Decimal, Decimal] | None = None,
) -> tuple[list[BidEntry], dict[Decimal, Decimal]]:
    """Generate bids from Q(P) = A * P^elasticity * exp(noise) for calibration testing."""
    if elasticity >= 0.0:
        raise ValueError("elasticity must be < 0 for downward-sloping demand")

    if yield_grid is None:
        yield_grid = [
            DECIMAL_CONTEXT.add(
                Decimal("0.0650"), DECIMAL_CONTEXT.multiply(Decimal(i), Decimal("0.0005"))
            )
            for i in range(16)
        ]

    cache = (
        dict(price_cache)
        if price_cache is not None
        else {
            y: price_from_yield(sheet, cash_flows, y, settlement_date).dirty_price
            for y in yield_grid
        }
    )

    rng = np.random.default_rng(seed)
    base_ts = datetime(2026, 12, 1, 9, 0, 0)
    ordered_yields = sorted(yield_grid)
    bids: list[BidEntry] = []

    prev_q = 0.0
    bid_counter = 0
    for y in ordered_yields:
        p = float(cache[y])
        q_target = scale_a * (p**elasticity)
        dq = max(float(bids_per_level), q_target - prev_q)
        prev_q = max(prev_q, q_target)
        mean_per_bid = dq / bids_per_level
        for _ in range(bids_per_level):
            noisy_lots = max(
                1, int(round(mean_per_bid * float(np.exp(rng.normal(0.0, noise_std)))))
            )
            bids.append(
                BidEntry(
                    investor_id=f"CAL_{bid_counter:04d}",
                    lots=noisy_lots,
                    bid_yield=y,
                    timestamp=base_ts + timedelta(seconds=bid_counter),
                )
            )
            bid_counter += 1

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
