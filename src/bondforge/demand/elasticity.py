"""Price and yield elasticity of demand with investor-resampled NumPy bootstrap CIs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import numpy as np

from bondforge.demand.bookbuild import DemandPoint
from bondforge.demand.orderbook import BidEntry
from bondforge.instruments.cashflows import CashFlow
from bondforge.io.schema import TermSheet
from bondforge.pricing.engine import risk_measures


class InsufficientDemandLevelsError(ValueError):
    """Raised when fewer than 3 distinct price levels exist for log-log elasticity."""


class UndefinedYieldElasticityError(ValueError):
    """Raised when yield elasticity is requested at cut_off_yield <= 0."""


@dataclass(frozen=True, slots=True)
class ArcElasticityPoint:
    """Arc price elasticity between two adjacent demand-curve price levels."""

    price_high: Decimal
    price_low: Decimal
    cum_lots_low: int
    cum_lots_high: int
    arc_elasticity: float


@dataclass(frozen=True, slots=True)
class ElasticityResult:
    """Point price elasticity, bootstrap 95% CI, arc elasticities, and yield elasticity."""

    point_price_elasticity: float
    ci_95_low: float
    ci_95_high: float
    bootstrap_resamples: int
    skipped_resamples: int
    ci_reliable: bool
    yield_elasticity: float
    modified_duration_at_cutoff: Decimal
    cut_off_yield: Decimal
    cut_off_dirty_price: Decimal
    arc_elasticities: tuple[ArcElasticityPoint, ...]


def _ols_slope(
    x: np.ndarray[tuple[int], np.dtype[np.float64]], y: np.ndarray[tuple[int], np.dtype[np.float64]]
) -> float:
    x_mean = float(np.mean(x))
    y_mean = float(np.mean(y))
    dx = x - x_mean
    denom = float(np.dot(dx, dx))
    if denom <= 0.0:
        raise InsufficientDemandLevelsError("zero variance in log(price); cannot fit elasticity")
    return float(np.dot(dx, y - y_mean) / denom)


def compute_arc_elasticities(demand_curve: Sequence[DemandPoint]) -> tuple[ArcElasticityPoint, ...]:
    """Compute midpoint arc price elasticity between adjacent demand-curve steps."""
    arcs: list[ArcElasticityPoint] = []
    for i in range(len(demand_curve) - 1):
        p1 = float(demand_curve[i].dirty_price)
        p2 = float(demand_curve[i + 1].dirty_price)
        q1 = float(demand_curve[i].cumulative_lots)
        q2 = float(demand_curve[i + 1].cumulative_lots)
        dp_mid = (p2 - p1) / (0.5 * (p1 + p2))
        dq_mid = (q2 - q1) / (0.5 * (q1 + q2))
        arc = dq_mid / dp_mid if dp_mid != 0.0 else 0.0
        arcs.append(
            ArcElasticityPoint(
                price_high=demand_curve[i].dirty_price,
                price_low=demand_curve[i + 1].dirty_price,
                cum_lots_low=demand_curve[i].cumulative_lots,
                cum_lots_high=demand_curve[i + 1].cumulative_lots,
                arc_elasticity=arc,
            )
        )
    return tuple(arcs)


def compute_elasticity(
    bids: Sequence[BidEntry],
    demand_curve: Sequence[DemandPoint],
    sheet: TermSheet,
    cash_flows: Sequence[CashFlow],
    settlement_date: date,
    cut_off_yield: Decimal,
    cut_off_dirty_price: Decimal,
    *,
    n_resamples: int = 2000,
    seed: int = 42,
) -> ElasticityResult:
    """Estimate log-log price elasticity, bid-resampled 95% CI, and yield elasticity."""
    if len(demand_curve) < 3:
        raise InsufficientDemandLevelsError(
            f"need >= 3 distinct price levels for log-log regression, got {len(demand_curve)}"
        )
    if cut_off_yield <= Decimal(0):
        raise UndefinedYieldElasticityError(
            f"yield elasticity is undefined for cut_off_yield ({cut_off_yield}) <= 0"
        )

    prices_arr = np.array([float(pt.dirty_price) for pt in demand_curve], dtype=np.float64)
    cum_arr = np.array([float(pt.cumulative_lots) for pt in demand_curve], dtype=np.float64)
    log_p_levels = np.log(prices_arr)
    point_ep = _ols_slope(log_p_levels, np.log(cum_arr))

    # Map each bid to its yield-level index for vectorized bid resampling
    yield_to_idx = {pt.bid_yield: idx for idx, pt in enumerate(demand_curve)}
    bid_level_idx = np.array([yield_to_idx[b.bid_yield] for b in bids], dtype=np.int64)
    bid_lots = np.array([float(b.lots) for b in bids], dtype=np.float64)
    n_bids = len(bids)
    n_levels = len(demand_curve)

    rng = np.random.default_rng(seed)
    sample_idx = rng.integers(0, n_bids, size=(n_resamples, n_bids))
    row_offsets = np.arange(n_resamples, dtype=np.int64)[:, None] * n_levels
    flat_idx = (row_offsets + bid_level_idx[sample_idx]).ravel()
    lvl_lots = np.bincount(
        flat_idx, weights=bid_lots[sample_idx].ravel(), minlength=n_resamples * n_levels
    ).reshape(n_resamples, n_levels)
    cum_samples = np.cumsum(lvl_lots, axis=1)
    present_masks = lvl_lots > 0.0
    counts = np.count_nonzero(present_masks, axis=1)
    valid_rows = counts >= 3
    skipped = int(n_resamples - int(np.count_nonzero(valid_rows)))

    if not np.any(valid_rows):
        raise InsufficientDemandLevelsError("all bootstrap resamples were degenerate (< 3 levels)")

    m_v = present_masks[valid_rows]
    c_v = counts[valid_rows].astype(np.float64)[:, None]
    log_cum_v = np.log(np.where(m_v, cum_samples[valid_rows], 1.0))

    x_mat = np.broadcast_to(log_p_levels, m_v.shape)
    x_mean = np.where(m_v, x_mat, 0.0).sum(axis=1, keepdims=True) / c_v
    y_mean = np.where(m_v, log_cum_v, 0.0).sum(axis=1, keepdims=True) / c_v

    dx = np.where(m_v, x_mat - x_mean, 0.0)
    dy = np.where(m_v, log_cum_v - y_mean, 0.0)
    denom = (dx * dx).sum(axis=1)
    nonzero_denom = denom > 0.0
    skipped += int(denom.shape[0] - int(np.count_nonzero(nonzero_denom)))
    if not np.any(nonzero_denom):
        raise InsufficientDemandLevelsError("all bootstrap resamples had zero price variance")

    boot_eps = (dx[nonzero_denom] * dy[nonzero_denom]).sum(axis=1) / denom[nonzero_denom]

    ci_low, ci_high = (float(v) for v in np.percentile(boot_eps, [2.5, 97.5]))
    ci_reliable = (skipped / n_resamples) <= 0.05

    r_res = risk_measures(sheet, cash_flows, cut_off_yield, settlement_date)
    d_mod = r_res.modified_duration
    # Identity: e_y = -e_P * D_mod * y  (so e_P = -e_y / (D_mod * y))
    e_y = -point_ep * float(d_mod) * float(cut_off_yield)

    return ElasticityResult(
        point_price_elasticity=point_ep,
        ci_95_low=ci_low,
        ci_95_high=ci_high,
        bootstrap_resamples=n_resamples,
        skipped_resamples=skipped,
        ci_reliable=ci_reliable,
        yield_elasticity=e_y,
        modified_duration_at_cutoff=d_mod,
        cut_off_yield=cut_off_yield,
        cut_off_dirty_price=cut_off_dirty_price,
        arc_elasticities=compute_arc_elasticities(demand_curve),
    )
