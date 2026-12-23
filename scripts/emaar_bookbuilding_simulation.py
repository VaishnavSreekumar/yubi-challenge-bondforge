"""Run a hypothetical BondForge book-building simulation for a 5-year Emaar Sukuk."""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from bondforge.conventions.calendars import load_calendar_registry
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.loader import load_term_sheet
from bondforge.pricing.engine import price_from_yield

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "data" / "case_studies"
TERM_SHEET = CASE_DIR / "emaar_new_sukuk_2027.yaml"
DEMAND_FILE = CASE_DIR / "emaar_bookbuilding_demand.csv"
CALENDARS_DIR = ROOT / "data" / "calendars"
OUTPUT_FILE = ROOT / "artifacts" / "emaar_bookbuilding_simulation.json"

ISSUE_SIZE_USD_MN = Decimal("500")
MINIMUM_COVERAGE = Decimal("1.50")
ISSUE_FEE_RATE = Decimal("0.01")


def read_demand() -> list[dict[str, str]]:
    """Read synthetic demand rows, skipping the explanatory comment."""
    with DEMAND_FILE.open("r", encoding="utf-8", newline="") as handle:
        lines = (line for line in handle if not line.lstrip().startswith("#"))
        return list(csv.DictReader(lines))


def dec(value: str) -> Decimal:
    """Parse CSV inputs without binary floating-point conversion."""
    return Decimal(value.strip())


def main() -> None:
    rows = read_demand()
    if not rows:
        raise ValueError("Demand file is empty")

    sheet = load_term_sheet(TERM_SHEET)
    calendars = load_calendar_registry(CALENDARS_DIR)
    calendar = calendars.get(sheet.calendar)
    if calendar is None:
        raise ValueError(f"Calendar {sheet.calendar!r} is not registered")

    cash_flows = build_cash_flows(sheet, calendar)
    coupon_rate = sheet.coupon_rate
    if coupon_rate is None:
        raise ValueError("The illustrative Sukuk term sheet must define a coupon rate")

    outcomes: list[dict[str, Any]] = []

    for row in rows:
        yield_rate = dec(row["yield_pct"])
        order_components = {
            key: dec(row[key])
            for key in (
                "sovereign_wealth",
                "asset_managers",
                "banks_private_banks",
                "islamic_funds",
            )
        }
        total_orders = sum(order_components.values(), Decimal("0"))
        coverage = total_orders / ISSUE_SIZE_USD_MN
        price = price_from_yield(sheet, cash_flows, yield_rate, sheet.issue_date)
        gross_proceeds = ISSUE_SIZE_USD_MN * price.clean_pct / Decimal("100")
        net_proceeds = gross_proceeds * (Decimal("1") - ISSUE_FEE_RATE)

        outcomes.append(
            {
                "yield_pct": str(yield_rate * Decimal("100")),
                "orders_usd_mn": str(total_orders),
                "book_cover": str(coverage),
                "issue_price_per_100": str(price.clean_pct),
                "gross_proceeds_usd_mn": str(gross_proceeds),
                "net_proceeds_after_1pct_fee_usd_mn": str(net_proceeds),
                "order_components_usd_mn": {
                    key: str(value) for key, value in order_components.items()
                },
                "coverage_met": coverage >= MINIMUM_COVERAGE,
            }
        )

    clearing = next(
        (item for item in outcomes if item["coverage_met"]),
        None,
    )
    payload: dict[str, Any] = {
        "simulation": "Hypothetical Emaar 5-year USD Sukuk book-building",
        "illustrative_only": True,
        "issue_size_usd_mn": str(ISSUE_SIZE_USD_MN),
        "minimum_book_cover": str(MINIMUM_COVERAGE),
        "issue_fee_rate_pct": str(ISSUE_FEE_RATE * Decimal("100")),
        "term_sheet": {
            "issue_date": sheet.issue_date.isoformat(),
            "maturity_date": sheet.maturity_date.isoformat(),
            "coupon_rate_pct": str(coupon_rate * Decimal("100")),
            "frequency": sheet.frequency.value,
            "day_count": sheet.day_count.value,
        },
        "synthetic_demand_curve": outcomes,
        "selected_clearing_point": clearing,
        "warning": (
            "Investor-type orders are synthetic training assumptions, not actual "
            "investor indications, orders, market soundings or a live syndicate book."
        ),
    }

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    if clearing is None:
        print("No yield point achieved the minimum book coverage.")
        return

    print(f"Wrote {OUTPUT_FILE.relative_to(ROOT)}")
    print(
        "Selected yield: "
        f"{Decimal(clearing['yield_pct']):.4f}% "
        f"at {Decimal(clearing['book_cover']):.2f}x book cover"
    )
    print(
        "BondForge clean price: "
        f"{Decimal(clearing['issue_price_per_100']):.6f} per 100"
    )
    print(
        "Net proceeds after 1% fees: "
        f"USD {Decimal(clearing['net_proceeds_after_1pct_fee_usd_mn']):.3f}m"
    )


if __name__ == "__main__":
    main()
