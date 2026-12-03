"""Zero-float CSV loader for illustrative or live market quotes."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bondforge.io.loader import BondForgeInputError


@dataclass(frozen=True, slots=True)
class MarketQuote:
    """Single bond market quote row."""

    isin: str
    quote_date: date
    settlement_date: date
    clean_price: Decimal
    yield_to_maturity: Decimal
    currency: str
    source: str


def load_market_quotes(path: Path) -> dict[str, MarketQuote]:
    """Load market quotes CSV keyed by ISIN with zero float conversions."""
    source = str(path)
    if not path.is_file():
        raise BondForgeInputError(source, "market_quotes.csv file does not exist")

    try:
        lines = [
            line
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    except OSError as exc:
        raise BondForgeInputError(source, f"unable to read market quotes: {exc}") from exc

    if not lines:
        raise BondForgeInputError(source, "market quotes CSV is empty")

    reader = csv.DictReader(lines)
    quotes: dict[str, MarketQuote] = {}
    for row_num, row in enumerate(reader, start=1):
        try:
            isin = (row["isin"] or "").strip().upper()
            q_date = date.fromisoformat((row["quote_date"] or "").strip())
            s_date = date.fromisoformat((row["settlement_date"] or "").strip())
            clean = Decimal((row["clean_price"] or "").strip())
            ytm = Decimal((row["yield_to_maturity"] or "").strip())
            ccy = (row["currency"] or "").strip().upper()
            src = (row["source"] or "").strip()
        except (KeyError, ValueError, InvalidOperation) as exc:
            raise BondForgeInputError(source, f"invalid quote row {row_num}: {exc}") from exc

        if not clean.is_finite() or not ytm.is_finite():
            raise BondForgeInputError(source, f"non-finite numeric value at row {row_num}")
        quotes[isin] = MarketQuote(
            isin=isin,
            quote_date=q_date,
            settlement_date=s_date,
            clean_price=clean,
            yield_to_maturity=ytm,
            currency=ccy,
            source=src,
        )
    return quotes
