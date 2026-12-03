"""Unit, invariant, row-order, duration-identity, and calibration tests for demand & elasticity."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondforge.conventions.calendars import RuleCalendar, load_calendar_registry
from bondforge.demand.bookbuild import allocate_book, price_distinct_yields
from bondforge.demand.elasticity import (
    InsufficientDemandLevelsError,
    UndefinedYieldElasticityError,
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
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.loader import load_term_sheet
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    TermSheet,
)
from bondforge.pricing.engine import price_from_yield

SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"
CALENDARS_DIR = Path(__file__).resolve().parents[1] / "data" / "calendars"
NONE_CAL = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))


def _ref_bond() -> TermSheet:
    return TermSheet(
        issuer="Demand Ref Bond",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 4, 15),
        maturity_date=date(2034, 4, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.0718"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )


def test_sample_orderbooks_build_and_elasticity() -> None:
    cals = load_calendar_registry(CALENDARS_DIR)
    gsec = load_term_sheet(SAMPLES_DIR / "01_in_gsec_30_360_semi.json")
    ob1 = load_order_book_csv(SAMPLES_DIR / "orderbook_01_in_gsec.csv")
    flows1 = build_cash_flows(gsec, cals[gsec.calendar])
    bb1 = allocate_book(ob1, gsec, flows1)
    assert bb1.total_allotted_lots == ob1.issue_lots
    el1 = compute_elasticity(
        ob1.bids,
        bb1.demand_curve,
        gsec,
        flows1,
        ob1.settlement_date,
        bb1.cut_off_yield,
        bb1.cut_off_dirty_price,
    )
    assert el1.point_price_elasticity < 0.0
    assert el1.ci_95_low <= el1.point_price_elasticity <= el1.ci_95_high


@pytest.mark.parametrize("tie_mode", [TieBreakMode.PRO_RATA, TieBreakMode.TIME_PRIORITY])
def test_row_order_invariance_both_modes(tie_mode: TieBreakMode) -> None:
    """Shuffling input bid rows must produce identical allotments under both tie-break modes."""
    sheet = _ref_bond()
    settle = date(2026, 12, 2)
    flows = build_cash_flows(sheet, NONE_CAL)
    bids = generate_lognormal_investor_bids(n_investors=25, seed=77)

    ob_orig = OrderBook(
        isin=sheet.isin,
        settlement_date=settle,
        issue_lots=400,
        allotment_mode=AllotmentMode.MULTIPLE_YIELD,
        tie_break_mode=tie_mode,
        bids=bids,
    )
    res_orig = allocate_book(ob_orig, sheet, flows)

    rng = np.random.default_rng(999)
    perm = rng.permutation(len(bids))
    shuffled_bids = [bids[int(i)] for i in perm]
    ob_shuf = ob_orig.model_copy(update={"bids": shuffled_bids})
    res_shuf = allocate_book(ob_shuf, sheet, flows)

    assert res_orig.cut_off_yield == res_shuf.cut_off_yield
    assert res_orig.weighted_avg_yield == res_shuf.weighted_avg_yield
    assert res_orig.allotments == res_shuf.allotments


def test_duration_elasticity_identity_within_1e9() -> None:
    """Verify e_P == -e_y / (D_mod * y) numerically within 1e-9 against finite differences."""
    sheet = _ref_bond()
    settle = date(2026, 12, 2)
    flows = build_cash_flows(sheet, NONE_CAL)
    bids, p_cache = generate_constant_elasticity_bids(sheet, flows, settle, seed=11)
    ob = OrderBook(isin=sheet.isin, settlement_date=settle, issue_lots=100, bids=bids)
    bb = allocate_book(ob, sheet, flows, price_cache=p_cache)
    el = compute_elasticity(
        ob.bids,
        bb.demand_curve,
        sheet,
        flows,
        settle,
        bb.cut_off_yield,
        bb.cut_off_dirty_price,
        n_resamples=200,
        seed=11,
    )

    # Analytic identity check
    y_f = float(bb.cut_off_yield)
    d_mod_f = float(el.modified_duration_at_cutoff)
    ep_from_identity = -el.yield_elasticity / (d_mod_f * y_f)
    assert abs(el.point_price_elasticity - ep_from_identity) < 1e-12

    # Finite-difference check on engine dirty price in Decimal: (P(y-h) - P(y+h)) / (2*h*P) == D_mod
    h = Decimal("0.0000001")
    p_up = price_from_yield(
        sheet, flows, DECIMAL_CONTEXT.add(bb.cut_off_yield, h), settle
    ).dirty_price
    p_dn = price_from_yield(
        sheet, flows, DECIMAL_CONTEXT.subtract(bb.cut_off_yield, h), settle
    ).dirty_price
    p0 = bb.cut_off_dirty_price
    d_mod_fd = DECIMAL_CONTEXT.divide(
        DECIMAL_CONTEXT.subtract(p_dn, p_up),
        DECIMAL_CONTEXT.multiply(DECIMAL_CONTEXT.multiply(Decimal(2), h), p0),
    )
    ep_fd = -el.yield_elasticity / (float(d_mod_fd) * y_f)
    assert abs(el.point_price_elasticity - ep_fd) < 1e-9


def test_elasticity_guards_non_positive_yield_and_degenerate_levels() -> None:
    sheet = _ref_bond()
    settle = date(2026, 12, 2)
    flows = build_cash_flows(sheet, NONE_CAL)
    t0 = datetime(2026, 12, 1, 9, 0, 0)
    bids_two = [
        BidEntry(investor_id="A", lots=10, bid_yield=Decimal("0.070"), timestamp=t0),
        BidEntry(investor_id="B", lots=20, bid_yield=Decimal("0.075"), timestamp=t0),
    ]
    ob2 = OrderBook(isin=sheet.isin, settlement_date=settle, issue_lots=15, bids=bids_two)
    bb2 = allocate_book(ob2, sheet, flows)
    with pytest.raises(InsufficientDemandLevelsError):
        compute_elasticity(
            ob2.bids,
            bb2.demand_curve,
            sheet,
            flows,
            settle,
            bb2.cut_off_yield,
            bb2.cut_off_dirty_price,
        )

    bids_neg = [
        BidEntry(investor_id="A", lots=10, bid_yield=Decimal("-0.010"), timestamp=t0),
        BidEntry(investor_id="B", lots=10, bid_yield=Decimal("-0.005"), timestamp=t0),
        BidEntry(investor_id="C", lots=10, bid_yield=Decimal("0.000"), timestamp=t0),
    ]
    ob_neg = OrderBook(isin=sheet.isin, settlement_date=settle, issue_lots=25, bids=bids_neg)
    bb_neg = allocate_book(ob_neg, sheet, flows)
    with pytest.raises(UndefinedYieldElasticityError):
        compute_elasticity(
            ob_neg.bids,
            bb_neg.demand_curve,
            sheet,
            flows,
            settle,
            bb_neg.cut_off_yield,
            bb_neg.cut_off_dirty_price,
        )


@pytest.mark.slow
def test_constant_elasticity_calibration_200_trials() -> None:
    """200-trial calibration: 95% CI coverage in [0.90, 0.99] and wrong-value power <= 0.20."""
    sheet = _ref_bond()
    settle = date(2026, 12, 2)
    flows = build_cash_flows(sheet, NONE_CAL)

    true_e = -3.5
    yield_grid = [
        DECIMAL_CONTEXT.add(
            Decimal("0.0600"), DECIMAL_CONTEXT.multiply(Decimal(i), Decimal("0.00125"))
        )
        for i in range(17)
    ]
    # Price yield grid ONCE in Decimal and reuse across all 200 trials
    p_cache = {y: price_from_yield(sheet, flows, y, settle).dirty_price for y in yield_grid}

    n_trials = 200
    ests: list[float] = []
    widths: list[float] = []
    cov_true = 0
    cov_wrong_25 = 0
    cov_wrong_50 = 0
    for trial in range(n_trials):
        bids, _ = generate_constant_elasticity_bids(
            sheet,
            flows,
            settle,
            elasticity=true_e,
            n_investors=2500,
            mean_lots=20.0,
            yield_grid=yield_grid,
            seed=1000 + trial,
            price_cache=p_cache,
        )
        ob = OrderBook(isin=sheet.isin, settlement_date=settle, issue_lots=20000, bids=bids)
        bb = allocate_book(ob, sheet, flows, price_cache=p_cache)
        el = compute_elasticity(
            ob.bids,
            bb.demand_curve,
            sheet,
            flows,
            settle,
            bb.cut_off_yield,
            bb.cut_off_dirty_price,
            n_resamples=2000,
            seed=2000 + trial,
        )
        ests.append(el.point_price_elasticity)
        widths.append(el.ci_95_high - el.ci_95_low)
        if el.ci_95_low <= true_e <= el.ci_95_high:
            cov_true += 1
        if el.ci_95_low <= (true_e + 0.25) <= el.ci_95_high:
            cov_wrong_25 += 1
        if el.ci_95_low <= (true_e + 0.50) <= el.ci_95_high:
            cov_wrong_50 += 1

    coverage = cov_true / n_trials
    false_cov_25 = cov_wrong_25 / n_trials
    false_cov_50 = cov_wrong_50 / n_trials
    power_reject_25 = 1.0 - false_cov_25
    power_reject_50 = 1.0 - false_cov_50
    mean_est = float(np.mean(ests))
    median_width = float(np.median(widths))
    print(
        f"\n[calibration] mean={mean_est:.4f} bias={mean_est - true_e:.4f} "
        f"median_width={median_width:.4f} cov(true)={coverage:.3f} "
        f"false_cov(e+0.25)={false_cov_25:.3f} power_reject(e+0.25)={power_reject_25:.3f} "
        f"false_cov(e+0.50)={false_cov_50:.3f} power_reject(e+0.50)={power_reject_50:.3f}"
    )
    assert 0.90 <= coverage <= 0.99
    assert false_cov_50 <= 0.20


def test_concentrated_book_limitation_evidence() -> None:
    """Record CI width on a concentrated book (few huge institutional bids) as ADR-0006 evidence."""
    sheet = _ref_bond()
    settle = date(2026, 12, 2)
    flows = build_cash_flows(sheet, NONE_CAL)
    t0 = datetime(2026, 12, 1, 9, 0, 0)
    # 3 giant institutional bids at lowest yield + 12 small retail bids across higher yields
    bids = [
        BidEntry(investor_id=f"INST_{i}", lots=5000, bid_yield=Decimal("0.0650"), timestamp=t0)
        for i in range(3)
    ] + [
        BidEntry(
            investor_id=f"RET_{i}",
            lots=50,
            bid_yield=DECIMAL_CONTEXT.add(
                Decimal("0.0660"), DECIMAL_CONTEXT.multiply(Decimal(i), Decimal("0.0010"))
            ),
            timestamp=t0,
        )
        for i in range(12)
    ]
    ob = OrderBook(isin=sheet.isin, settlement_date=settle, issue_lots=10000, bids=bids)
    bb = allocate_book(ob, sheet, flows)
    el = compute_elasticity(
        ob.bids,
        bb.demand_curve,
        sheet,
        flows,
        settle,
        bb.cut_off_yield,
        bb.cut_off_dirty_price,
        n_resamples=2000,
        seed=42,
    )
    width = el.ci_95_high - el.ci_95_low
    print(
        f"\n[concentrated-book evidence] est={el.point_price_elasticity:.3f} "
        f"CI=[{el.ci_95_low:.3f}, {el.ci_95_high:.3f}] width={width:.3f}"
    )
    assert width > 0.0


_PROP_PRICE_CACHE: dict[Decimal, Decimal] = {}


@given(
    issue_lots=st.integers(min_value=10, max_value=2000),
    green_shoe=st.booleans(),
    mode=st.sampled_from([AllotmentMode.UNIFORM_YIELD, AllotmentMode.MULTIPLE_YIELD]),
    tie=st.sampled_from([TieBreakMode.PRO_RATA, TieBreakMode.TIME_PRIORITY]),
    seed=st.integers(min_value=1, max_value=5000),
)
def test_allotment_invariants_hypothesis(
    issue_lots: int,
    green_shoe: bool,
    mode: AllotmentMode,
    tie: TieBreakMode,
    seed: int,
) -> None:
    sheet = _ref_bond()
    settle = date(2026, 12, 2)
    flows = build_cash_flows(sheet, NONE_CAL)
    bids = generate_lognormal_investor_bids(n_investors=15, seed=seed)
    missing = [b for b in bids if b.bid_yield not in _PROP_PRICE_CACHE]
    if missing:
        _PROP_PRICE_CACHE.update(price_distinct_yields(sheet, flows, missing, settle))
    p_cache = _PROP_PRICE_CACHE

    ob = OrderBook(
        isin=sheet.isin,
        settlement_date=settle,
        issue_lots=issue_lots,
        green_shoe_lots=100,
        allotment_mode=mode,
        tie_break_mode=tie,
        bids=bids,
    )
    res = allocate_book(ob, sheet, flows, include_green_shoe=green_shoe, price_cache=p_cache)

    expected_total = min(res.target_lots, res.total_demand_lots)
    assert res.total_allotted_lots == expected_total
    for a in res.allotments:
        assert 0 <= a.allotted_lots <= a.bid_lots
        if a.bid_yield > res.cut_off_yield:
            assert a.allotted_lots == 0

    # Demand curve monotonicity: non-decreasing in yield, non-increasing in price
    for i in range(len(res.demand_curve) - 1):
        assert res.demand_curve[i].bid_yield < res.demand_curve[i + 1].bid_yield
        assert res.demand_curve[i].dirty_price > res.demand_curve[i + 1].dirty_price
        assert res.demand_curve[i].cumulative_lots <= res.demand_curve[i + 1].cumulative_lots
