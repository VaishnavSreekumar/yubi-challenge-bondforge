"""Seeded out-of-sample valid TermSheet generator for stress and fuzz testing."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    BusinessDayConvention,
    CouponType,
    DayCount,
    Frequency,
    OptionEntry,
    RedemptionEntry,
    StepRateEntry,
    StubType,
    TermSheet,
    compute_isin_check_digit,
)


def _make_valid_isin(idx: int) -> str:
    body = f"IN99{idx:07d}"
    return body + compute_isin_check_digit(body)


def generate_random_term_sheets(n: int, *, seed: int = 42) -> list[TermSheet]:
    """Generate n valid out-of-sample TermSheet objects across all conventions and structures."""
    rng = np.random.default_rng(seed)
    freqs = [Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY]
    dcs = [
        DayCount.THIRTY_360,
        DayCount.THIRTY_E_360,
        DayCount.THIRTY_E_360_ISDA,
        DayCount.ACT_360,
        DayCount.ACT_365F,
        DayCount.ACT_ACT_ICMA,
        DayCount.ACT_ACT_ISDA,
        DayCount.ACT_ACT_IN_CORP,
    ]
    bdcs = [
        BusinessDayConvention.UNADJUSTED,
        BusinessDayConvention.FOLLOWING,
        BusinessDayConvention.MODIFIED_FOLLOWING,
        BusinessDayConvention.PRECEDING,
        BusinessDayConvention.SEBI_CORP,
    ]
    cals = ["IN_MUMBAI", "US_NYSE", "TARGET", "NONE"]
    stubs = [
        StubType.SHORT_FIRST,
        StubType.LONG_FIRST,
        StubType.SHORT_LAST,
        StubType.LONG_LAST,
    ]

    sheets: list[TermSheet] = []
    for i in range(n):
        kind = int(rng.integers(0, 5))
        isin = _make_valid_isin(i)
        issue_year = int(rng.integers(2021, 2026))
        issue_month = int(rng.integers(1, 13))
        issue_day = int(rng.integers(1, 29))
        issue = date(issue_year, issue_month, issue_day)
        years = int(rng.integers(2, 12))
        mat = date(issue_year + years, issue_month, issue_day)

        freq = freqs[int(rng.integers(0, len(freqs)))]
        dc = dcs[int(rng.integers(0, len(dcs)))]
        bdc = bdcs[int(rng.integers(0, len(bdcs)))]
        cal = cals[int(rng.integers(0, len(cals)))]
        eom = bool(rng.integers(0, 2))
        stub = stubs[int(rng.integers(0, len(stubs)))]
        rate = DECIMAL_CONTEXT.divide(Decimal(int(rng.integers(100, 1500))), Decimal(10000))
        face = Decimal("100")

        calls: list[OptionEntry] = []
        if bool(rng.integers(0, 4)) and years >= 3:
            c_date = date(issue_year + 2, issue_month, issue_day)
            calls = [OptionEntry(date=c_date, price=Decimal("101.5"))]

        if kind == 0:  # fixed
            sheets.append(
                TermSheet(
                    issuer=f"GenFixed_{i}",
                    isin=isin,
                    currency="INR",
                    face_value=face,
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.FIXED,
                    coupon_rate=rate,
                    frequency=freq,
                    day_count=dc,
                    business_day_convention=bdc,
                    calendar=cal,
                    end_of_month=eom,
                    stub_type=stub,
                    call_schedule=calls,
                )
            )
        elif kind == 1:  # zero
            sheets.append(
                TermSheet(
                    issuer=f"GenZero_{i}",
                    isin=isin,
                    currency="INR",
                    face_value=face,
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.ZERO,
                    frequency=Frequency.ZERO,
                    day_count=DayCount.ACT_365F,
                    business_day_convention=bdc,
                    calendar=cal,
                )
            )
        elif kind == 2:  # step-up
            step_d = date(issue_year + 1, issue_month, issue_day)
            sheets.append(
                TermSheet(
                    issuer=f"GenStep_{i}",
                    isin=isin,
                    currency="INR",
                    face_value=face,
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.STEP_UP,
                    step_schedule=[
                        StepRateEntry(effective_date=issue, coupon_rate=rate),
                        StepRateEntry(effective_date=step_d, coupon_rate=rate + Decimal("0.005")),
                    ],
                    frequency=freq,
                    day_count=dc,
                    business_day_convention=bdc,
                    calendar=cal,
                    stub_type=stub,
                )
            )
        elif kind == 3:  # amortising
            r_mid = date(issue_year + 1, issue_month, issue_day)
            sheets.append(
                TermSheet(
                    issuer=f"GenAmort_{i}",
                    isin=isin,
                    currency="INR",
                    face_value=face,
                    issue_date=issue,
                    maturity_date=mat,
                    coupon_type=CouponType.AMORTISING,
                    coupon_rate=rate,
                    frequency=freq,
                    day_count=dc,
                    business_day_convention=bdc,
                    calendar=cal,
                    redemption_schedule=[
                        RedemptionEntry(date=r_mid, amount=Decimal("40")),
                        RedemptionEntry(date=mat, amount=Decimal("60")),
                    ],
                    stub_type=stub,
                )
            )
        else:  # discount-bill
            bill_days = int(rng.integers(30, 365))
            sheets.append(
                TermSheet(
                    issuer=f"GenBill_{i}",
                    isin=isin,
                    currency="INR",
                    face_value=face,
                    issue_date=issue,
                    maturity_date=issue + timedelta(days=bill_days),
                    coupon_type=CouponType.DISCOUNT_BILL,
                    frequency=Frequency.ZERO,
                    day_count=DayCount.ACT_365F,
                    business_day_convention=bdc,
                    calendar=cal,
                )
            )
    return sheets
