"""Book-building demand curve, cut-off allotment, and price elasticity of demand."""

from bondforge.demand.bookbuild import (
    BidAllotment,
    BookBuildResult,
    DemandPoint,
    allocate_book,
    build_demand_curve,
    price_distinct_yields,
)
from bondforge.demand.elasticity import (
    ArcElasticityPoint,
    ElasticityResult,
    InsufficientDemandLevelsError,
    UndefinedYieldElasticityError,
    compute_arc_elasticities,
    compute_elasticity,
)
from bondforge.demand.orderbook import (
    AllotmentMode,
    BidEntry,
    OrderBook,
    TieBreakMode,
    load_order_book_csv,
)
from bondforge.demand.synthetic import (
    generate_constant_elasticity_bids,
    generate_lognormal_investor_bids,
)

__all__ = [
    "AllotmentMode",
    "ArcElasticityPoint",
    "BidAllotment",
    "BidEntry",
    "BookBuildResult",
    "DemandPoint",
    "ElasticityResult",
    "InsufficientDemandLevelsError",
    "OrderBook",
    "TieBreakMode",
    "UndefinedYieldElasticityError",
    "allocate_book",
    "build_demand_curve",
    "compute_arc_elasticities",
    "compute_elasticity",
    "generate_constant_elasticity_bids",
    "generate_lognormal_investor_bids",
    "load_order_book_csv",
    "price_distinct_yields",
]
