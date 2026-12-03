"""Tests for market data QA, zero-curve bootstrapping, interpolation, locality, and spreads."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from bondforge.conventions.calendars import RuleCalendar
from bondforge.curves.bootstrap import (
    CalibrationInstrument,
    CurveConvergenceError,
    InterpolationMethod,
    ZeroCurve,
    bootstrap_zero_curve,
    continuous_to_periodic,
    periodic_to_continuous,
)
from bondforge.curves.spreads import g_spread, i_spread, pv_on_curve, z_spread
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.market import (
    MarketQuoteInput,
    QuoteFlag,
    QuoteType,
    evaluate_market_qa,
    load_market_snapshot,
)
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    OptionEntry,
    TermSheet,
)
from bondforge.pricing.engine import price_from_yield

NONE_CAL = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))


def _make_bond(
    isin: str,
    issue: date,
    maturity: date,
    coupon_rate: Decimal,
    *,
    freq: Frequency = Frequency.SEMI_ANNUAL,
    dc: DayCount = DayCount.ACT_ACT_ICMA,
    ctype: CouponType = CouponType.FIXED,
    calls: list[OptionEntry] | None = None,
) -> TermSheet:
    return TermSheet(
        issuer="Curve Test",
        isin=isin,
        currency="INR",
        face_value=Decimal("100"),
        issue_date=issue,
        maturity_date=maturity,
        coupon_type=ctype,
        coupon_rate=coupon_rate if ctype != CouponType.ZERO else None,
        frequency=freq if ctype != CouponType.ZERO else Frequency.ZERO,
        day_count=dc,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        call_schedule=calls or [],
    )


def test_market_qa_flags_without_dropping() -> None:
    t0 = datetime(2026, 12, 1, 10, 0, 0)
    quotes = [
        MarketQuoteInput(
            instrument_id="IN9900000013",
            quote_type=QuoteType.CLEAN_PRICE,
            value=Decimal("101.25"),
            timestamp=t0,
            bid=Decimal("101.20"),
            ask=Decimal("101.30"),
        ),
        MarketQuoteInput(
            instrument_id="IN9900000021",
            quote_type=QuoteType.CLEAN_PRICE,
            value=Decimal("-5.00"),
            timestamp=datetime(2026, 11, 25, 10, 0, 0),
        ),
        MarketQuoteInput(
            instrument_id="IN9900000039",
            quote_type=QuoteType.YIELD,
            value=Decimal("0.075"),
            timestamp=t0,
            bid=Decimal("0.080"),
            ask=Decimal("0.070"),
        ),
        MarketQuoteInput(
            instrument_id="IN9900000039",
            quote_type=QuoteType.YIELD,
            value=Decimal("0.076"),
            timestamp=t0,
        ),
    ]
    snap = evaluate_market_qa(quotes, as_of=t0, max_age_seconds=86400)
    assert snap.qa_report.total_quotes == 4
    assert len(snap.quotes) == 4  # never silently drops rows
    assert snap.qa_report.clean_quotes == 1
    assert snap.qa_report.flag_counts[QuoteFlag.STALE] == 1
    assert snap.qa_report.flag_counts[QuoteFlag.NON_POSITIVE_PRICE] == 1
    assert snap.qa_report.flag_counts[QuoteFlag.CROSSED_QUOTE] == 1
    assert snap.qa_report.flag_counts[QuoteFlag.DUPLICATE_INSTRUMENT] == 2


def test_load_market_snapshot_csv_and_json(tmp_path: Path) -> None:
    csv_p = tmp_path / "quotes.csv"
    csv_p.write_text(
        "instrument_id,quote_type,value,timestamp\n"
        "IN9900000013,par_rate,0.0718,2026-12-01T10:00:00\n",
        encoding="utf-8",
    )
    json_p = tmp_path / "quotes.json"
    json_p.write_text(
        '[{"instrument_id": "IN9900000013", "quote_type": "par_rate", '
        '"value": 0.0718, "timestamp": "2026-12-01T10:00:00"}]',
        encoding="utf-8",
    )
    s_csv = load_market_snapshot(csv_p)
    s_json = load_market_snapshot(json_p)
    assert s_csv.quotes[0].value == Decimal("0.0718")
    assert s_json.quotes[0].value == Decimal("0.0718")


def _sample_calibration_set(curve_date: date) -> list[CalibrationInstrument]:
    return [
        CalibrationInstrument(
            _make_bond(
                "IN9900000013",
                curve_date,
                date(2025, 1, 15),
                Decimal("0"),
                ctype=CouponType.ZERO,
                dc=DayCount.ACT_365F,
            ),
            QuoteType.YIELD,
            Decimal("0.0620"),
        ),
        CalibrationInstrument(
            _make_bond("IN9900000021", curve_date, date(2026, 1, 15), Decimal("0.0650")),
            QuoteType.PAR_RATE,
            Decimal("0.0650"),
        ),
        CalibrationInstrument(
            _make_bond("IN9900000039", curve_date, date(2027, 1, 15), Decimal("0.0680")),
            QuoteType.PAR_RATE,
            Decimal("0.0680"),
        ),
        CalibrationInstrument(
            _make_bond("IN9900000047", curve_date, date(2029, 1, 15), Decimal("0.0710")),
            QuoteType.PAR_RATE,
            Decimal("0.0710"),
        ),
    ]


@pytest.mark.parametrize("interp", list(InterpolationMethod))
def test_bootstrap_reprices_all_inputs_and_positive_dfs(interp: InterpolationMethod) -> None:
    curve_date = date(2024, 1, 15)
    cal_set = _sample_calibration_set(curve_date)
    curve = bootstrap_zero_curve(curve_date, cal_set, NONE_CAL, interpolation=interp)

    # Every input repriced within 1e-10
    for item in cal_set:
        sheet = (
            item.sheet.model_copy(update={"coupon_rate": item.quote_value})
            if item.quote_type == QuoteType.PAR_RATE
            else item.sheet
        )
        flows = build_cash_flows(sheet, NONE_CAL)
        pv_res = pv_on_curve(sheet, flows, curve, curve_date)
        expected_clean = (
            Decimal("100")
            if item.quote_type == QuoteType.PAR_RATE
            else price_from_yield(sheet, flows, item.quote_value, curve_date).clean_pct
        )
        assert abs(pv_res.clean_pct - expected_clean) < Decimal("1e-10")

    # Positive forwards => DF in (0, 1] and strictly decreasing
    prev_df = Decimal(1)
    for m in range(3, 60, 3):
        ay, am = divmod((curve_date.month - 1) + m, 12)
        d = date(curve_date.year + ay, am + 1, 15)
        df = curve.df(d)
        assert Decimal(0) < df <= Decimal(1)
        assert df < prev_df
        prev_df = df

    # Monotone cubic preserves positive forwards from positive input forwards
    if interp == InterpolationMethod.MONOTONE_CUBIC_LOG_DF:
        for d1, d2 in [
            (date(2024, 4, 15), date(2024, 10, 15)),
            (date(2025, 4, 15), date(2025, 10, 15)),
            (date(2027, 4, 15), date(2028, 4, 15)),
        ]:
            assert curve.forward_rate(d1, d2) > Decimal(0)


def test_negative_rate_bootstrap_reprices_with_positive_df() -> None:
    curve_date = date(2024, 1, 15)
    cal_set = [
        CalibrationInstrument(
            _make_bond(
                "IN9900000013",
                curve_date,
                date(2025, 1, 15),
                Decimal("0"),
                ctype=CouponType.ZERO,
                dc=DayCount.ACT_365F,
            ),
            QuoteType.YIELD,
            Decimal("-0.0050"),
        ),
        CalibrationInstrument(
            _make_bond("IN9900000021", curve_date, date(2026, 1, 15), Decimal("0.0100")),
            QuoteType.YIELD,
            Decimal("-0.0030"),
        ),
    ]
    curve = bootstrap_zero_curve(curve_date, cal_set, NONE_CAL)
    for item in cal_set:
        flows = build_cash_flows(item.sheet, NONE_CAL)
        assert curve.df(item.sheet.maturity_date) > Decimal(0)
        pv_res = pv_on_curve(item.sheet, flows, curve, curve_date)
        expected = price_from_yield(item.sheet, flows, item.quote_value, curve_date).clean_pct
        assert abs(pv_res.clean_pct - expected) < Decimal("1e-10")


@pytest.mark.parametrize(
    "interp",
    [InterpolationMethod.LINEAR_ZERO, InterpolationMethod.LOG_LINEAR_DF],
)
def test_sequential_locality_invariant(interp: InterpolationMethod) -> None:
    """Bumping instrument k by 1bp leaves nodes < T_k bit-identical and earlier region unchanged."""
    curve_date = date(2024, 1, 15)
    base_set = _sample_calibration_set(curve_date)
    bumped_set = list(base_set)
    # Bump instrument k=2 (maturing 2027-01-15) by +1bp
    bumped_set[2] = CalibrationInstrument(
        bumped_set[2].sheet,
        bumped_set[2].quote_type,
        DECIMAL_CONTEXT.add(bumped_set[2].quote_value, Decimal("0.0001")),
    )

    c_base = bootstrap_zero_curve(curve_date, base_set, NONE_CAL, interpolation=interp)
    c_bump = bootstrap_zero_curve(curve_date, bumped_set, NONE_CAL, interpolation=interp)

    # Nodes 0, 1, 2 (t=0, T_0, T_1) must be bit-identical
    assert c_base.zero_rates[:3] == c_bump.zero_rates[:3]
    assert c_base.log_dfs[:3] == c_bump.log_dfs[:3]
    # Node 3 (T_2, the bumped instrument) must move
    assert c_base.zero_rates[3] != c_bump.zero_rates[3]
    # Interpolated values at dates <= T_1 (2026-01-15) must be bit-identical
    for probe in (date(2024, 7, 15), date(2025, 7, 15), date(2026, 1, 15)):
        assert c_base.df(probe) == c_bump.df(probe)


def test_icma_curve_equivalence_and_act365f_difference() -> None:
    """Verify exact equivalence when curve DFs match (1+y/f)^(-n_i), vs ACT/365F flat curve.

    Why the ACT/365F flat curve differs:
      Under ACT/ACT_ICMA on a regular semi-annual bond, each coupon period has exponent n_i=1,2,...
      regardless of whether the half-year has 181, 182, 183, or 184 actual days.
      A flat continuous ACT/365F curve discounts by exp(-r_cont * (actual_days / 365)), which
      weights 181-day vs 184-day periods differently than exact integer semi-annual periods.
    """
    issue = date(2024, 5, 15)
    maturity = date(2027, 5, 15)
    y = Decimal("0.0640")
    sheet = _make_bond("IN9900000013", issue, maturity, Decimal("0.0600"))
    flows = build_cash_flows(sheet, NONE_CAL)
    p_phase3 = price_from_yield(sheet, flows, y, issue)

    # 1. Exact DF-matched curve: DF(d_i) = (1 + y/2)^(-n_i)
    base = DECIMAL_CONTEXT.add(Decimal(1), DECIMAL_CONTEXT.divide(y, Decimal(2)))
    node_dates = [cf.pay_date for cf in flows]
    node_dfs = [DECIMAL_CONTEXT.power(base, Decimal(-(i + 1))) for i in range(len(flows))]
    matched_curve = ZeroCurve.from_discount_factors(issue, node_dates, node_dfs)

    p_curve = pv_on_curve(sheet, flows, matched_curve, issue, z_spread_val=Decimal(0))
    assert abs(p_curve.clean_pct - p_phase3.clean_pct) < Decimal("1e-12")

    # 2. Flat ACT/365F curve at r_cont = periodic_to_continuous(y, 2) gives a different price
    r_cont = periodic_to_continuous(y, 2)
    assert abs(continuous_to_periodic(r_cont, 2) - y) < Decimal("1e-30")
    flat_act365_curve = ZeroCurve.from_zero_rates(issue, node_dates, [r_cont] * len(node_dates))
    p_flat = pv_on_curve(sheet, flows, flat_act365_curve, issue)
    assert abs(p_flat.clean_pct - p_phase3.clean_pct) > Decimal("1e-6")


def test_z_g_i_spreads() -> None:
    curve_date = date(2024, 1, 15)
    curve = bootstrap_zero_curve(curve_date, _sample_calibration_set(curve_date), NONE_CAL)
    sheet = _make_bond("IN9900000047", curve_date, date(2028, 1, 15), Decimal("0.0800"))
    flows = build_cash_flows(sheet, NONE_CAL)

    target_z = Decimal("0.0125")  # 125 bps continuous Z-spread
    priced = pv_on_curve(sheet, flows, curve, curve_date, z_spread_val=target_z)
    solved_z = z_spread(sheet, flows, curve, priced.clean_pct, curve_date)
    assert abs(solved_z.ytm - target_z) < Decimal("1e-12")

    gov_pts = [(date(2026, 1, 15), Decimal("0.0650")), (date(2030, 1, 15), Decimal("0.0730"))]
    gs = g_spread(sheet, Decimal("0.0820"), gov_pts)
    # 2028-01-15 is halfway between 2026-01-15 (731 days) and 2030-01-15 (1461 days)
    assert Decimal("0.012") < gs < Decimal("0.014")

    isp = i_spread(sheet, Decimal("0.0820"), curve)
    assert isp > Decimal(0)


def test_monotone_cubic_non_locality_demonstration() -> None:
    """Demonstrate that monotone_cubic_log_df is non-local: bumping T_2 shifts earlier region."""
    curve_date = date(2024, 1, 15)
    base_set = _sample_calibration_set(curve_date)
    bumped_set = list(base_set)
    # Bump final 5Y instrument (index 3, maturing 2029-01-15) by +50bp
    bumped_set[3] = CalibrationInstrument(
        bumped_set[3].sheet,
        bumped_set[3].quote_type,
        DECIMAL_CONTEXT.add(bumped_set[3].quote_value, Decimal("0.0050")),
    )
    c_base = bootstrap_zero_curve(
        curve_date, base_set, NONE_CAL, interpolation=InterpolationMethod.MONOTONE_CUBIC_LOG_DF
    )
    c_bump = bootstrap_zero_curve(
        curve_date, bumped_set, NONE_CAL, interpolation=InterpolationMethod.MONOTONE_CUBIC_LOG_DF
    )
    assert c_base.sweeps_used >= 1
    assert c_base.max_reprice_residual < Decimal("1e-13")
    # Midpoint in [2026-01-15, 2027-01-15] (before bumped 2029-01-15) moves due to tangent shift
    assert c_base.df(date(2026, 7, 15)) != c_bump.df(date(2026, 7, 15))


def test_adversarial_bootstrap_converges_or_raises_typed_error() -> None:
    """Steep inverted curve + near-duplicate maturity must converge <1e-10 or raise typed error."""
    curve_date = date(2024, 1, 15)
    adv_set = [
        CalibrationInstrument(
            _make_bond("IN9900000013", curve_date, date(2025, 1, 15), Decimal("0.1400")),
            QuoteType.PAR_RATE,
            Decimal("0.1400"),
        ),
        CalibrationInstrument(
            _make_bond("IN9900000021", curve_date, date(2025, 1, 20), Decimal("0.0400")).model_copy(
                update={"stub_type": "short_first"}
            ),
            QuoteType.PAR_RATE,
            Decimal("0.0400"),
        ),
        CalibrationInstrument(
            _make_bond("IN9900000039", curve_date, date(2027, 1, 15), Decimal("0.0250")),
            QuoteType.PAR_RATE,
            Decimal("0.0250"),
        ),
    ]
    try:
        curve = bootstrap_zero_curve(
            curve_date,
            adv_set,
            NONE_CAL,
            interpolation=InterpolationMethod.MONOTONE_CUBIC_LOG_DF,
            max_sweeps=15,
        )
        for item in adv_set:
            s = item.sheet.model_copy(update={"coupon_rate": item.quote_value})
            fl = build_cash_flows(s, NONE_CAL)
            pv_res = pv_on_curve(s, fl, curve, curve_date)
            assert abs(pv_res.clean_pct - Decimal("100")) < Decimal("1e-10")
    except CurveConvergenceError:
        pass
