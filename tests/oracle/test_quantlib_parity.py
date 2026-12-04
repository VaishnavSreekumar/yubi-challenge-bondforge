"""QuantLib differential oracle parity suite (coupon-date, mid-period, ex-coupon, near-coupon)."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import QuantLib as ql

from bondforge.conventions.calendars import RuleCalendar
from bondforge.conventions.daycount import DayCountContext, get_day_count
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
_TOL = 1e-8

_CONVENTIONS = [
    DayCount.ACT_ACT_ICMA,
    DayCount.THIRTY_360,
    DayCount.THIRTY_E_360,
    DayCount.THIRTY_E_360_ISDA,
    DayCount.ACT_365F,
    DayCount.ACT_360,
]

_ACTUAL_W_CONVENTIONS = {DayCount.ACT_ACT_ICMA, DayCount.ACT_365F, DayCount.ACT_360}


@pytest.fixture(autouse=True)
def _reset_ql_evaluation_date() -> Iterator[None]:
    saved = ql.Settings.instance().evaluationDate
    yield
    ql.Settings.instance().evaluationDate = saved


@pytest.fixture(scope="module")
def _parity_collector() -> Iterator[dict[str, Any]]:
    state: dict[str, Any] = {
        "tolerance": _TOL,
        "conventions": {},
        "ex_coupon_case": {},
        "excluded_conventions": {
            "ACT/ACT_IN_CORP": "no external oracle; verified by hand-computed tests",
            "sebi_corp": "no external oracle; verified by hand-computed tests",
        },
        "convention_notes": {
            "yield_day_counter": (
                "QuantLib yield/discounting uses ql.ActualActual(ql.ActualActual.ISMA, schedule) "
                "while accrued interest uses the bond's own day counter. All 6 conventions achieve "
                "< 1e-8 parity on coupon dates (w=1). Mid-period, ACT/ACT_ICMA, ACT/365F, and "
                "ACT/360 achieve full < 1e-8 parity; 30/360-family conventions satisfy the exact "
                "per-bond identities dirty_ours = dirty_ql * (1 + y/f)^(w_ql - w_ours) and "
                "D_ours = D_ql - (w_ql - w_ours)/f within < 1e-8."
            )
        },
        "disagreements": [],
    }
    yield state
    PARITY_OUT.parent.mkdir(parents=True, exist_ok=True)
    PARITY_OUT.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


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
    rng: np.random.Generator,
    issue: date,
    mat: date,
    idx: int,
    *,
    coupon_date_only: bool = False,
    near_coupon_only: bool = False,
) -> date:
    """Pick coupon-date, near-coupon (+/-5d), or general mid-period settlement dates."""
    if coupon_date_only:
        return date(issue.year + 1, issue.month, issue.day)
    if near_coupon_only or idx % 3 == 0:
        cpn_date = date(issue.year + 1, issue.month, issue.day)
        offset = int(rng.integers(-5, 6))
        if near_coupon_only and offset == 0:
            offset = 1
        cand = cpn_date + timedelta(days=offset)
    else:
        span = (mat - issue).days
        cand = issue + timedelta(days=int(rng.integers(1, max(2, span - 10))))
    return max(issue, min(cand, mat - timedelta(days=10)))


def _first_period_fractions(
    sheet: TermSheet,
    flows: Sequence[Any],
    settle: date,
) -> tuple[float, float, int]:
    """Return (w_ours, w_ql_actual, freq_int) computed independently for the first period."""
    future = [cf for cf in flows if (cf.unadjusted_end or cf.accrual_end) > settle]
    cf0 = future[0]
    p_start = cf0.unadjusted_start or cf0.accrual_start
    p_end = cf0.unadjusted_end or cf0.accrual_end
    f_int = {Frequency.ANNUAL: 1, Frequency.SEMI_ANNUAL: 2, Frequency.QUARTERLY: 4}[sheet.frequency]
    if settle <= p_start:
        return 1.0, 1.0, f_int
    dc_impl = get_day_count(sheet.day_count)
    ctx = DayCountContext()
    denom = dc_impl.year_fraction(p_start, p_end, ctx)
    w_ours = float(dc_impl.year_fraction(settle, p_end, ctx) / denom) if denom > 0 else 1.0
    act_denom = (p_end - p_start).days
    w_ql = (p_end - settle).days / act_denom if act_denom > 0 else 1.0
    return w_ours, w_ql, f_int


def _compare_200_bonds(
    dc: DayCount,
    seed: int,
    *,
    coupon_date_only: bool = False,
    near_coupon_only: bool = False,
) -> tuple[dict[str, float], dict[str, float], list[dict[str, Any]], dict[str, Any] | None]:
    freqs = [Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY]
    rng = np.random.default_rng(seed)
    max_errs = {
        "accrued_pct": 0.0,
        "clean_pct": 0.0,
        "dirty_pct": 0.0,
        "ytm": 0.0,
        "modified_duration": 0.0,
        "convexity": 0.0,
    }
    max_identity_res = {
        "dirty_pct_identity": 0.0,
        "macaulay_duration_identity": 0.0,
    }
    disagreements: list[dict[str, Any]] = []
    worst: dict[str, Any] | None = None
    worst_err = -1.0
    full_parity = coupon_date_only or (dc in _ACTUAL_W_CONVENTIONS)

    for idx in range(200):
        years = int(rng.integers(2, 4)) if idx % 2 == 0 else int(rng.integers(10, 26))
        freq = freqs[int(rng.integers(0, len(freqs)))]
        issue = date(2024, int(rng.integers(1, 13)), int(rng.integers(1, 29)))
        mat = date(issue.year + years, issue.month, issue.day)
        settle = _pick_settlement_date(
            rng,
            issue,
            mat,
            idx,
            coupon_date_only=coupon_date_only,
            near_coupon_only=near_coupon_only,
        )
        coupon_dec = DECIMAL_CONTEXT.divide(Decimal(int(rng.integers(100, 1400))), Decimal(10000))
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
        ql_bond_dc = _ql_daycount(dc, ql_sched)
        ql_yield_dc = ql.ActualActual(ql.ActualActual.ISMA, ql_sched)
        ql_bond = ql.FixedRateBond(0, 100.0, ql_sched, [float(coupon_dec)], ql_bond_dc)
        y_f = float(ytm_dec)

        ql_acc = ql_bond.accruedAmount(ql_settle)
        ql_clean = ql_bond.cleanPrice(y_f, ql_yield_dc, ql.Compounded, ql_f, ql_settle)
        ql_dirty = ql_bond.dirtyPrice(y_f, ql_yield_dc, ql.Compounded, ql_f, ql_settle)
        ql_ytm = ql_bond.bondYield(
            ql.BondPrice(float(bf_p.clean_pct), ql.BondPrice.Clean),
            ql_yield_dc,
            ql.Compounded,
            ql_f,
            ql_settle,
            1e-12,
            2000,
        )
        ql_mod_dur = ql.BondFunctions.duration(
            ql_bond, y_f, ql_yield_dc, ql.Compounded, ql_f, ql.Duration.Modified, ql_settle
        )
        ql_mac_dur = ql.BondFunctions.duration(
            ql_bond, y_f, ql_yield_dc, ql.Compounded, ql_f, ql.Duration.Macaulay, ql_settle
        )
        ql_conv = ql.BondFunctions.convexity(
            ql_bond, y_f, ql_yield_dc, ql.Compounded, ql_f, ql_settle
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

        if full_parity:
            for k, v in errs.items():
                if v > worst_err:
                    worst_err = v
                    worst = {
                        "convention": dc.value,
                        "idx": idx,
                        "metric": k,
                        "error": v,
                        "issue": issue.isoformat(),
                        "maturity": mat.isoformat(),
                        "settle": settle.isoformat(),
                        "freq": freq.value,
                        "coupon": str(coupon_dec),
                        "ytm": str(ytm_dec),
                    }
                if v >= _TOL and worst is not None:
                    disagreements.append(worst)
        else:
            w_ours, w_ql, f_int = _first_period_fractions(sheet, flows, settle)
            dw = w_ql - w_ours
            expected_dirty = ql_dirty * ((1.0 + y_f / f_int) ** dw)
            expected_mac = ql_mac_dur - (dw / f_int)
            dirty_id_err = abs(float(bf_p.dirty_pct) - expected_dirty)
            mac_id_err = abs(float(bf_r.macaulay_duration) - expected_mac)
            ql_clean_id_err = abs(ql_clean - (ql_dirty - ql_acc))
            bf_clean_id_err = abs(float(bf_p.clean_pct - (bf_p.dirty_pct - bf_p.accrued_pct)))

            max_identity_res["dirty_pct_identity"] = max(
                max_identity_res["dirty_pct_identity"], dirty_id_err
            )
            max_identity_res["macaulay_duration_identity"] = max(
                max_identity_res["macaulay_duration_identity"], mac_id_err
            )

            checks = {
                "accrued_pct": errs["accrued_pct"],
                "dirty_pct_identity": dirty_id_err,
                "macaulay_duration_identity": mac_id_err,
                "ql_clean_identity": ql_clean_id_err,
                "bf_clean_identity": bf_clean_id_err,
            }
            for k, v in checks.items():
                if v > worst_err:
                    worst_err = v
                    worst = {
                        "convention": dc.value,
                        "idx": idx,
                        "metric": k,
                        "error": v,
                        "w_ours": w_ours,
                        "w_ql": w_ql,
                        "issue": issue.isoformat(),
                        "maturity": mat.isoformat(),
                        "settle": settle.isoformat(),
                        "freq": freq.value,
                        "coupon": str(coupon_dec),
                        "ytm": str(ytm_dec),
                    }
                if v >= _TOL and worst is not None:
                    disagreements.append(worst)

    return max_errs, max_identity_res, disagreements, worst


@pytest.mark.oracle
@pytest.mark.parametrize("dc", _CONVENTIONS, ids=lambda dc: dc.value)
def test_quantlib_coupon_date_parity_by_convention(dc: DayCount) -> None:
    """On coupon dates (w=1), all 6 conventions match QuantLib < 1e-8 on all 6 metrics."""
    seed = 202600 + _CONVENTIONS.index(dc) * 1000
    max_errs, _, disagreements, worst = _compare_200_bonds(dc, seed, coupon_date_only=True)
    assert not disagreements, f"{dc.value} coupon-date parity failed; worst offender={worst}"
    assert all(v < _TOL for v in max_errs.values())


@pytest.mark.oracle
@pytest.mark.parametrize("dc", _CONVENTIONS, ids=lambda dc: dc.value)
def test_quantlib_parity_by_convention(dc: DayCount, _parity_collector: dict[str, Any]) -> None:
    """Mid-period parity: full < 1e-8 for ACT/*; exact w-adjustment identity for 30/360 family."""
    seed = 202612 + _CONVENTIONS.index(dc) * 1000
    max_errs, max_identity_res, disagreements, worst = _compare_200_bonds(dc, seed)
    if dc in _ACTUAL_W_CONVENTIONS:
        status = "full parity" if not disagreements else "fail"
        id_payload: dict[str, float] | None = None
    elif not disagreements:
        status = (
            "full parity after first-period convention adjustment "
            "(identity: dirty_ours = dirty_ql * (1 + y/f)^(w_ql - w_ours), "
            "D_ours = D_ql - (w_ql - w_ours)/f)"
        )
        id_payload = max_identity_res
    else:
        status = "fail"
        id_payload = max_identity_res

    _parity_collector["conventions"][dc.value] = {
        "count": 200,
        "max_identity_residual": id_payload,
        "max_error": max_errs,
        "status": status,
    }
    _parity_collector["disagreements"].extend(disagreements)
    assert not disagreements, f"{dc.value} mid-period parity failed; worst offender={worst}"


@pytest.mark.oracle
def test_quantlib_ex_coupon_parity(_parity_collector: dict[str, Any]) -> None:
    """Compare ACT/ACT_ICMA ex-dividend bond (10-day window) against QuantLib."""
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

    _parity_collector["ex_coupon_case"] = {
        "accrued_pct_error": ex_acc_err,
        "clean_pct_error": ex_clean_err,
        "status": "full parity" if (ex_acc_err < _TOL and ex_clean_err < _TOL) else "fail",
    }
    assert ex_acc_err < _TOL, f"ex-coupon accrued error={ex_acc_err}"
    assert ex_clean_err < _TOL, f"ex-coupon clean error={ex_clean_err}"


@pytest.mark.oracle
@pytest.mark.parametrize(
    "dc", [DayCount.ACT_ACT_ICMA, DayCount.ACT_365F, DayCount.ACT_360], ids=lambda dc: dc.value
)
def test_quantlib_mid_period_near_coupon_parity(dc: DayCount) -> None:
    """Compare 200 random actual-w bonds settled +/-5 days around coupon dates."""
    _, _, disagreements, worst = _compare_200_bonds(dc, seed=202699, near_coupon_only=True)
    assert not disagreements, f"{dc.value} near-coupon parity failed; worst offender={worst}"
