"""Reproduce the Emaar Sukuk 2029 market-pricing case study with BondForge."""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from bondforge.conventions.calendars import load_calendar_registry
from bondforge.curves.spreads import g_spread, interpolate_yield_curve
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.loader import load_term_sheet
from bondforge.pricing.engine import price_from_yield, risk_measures, yield_from_price


ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "data" / "case_studies"
TERM_SHEET = CASE_DIR / "emaar_sukuk_2029.yaml"
QUOTE_FILE = CASE_DIR / "emaar_sukuk_2029_market_quote.csv"
TREASURY_FILE = CASE_DIR / "emaar_treasury_benchmark_2026-12-09.csv"
CALENDARS_DIR = ROOT / "data" / "calendars"
OUTPUT_FILE = ROOT / "artifacts" / "emaar_sukuk_case_study.json"


def read_csv_without_comments(path: Path) -> list[dict[str, str]]:
    """Read a case-study CSV while ignoring leading documentation comment lines."""
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(line for line in handle if not line.lstrip().startswith("#")))


def add_years(value: date, years: int) -> date:
    """Add whole years to a date, using the last valid day for leap-day inputs."""
    try:
        return value.replace(year=value.year + years)
    except ValueError:
        return value.replace(month=2, day=28, year=value.year + years)


def as_decimal(value: str) -> Decimal:
    """Parse financial inputs from CSV text without introducing binary floats."""
    return Decimal(value.strip())


def main() -> None:
    quote_rows = read_csv_without_comments(QUOTE_FILE)
    treasury_rows = read_csv_without_comments(TREASURY_FILE)
    if len(quote_rows) != 1:
        raise ValueError(f"Expected exactly one quote row, found {len(quote_rows)}")

    quote = quote_rows[0]
    quote_date = date.fromisoformat(quote["quote_date"])
    settlement_date = date.fromisoformat(quote["settlement_date"])
    clean_price_pct = as_decimal(quote["clean_price"])
    vendor_ytm = as_decimal(quote["yield_to_maturity"])

    sheet = load_term_sheet(TERM_SHEET)
    if sheet.isin != quote["isin"]:
        raise ValueError(f"Term-sheet ISIN {sheet.isin} does not match quote ISIN {quote['isin']}")

    calendars = load_calendar_registry(CALENDARS_DIR)
    calendar = calendars.get(sheet.calendar)
    if calendar is None:
        raise ValueError(f"Calendar {sheet.calendar!r} is not registered")
    cash_flows = build_cash_flows(sheet, calendar)

    solved = yield_from_price(sheet, cash_flows, clean_price_pct, settlement_date)
    repriced = price_from_yield(sheet, cash_flows, solved.ytm, settlement_date)
    risk = risk_measures(sheet, cash_flows, solved.ytm, settlement_date)

    treasury_points: list[tuple[date, Decimal]] = []
    for row in treasury_rows:
        if date.fromisoformat(row["date"]) != quote_date:
            raise ValueError("Treasury benchmark date must match the bond quote date")
        tenor_years = int(row["tenor_years"])
        benchmark_date = add_years(quote_date, tenor_years)
        treasury_points.append((benchmark_date, as_decimal(row["par_yield"])))

    benchmark_at_maturity = interpolate_yield_curve(treasury_points, sheet.maturity_date)
    spread = g_spread(sheet, solved.ytm, treasury_points)

    future_cash_flows = [
        {
            "scheduled_date": (flow.unadjusted_end or flow.accrual_end).isoformat(),
            "adjusted_payment_date": flow.pay_date.isoformat(),
            "coupon": str(flow.coupon),
            "principal": str(flow.principal),
            "total_cash_flow": str(flow.coupon + flow.principal),
        }
        for flow in cash_flows
        if (flow.unadjusted_end or flow.accrual_end) > settlement_date
    ]

    payload: dict[str, Any] = {
        "case_study": "Emaar Sukuk Limited Trust Certificates Series 4",
        "isin": sheet.isin,
        "currency": sheet.currency,
        "quote_date": quote_date.isoformat(),
        "settlement_date": settlement_date.isoformat(),
        "settlement_assumption": "T+2 assumed; not explicitly supplied by quote source",
        "source_quote": {
            "source": quote["source"],
            "bid_clean_price_pct": str(clean_price_pct),
            "vendor_bid_ytm_pct": str(vendor_ytm * Decimal(100)),
        },
        "bondforge_results": {
            "solved_ytm_pct": str(solved.ytm * Decimal(100)),
            "solver_method": solved.method,
            "solver_iterations": solved.iterations,
            "solver_price_error_pct": str(solved.price_error_pct),
            "clean_price_pct": str(repriced.clean_pct),
            "dirty_price_pct": str(repriced.dirty_pct),
            "accrued_interest": str(repriced.accrued_interest),
            "modified_duration": str(risk.modified_duration),
            "macaulay_duration": str(risk.macaulay_duration),
            "convexity": str(risk.convexity),
            "dv01_per_face_value": str(risk.dv01),
            "effective_duration": str(risk.effective_duration),
        },
        "treasury_benchmark": {
            "source": "U.S. Treasury Daily Treasury Par Yield Curve Rates",
            "date": quote_date.isoformat(),
            "inputs": [
                {"tenor_years": int(row["tenor_years"]), "par_yield_pct": str(as_decimal(row["par_yield"]) * Decimal(100))}
                for row in treasury_rows
            ],
            "interpolated_maturity_par_yield_pct": str(benchmark_at_maturity * Decimal(100)),
            "indicative_g_spread_bps": str(spread * Decimal(10000)),
            "warning": "Treasury inputs are par CMT yields, not zero-coupon spot rates; this is a G-spread proxy, not a Z-spread.",
        },
        "cash_flows": future_cash_flows,
        "methodology_limitations": [
            "Nasdaq Dubai listing is used for 17-Sep-2029 maturity, 17-Mar-2027 next distribution, 3.875% coupon, semi-annual frequency and 30/360.",
            "Public sources conflict by one day on issue/maturity dates and on 30/360 versus 30E/360; confirm the final pricing supplement before treating the schedule as contractual.",
            "The term-sheet issue_date is a coupon-cycle anchor for generating the remaining coupon schedule, not a verified statement of the original legal issue date.",
            "BondForge NONE calendar is weekend-only and does not contain official New York or London bank holidays.",
            "The quote is an indicative vendor bid, not an executed trade or official exchange closing price.",
            "Settlement date is assumed T+2 for this exercise.",
        ],
    }

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT_FILE.relative_to(ROOT)}")
    print(f"BondForge YTM: {solved.ytm * Decimal(100):.6f}%")
    print(f"Vendor bid YTM: {vendor_ytm * Decimal(100):.6f}%")
    print(f"Interpolated Treasury par yield: {benchmark_at_maturity * Decimal(100):.6f}%")
    print(f"Indicative G-spread: {spread * Decimal(10000):.2f} bps")
    print(f"Modified duration: {risk.modified_duration:.6f}")
    print(f"DV01 (per USD {sheet.face_value} face): {risk.dv01:.6f}")


if __name__ == "__main__":
    main()
