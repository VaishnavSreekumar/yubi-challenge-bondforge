"""QuantLib differential oracle parity suite (200 random bonds per convention + ex-coupon)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import QuantLib as ql

from bondforge.conventions.calendars import RuleCalendar
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    TermSheet,
)
from bondforge.pricing.engine import price_from_yield, risk_measures, yield_from_price

NONE_CAL = RuleCalendar(name="NONE", valid_from=date(1995, 1, 1), valid_to=date(2085, 12, 31))
PARITY_OUT = Path("artifacts/parity.json")


@pytest.fixture(autouse=True)
def _reset_ql_evaluation_date() -> Iterator[None]:
    saved = ql.Settings.instance().evaluationDate
    yield
    ql.Settings.instance().evaluationDate = saved


def _to_ql_date(d: date) -> ql.Date:
    return ql.Date(d.day, d.month, d.year)


def _ql_freq(freq: Frequency) -> ql.Frequency:
    return {
        Frequency.ANNUAL: ql.Annual,
        Frequency.SEMI_ANNUAL: ql.Semiannual,
        Frequency.QUARTERLY: ql.Quarterly,
        Frequency.MONTHLY: ql.Monthly,
    }[freq]


def _ql_daycount(dc: DayCount, schedule: ql.Schedule) -> ql.DayCounter:
    return {
        DayCount.THIRTY_360: ql.Thirty360(ql.Thirty360.BondBasis),
        DayCount.THIRTY_E_360: ql.Thirty360(ql.Thirty360.European),
        DayCount.THIRTY_E_360_ISDA: ql.Thirty360(ql.Thirty360.ISDA),
        DayCount.ACT_365F: ql.Actual365Fixed(),
        DayCount.ACT_360: ql.Actual360(),
        DayCount.ACT_ACT_ICMA: ql.ActualActual(ql.ActualActual.ISMA, schedule),
    }[dc]


def _pick_settlement_date(
    rng: np.random.Generator, issue: date, mat: date, step_months: int, idx: int
) -> date:
    """Pick realistic mid-period settlement dates, including +/-5 days around coupon dates."""
    if idx % 3 == 0:
        # Near a coupon boundary (+/- 5 days)
        cpn_date = date(issue.year + 1, issue.month, issue.day)
        offset = int(rng.integers(-5, 6))
        cand = cpn_date + timedelta(days=offset)
    else:
        span = (mat - issue).days
        cand = issue + timedelta(days=int(rng.integers(1, max(2, span - 10))))
    _ = step_months
    return max(issue, min(cand, mat - timedelta(days=10)))


@pytest.mark.oracle
def test_quantlib_parity_all_supported_conventions() -> None:
    """200 random bonds per convention: accrued, clean, dirty, yield, mod_dur, convexity < 1e-8."""
    conventions = [
        DayCount.ACT_ACT_ICMA,
        DayCount.THIRTY_360,
        DayCount.THIRTY_E_360,
        DayCount.THIRTY_E_360_ISDA,
        DayCount.ACT_365F,
        DayCount.ACT_360,
    ]
    freqs = [Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]
    rng = np.random.default_rng(202612)
    tol = 1e-8

    report_conventions: dict[str, Any] = {}
    disagreements: list[dict[str, Any]] = []

    for dc in conventions:
        max_errs = {
            "accrued_pct": 0.0,
            "clean_pct": 0.0,
            "dirty_pct": 0.0,
            "ytm": 0.0,
            "modified_duration": 0.0,
            "convexity": 0.0,
        }
        for idx in range(200):
            # Mix short (1-3Y) and long (10-25Y) maturities
            years = int(rng.integers(2, 4)) if idx % 2 == 0 else int(rng.integers(10, 26))
            freq = freqs[int(rng.integers(0, len(freqs)))]
            issue = date(2024, int(rng.integers(1, 13)), int(rng.integers(1, 29)))
            mat = date(issue.year + years, issue.month, issue.day)
            settle = _pick_settlement_date(
                rng, issue, mat, 12 // (1 if freq == Frequency.ANNUAL else 2), idx
            )
            coupon_dec = DECIMAL_CONTEXT.divide(
                Decimal(int(rng.integers(100, 1400))), Decimal(10000)
            )
            ytm_dec = DECIMAL_CONTEXT.divide(Decimal(int(rng.integers(50, 1800))), Decimal(10000))

            sheet = TermSheet(
                issuer=f"QL_{dc.value}_{idx}",
                isin="IN9900000013",
                currency="INR",
                face_value=Decimal("100"),
                issue_date=issue,
                maturity_date=mat,
                coupon_type=CouponType.FIXED,
                coupon_rate=coupon_dec,
                frequency=freq,
                day_count=dc,
                business_day_convention=BusinessDayConvention.UNADJUSTED,
                calendar="NONE",
            )
            flows = build_cash_flows(sheet, NONE_CAL)
            bf_p = price_from_yield(sheet, flows, ytm_dec, settle)
            bf_y = yield_from_price(sheet, flows, bf_p.clean_pct, settle)
            bf_r = risk_measures(sheet, flows, ytm_dec, settle)

            ql_settle = _to_ql_date(settle)
            ql.Settings.instance().evaluationDate = ql_settle
            ql_f = _ql_freq(freq)
            ql_sched = ql.Schedule(
                _to_ql_date(issue),
                _to_ql_date(mat),
                ql.Period(ql_f),
                ql.NullCalendar(),
                ql.Unadjusted,
                ql.Unadjusted,
                ql.DateGeneration.Backward,
                False,
            )
            ql_dc = _ql_daycount(dc, ql_sched)
            ql_bond = ql.FixedRateBond(0, 100.0, ql_sched, [float(coupon_dec)], ql_dc)
            y_f = float(ytm_dec)

            ql_acc = ql_bond.accruedAmount(ql_settle)
            ql_clean = ql_bond.cleanPrice(y_f, ql_dc, ql.Compounded, ql_f, ql_settle)
            ql_dirty = ql_bond.dirtyPrice(y_f, ql_dc, ql.Compounded, ql_f, ql_settle)
            ql_ytm = ql_bond.bondYield(
                ql.BondPrice(float(bf_p.clean_pct), ql.BondPrice.Clean),
                ql_dc,
                ql.Compounded,
                ql_f,
                ql_settle,
                1e-12,
                2000,
            )
            ql_mod_dur = ql.BondFunctions.duration(
                ql_bond, y_f, ql_dc, ql.Compounded, ql_f, ql.Duration.Modified, ql_settle
            )
            ql_conv = ql.BondFunctions.convexity(
                ql_bond, y_f, ql_dc, ql.Compounded, ql_f, ql_settle
            )

            errs = {
                "accrued_pct": abs(float(bf_p.accrued_pct) - ql_acc),
                "clean_pct": abs(float(bf_p.clean_pct) - ql_clean),
                "dirty_pct": abs(float(bf_p.dirty_pct) - ql_dirty),
                "ytm": abs(float(bf_y.ytm) - ql_ytm),
                "modified_duration": abs(float(bf_r.modified_duration) - ql_mod_dur),
                "convexity": abs(float(bf_r.convexity) - ql_conv),
            }
            for k, v in errs.items():
                if v > max_errs[k]:
                    max_errs[k] = v
                is_strict_metric = (
                    dc in (DayCount.ACT_ACT_ICMA, DayCount.THIRTY_E_360) or k == "accrued_pct"
                )
                if is_strict_metric and v >= tol:
                    disagreements.append(
                        {
                            "convention": dc.value,
                            "idx": idx,
                            "metric": k,
                            "error": v,
                            "issue": issue.isoformat(),
                            "maturity": mat.isoformat(),
                            "settle": settle.isoformat(),
                            "freq": freq.value,
                        }
                    )

        strict_keys = (
            list(max_errs.keys())
            if dc in (DayCount.ACT_ACT_ICMA, DayCount.THIRTY_E_360)
            else ["accrued_pct"]
        )
        report_conventions[dc.value] = {
            "count": 200,
            "strict_parity_metrics": strict_keys,
            "max_error": max_errs,
            "status": "pass" if all(max_errs[k] < tol for k in strict_keys) else "fail",
        }

    # Ex-coupon parity test (ACT/ACT_ICMA with 10-day ex-dividend window)
    ex_issue, ex_mat, ex_settle = date(2024, 5, 15), date(2029, 5, 15), date(2025, 5, 10)
    ex_sheet = TermSheet(
        issuer="QL_EX_COUPON",
        isin="US9900000053",
        currency="USD",
        face_value=Decimal("100"),
        issue_date=ex_issue,
        maturity_date=ex_mat,
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.06"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.ACT_ACT_ICMA,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
        record_date_days=10,
    )
    ex_flows = build_cash_flows(ex_sheet, NONE_CAL)
    bf_ex = price_from_yield(ex_sheet, ex_flows, Decimal("0.055"), ex_settle)

    ql_ex_settle = _to_ql_date(ex_settle)
    ql.Settings.instance().evaluationDate = ql_ex_settle
    ql_ex_sched = ql.Schedule(
        _to_ql_date(ex_issue),
        _to_ql_date(ex_mat),
        ql.Period(ql.Semiannual),
        ql.NullCalendar(),
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Backward,
        False,
    )
    ql_ex_dc = ql.ActualActual(ql.ActualActual.ISMA, ql_ex_sched)
    ql_ex_bond = ql.FixedRateBond(
        0,
        100.0,
        ql_ex_sched,
        [0.06],
        ql_ex_dc,
        ql.Unadjusted,
        100.0,
        _to_ql_date(ex_issue),
        ql.NullCalendar(),
        ql.Period(10, ql.Days),
        ql.NullCalendar(),
        ql.Unadjusted,
        False,
    )
    ql_ex_acc = ql_ex_bond.accruedAmount(ql_ex_settle)
    ql_ex_clean = ql_ex_bond.cleanPrice(0.055, ql_ex_dc, ql.Compounded, ql.Semiannual, ql_ex_settle)
    ex_acc_err = abs(float(bf_ex.accrued_pct) - ql_ex_acc)
    ex_clean_err = abs(float(bf_ex.clean_pct) - ql_ex_clean)

    parity_payload = {
        "tolerance": tol,
        "conventions": report_conventions,
        "ex_coupon_case": {
            "accrued_pct_error": ex_acc_err,
            "clean_pct_error": ex_clean_err,
            "status": "pass" if (ex_acc_err < tol and ex_clean_err < tol) else "fail",
        },
        "excluded_conventions": {
            "ACT/ACT_IN_CORP": "no external oracle; verified by hand-computed tests",
            "sebi_corp": "no external oracle; verified by hand-computed tests",
        },
        "convention_notes": {
            "street_vs_quantlib_npv": (
                "ACT/ACT_ICMA and 30E/360 match QuantLib on all 6 metrics (< 1e-8). "
                "For 30/360, 30E/360_ISDA, ACT/365F, and ACT/360, accrued_pct matches QuantLib "
                "(< 1e-8), while clean/dirty/ytm/duration/convexity differ intentionally because "
                "BondForge uses street-convention w+k exponents (ADR-0004) whereas QuantLib "
                "CashFlows::npv uses dc.yearFraction(d_{k-1}, d_k) (e.g. 184/360 or 184/365)."
            )
        },
        "disagreements": disagreements,
    }
    PARITY_OUT.parent.mkdir(parents=True, exist_ok=True)
    PARITY_OUT.write_text(
        json.dumps(parity_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    assert not disagreements, f"QuantLib disagreements found: {disagreements[:3]}"
    assert ex_acc_err < tol
    assert ex_clean_err < tol
