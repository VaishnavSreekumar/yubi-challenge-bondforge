"""Adversarial, boundary, malformed-input, out-of-sample, and invariant-registry tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bondforge.cli.main import app
from bondforge.conventions.calendars import RuleCalendar, get_adjuster, load_calendar_registry
from bondforge.demand.bookbuild import allocate_book
from bondforge.demand.orderbook import BidEntry, OrderBook, load_order_book_csv
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.instruments.generator import generate_random_term_sheets
from bondforge.invariants import INVARIANT_REGISTRY
from bondforge.io.loader import BondForgeInputError, load_term_sheet
from bondforge.io.market import load_market_snapshot
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    TermSheet,
)
from bondforge.pricing.engine import (
    InvalidYieldError,
    PricingInputError,
    price_from_yield,
    yield_from_price,
)

CALENDARS_DIR = Path(__file__).resolve().parents[1] / "data" / "calendars"
NONE_CAL = RuleCalendar(name="NONE", valid_from=date(1990, 1, 1), valid_to=date(2090, 12, 31))


def _sheet(
    *,
    issue: date = date(2024, 1, 15),
    mat: date = date(2029, 1, 15),
    freq: Frequency = Frequency.SEMI_ANNUAL,
    dc: DayCount = DayCount.THIRTY_E_360,
    ctype: CouponType = CouponType.FIXED,
    rate: Decimal | None = Decimal("0.08"),
    record_days: int = 0,
) -> TermSheet:
    return TermSheet(
        issuer="Adversarial",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=issue,
        maturity_date=mat,
        coupon_type=ctype,
        coupon_rate=rate if ctype not in (CouponType.ZERO, CouponType.DISCOUNT_BILL) else None,
        frequency=freq
        if ctype not in (CouponType.ZERO, CouponType.DISCOUNT_BILL)
        else Frequency.ZERO,
        day_count=dc,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        record_date_days=record_days,
    )


def test_settlement_boundaries_coupon_ex_maturity() -> None:
    sh = _sheet(record_days=10)
    fl = build_cash_flows(sh, NONE_CAL)
    # On coupon date
    p_cpn = price_from_yield(sh, fl, Decimal("0.08"), date(2025, 1, 15))
    assert p_cpn.accrued_interest == Decimal(0)
    # On ex-date (10 days before 2025-07-15 -> 2025-07-05)
    p_ex = price_from_yield(sh, fl, Decimal("0.08"), date(2025, 7, 5))
    assert p_ex.is_ex_dividend is True
    assert p_ex.accrued_interest < Decimal(0)
    # Day before maturity (inside 10-day ex-dividend window -> final coupon excluded)
    p_pre_mat = price_from_yield(sh, fl, Decimal("0.08"), date(2029, 1, 14))
    assert p_pre_mat.is_ex_dividend is True
    assert Decimal("99") < p_pre_mat.dirty_price < Decimal("100")
    # On or after maturity -> PricingInputError
    with pytest.raises(PricingInputError):
        price_from_yield(sh, fl, Decimal("0.08"), date(2029, 1, 15))
    with pytest.raises(PricingInputError):
        price_from_yield(sh, fl, Decimal("0.08"), date(2029, 2, 1))


def test_leap_feb29_and_31st_of_month_rolls() -> None:
    sh = _sheet(
        issue=date(2024, 2, 29),
        mat=date(2028, 2, 29),
        freq=Frequency.ANNUAL,
        dc=DayCount.THIRTY_E_360_ISDA,
    )
    fl = build_cash_flows(sh, NONE_CAL)
    assert len(fl) == 4
    p = price_from_yield(sh, fl, Decimal("0.06"), date(2024, 2, 29))
    assert p.clean_pct > Decimal("100")

    sh31 = _sheet(issue=date(2024, 1, 31), mat=date(2026, 1, 31), freq=Frequency.MONTHLY)
    fl31 = build_cash_flows(sh31, NONE_CAL)
    assert len(fl31) == 24
    assert fl31[1].accrual_end == date(2024, 3, 31)


def test_extreme_yields_prices_and_tenors() -> None:
    # 1-day discount bill
    bill = _sheet(
        issue=date(2026, 1, 1),
        mat=date(2026, 1, 2),
        ctype=CouponType.DISCOUNT_BILL,
        dc=DayCount.ACT_365F,
    )
    fl_b = build_cash_flows(bill, NONE_CAL)
    p_b = price_from_yield(bill, fl_b, Decimal("0.50"), date(2026, 1, 1))
    assert yield_from_price(
        bill, fl_b, p_b.clean_pct, date(2026, 1, 1)
    ).ytm == DECIMAL_CONTEXT.divide(Decimal("0.50"), Decimal(1)) or abs(
        yield_from_price(bill, fl_b, p_b.clean_pct, date(2026, 1, 1)).ytm - Decimal("0.50")
    ) < Decimal("1e-12")

    # 50-year monthly bond with 0%, negative (-0.5%), and 50% yields
    long_b = _sheet(issue=date(2024, 1, 15), mat=date(2074, 1, 15), freq=Frequency.MONTHLY)
    fl_l = build_cash_flows(long_b, NONE_CAL)
    assert len(fl_l) == 600
    for y_str in ("0", "-0.005", "0.50"):
        y = Decimal(y_str)
        pr = price_from_yield(long_b, fl_l, y, date(2024, 6, 15))
        sol = yield_from_price(long_b, fl_l, pr.clean_pct, date(2024, 6, 15))
        assert abs(sol.ytm - y) < Decimal("1e-12")

    # Prices near zero (1.0) and far above par (500.0) on a 10Y 8% bond
    b10 = _sheet(issue=date(2024, 1, 15), mat=date(2034, 1, 15))
    fl10 = build_cash_flows(b10, NONE_CAL)
    for target_p in (Decimal("1.0"), Decimal("500.0")):
        sol = yield_from_price(b10, fl10, target_p, date(2024, 1, 15))
        assert abs(sol.price_error_pct) < Decimal("1e-12")

    with pytest.raises(InvalidYieldError):
        price_from_yield(b10, fl10, Decimal("-2.0"), date(2024, 1, 15))


def test_full_week_holiday_adjustment() -> None:
    full_week = RuleCalendar(
        name="WEEK_CLOSED",
        valid_from=date(2024, 1, 1),
        valid_to=date(2026, 12, 31),
        holidays=frozenset(date(2024, 6, d) for d in range(10, 15)),  # Mon-Fri
    )
    assert get_adjuster(BusinessDayConvention.FOLLOWING).adjust(
        date(2024, 6, 10), full_week
    ) == date(2024, 6, 17)
    assert get_adjuster(BusinessDayConvention.PRECEDING).adjust(
        date(2024, 6, 14), full_week
    ) == date(2024, 6, 7)


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("empty.json", ""),
        ("nan.json", '{"issuer": "X", "face_value": NaN}'),
        ("inf.yaml", "issuer: X\nface_value: .inf\n"),
        ("unicode.json", '{"issuer": "bond-\u2603", "isin": "BAD"}'),
        ("huge.json", '{"issuer": "X", "face_value": "1e9999999999"}'),
    ],
)
def test_malformed_json_yaml_typed_errors(tmp_path: Path, filename: str, content: str) -> None:
    p = tmp_path / filename
    p.write_text(content, encoding="utf-8")
    with pytest.raises(BondForgeInputError):
        load_term_sheet(p)


def test_malformed_market_and_orderbook_csv_typed_errors(tmp_path: Path) -> None:
    m_empty = tmp_path / "m_empty.csv"
    m_empty.write_text("", encoding="utf-8")
    with pytest.raises(BondForgeInputError):
        load_market_snapshot(m_empty)

    ob_bad = tmp_path / "ob_bad.csv"
    ob_bad.write_text(
        "# isin=IN9900000013, settlement_date=2026-12-02, issue_lots=10\n"
        "investor_id,lots,bid_yield,timestamp\n"
        "A,-5,NaN,2026-12-01T10:00:00\n",
        encoding="utf-8",
    )
    with pytest.raises(BondForgeInputError):
        load_order_book_csv(ob_bad)


def test_degenerate_orderbooks_single_bid_and_equal_yields() -> None:
    sh = _sheet()
    fl = build_cash_flows(sh, NONE_CAL)
    t0 = datetime(2026, 12, 1, 9, 0, 0)

    # Single bid smaller than issue size
    ob1 = OrderBook(
        isin=sh.isin,
        settlement_date=date(2026, 12, 2),
        issue_lots=100,
        bids=[BidEntry(investor_id="ONLY", lots=40, bid_yield=Decimal("0.07"), timestamp=t0)],
    )
    bb1 = allocate_book(ob1, sh, fl)
    assert bb1.total_allotted_lots == 40

    # All equal yields
    ob_eq = OrderBook(
        isin=sh.isin,
        settlement_date=date(2026, 12, 2),
        issue_lots=50,
        bids=[
            BidEntry(investor_id=f"I{i}", lots=30, bid_yield=Decimal("0.075"), timestamp=t0)
            for i in range(4)
        ],
    )
    bb_eq = allocate_book(ob_eq, sh, fl)
    assert bb_eq.total_allotted_lots == 50


def test_out_of_sample_1000_generated_sheets_no_crash() -> None:
    cals = load_calendar_registry(CALENDARS_DIR)
    sheets = generate_random_term_sheets(1000, seed=2026)
    assert len(sheets) == 1000
    for sh in sheets:
        fl = build_cash_flows(sh, cals[sh.calendar])
        settle = sh.issue_date + timedelta(days=5)
        pr = price_from_yield(sh, fl, Decimal("0.07"), settle)
        assert pr.dirty_price > Decimal(0)


def test_invariant_registry_and_cli_invariants() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    assert len(INVARIANT_REGISTRY) >= 20
    for inv in INVARIANT_REGISTRY:
        file_part, func_part = inv.test_node_id.split("::", 1)
        test_file = repo_root / file_part
        assert test_file.is_file(), f"Missing test file for {inv.invariant_id}: {test_file}"
        assert f"def {func_part}" in test_file.read_text(encoding="utf-8"), (
            f"Missing test function {func_part} for {inv.invariant_id}"
        )

    runner = CliRunner()
    res = runner.invoke(app, ["invariants"])
    assert res.exit_code == 0
    assert "INV-01" in res.output
    assert "INV-20" in res.output
