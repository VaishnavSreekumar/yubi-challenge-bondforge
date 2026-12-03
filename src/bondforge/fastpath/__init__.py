"""Vectorized fast-path pricing engine."""

from bondforge.fastpath.engine import (
    BatchPriceResult,
    BatchYieldResult,
    PreparedFastBatch,
    build_fast_batch,
    clear_cashflow_cache,
    get_cached_cash_flows,
    is_fastpath_supported,
    price_batch,
    price_prepared_batch,
    yield_batch,
    yield_prepared_batch,
)

__all__ = [
    "BatchPriceResult",
    "BatchYieldResult",
    "PreparedFastBatch",
    "build_fast_batch",
    "clear_cashflow_cache",
    "get_cached_cash_flows",
    "is_fastpath_supported",
    "price_batch",
    "price_prepared_batch",
    "yield_batch",
    "yield_prepared_batch",
]
