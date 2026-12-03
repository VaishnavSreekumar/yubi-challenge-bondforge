"""High-volume stress tests (1M chunked fastpath, 50k reference, 5k generated sheets)."""

from __future__ import annotations

import tracemalloc
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from bondforge.conventions.calendars import RuleCalendar, load_calendar_registry
from bondforge.fastpath.engine import price_batch
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.instruments.generator import generate_random_term_sheets
from bondforge.io.schema import BusinessDayConvention, CouponType, DayCount, Frequency, TermSheet
from bondforge.pricing.engine import price_from_yield

CALENDARS_DIR = Path(__file__).resolve().parents[1] / "data" / "calendars"
NONE_CAL = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))


@pytest.mark.stress
def test_stress_1m_chunked_fastpath_under_500mb() -> None:
    """Price 1,000,000 bonds via chunked fastpath keeping tracemalloc peak < 500 MB."""
    sheet = TermSheet(
        issuer="Stress_1M",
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
    n = 1_000_000
    sheets = [sheet] * n
    yields = np.full(n, 0.0695, dtype=np.float64)
    settle = date(2026, 12, 2)

    tracemalloc.start()
    res = price_batch(sheets, yields, settle, NONE_CAL, chunk_size=50_000)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    peak_mb = peak_bytes / (1024**2)
    print(f"\n[stress 1M chunked] peak_mb={peak_mb:.2f} MB")
    assert res.dirty_price.shape == (n,)
    assert res.fast_count == n
    assert peak_mb < 500.0


@pytest.mark.stress
def test_stress_50k_reference_engine() -> None:
    """Price 50,000 bonds through the Decimal reference engine without memory blow-up."""
    sheet = TermSheet(
        issuer="Stress_50k",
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
    flows = build_cash_flows(sheet, NONE_CAL)
    settle = date(2026, 12, 2)
    y = Decimal("0.0695")
    for _ in range(50_000):
        pr = price_from_yield(sheet, flows, y, settle)
    assert pr.clean_pct > Decimal("100")


@pytest.mark.stress
def test_stress_out_of_sample_5000_generated_sheets() -> None:
    """Generate and price 5,000 out-of-sample term sheets with zero crashes."""
    cals = load_calendar_registry(CALENDARS_DIR)
    sheets = generate_random_term_sheets(5000, seed=7)
    assert len(sheets) == 5000
    for sh in sheets:
        fl = build_cash_flows(sh, cals[sh.calendar])
        settle = sh.issue_date + timedelta(days=5)
        pr = price_from_yield(sh, fl, Decimal("0.07"), settle)
        assert pr.dirty_price > Decimal(0)
