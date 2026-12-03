"""Market data ingestion (CSV/JSON) and deterministic data-quality reporting."""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from bondforge.io.loader import BondForgeInputError
from bondforge.io.schema import StrictDecimal


class QuoteType(StrEnum):
    """Supported market quote representations."""

    CLEAN_PRICE = "clean_price"
    YIELD = "yield"
    PAR_RATE = "par_rate"


class QuoteFlag(StrEnum):
    """Data-quality flags raised during market data ingestion."""

    STALE = "stale"
    NON_POSITIVE_PRICE = "non_positive_price"
    CROSSED_QUOTE = "crossed_quote"
    DUPLICATE_INSTRUMENT = "duplicate_instrument"


class MarketQuoteInput(BaseModel):
    """Validated market quote record (zero float)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    instrument_id: str = Field(min_length=1, max_length=64)
    quote_type: QuoteType
    value: StrictDecimal
    timestamp: datetime
    bid: StrictDecimal | None = None
    ask: StrictDecimal | None = None
    currency: str = Field(default="INR", min_length=3, max_length=3)
    source: str = Field(default="MARKET", min_length=1, max_length=64)

    @field_validator("instrument_id", "source")
    @classmethod
    def _strip_non_empty(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("field must not be blank")
        return s

    @field_validator("currency")
    @classmethod
    def _upper_ccy(cls, v: str) -> str:
        return v.strip().upper()


@dataclass(frozen=True, slots=True)
class FlaggedQuote:
    """Single quote paired with any QA flags detected on it."""

    quote: MarketQuoteInput
    flags: tuple[QuoteFlag, ...]


@dataclass(frozen=True, slots=True)
class MarketDataQAReport:
    """Deterministic data-quality summary for an ingested market quote batch."""

    as_of: datetime
    max_age_seconds: int
    total_quotes: int
    clean_quotes: int
    flagged_quotes: tuple[FlaggedQuote, ...]
    flag_counts: dict[QuoteFlag, int]


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """Ingested quotes (none silently dropped) paired with their QA report."""

    quotes: tuple[MarketQuoteInput, ...]
    qa_report: MarketDataQAReport


def _parse_csv_quotes(path: Path) -> list[dict[str, Any]]:
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        raise BondForgeInputError(str(path), "market data CSV is empty")
    reader = csv.DictReader(lines)
    rows: list[dict[str, Any]] = []
    for row_idx, row in enumerate(reader, start=1):
        try:
            item: dict[str, Any] = {
                "instrument_id": row["instrument_id"],
                "quote_type": row["quote_type"],
                "value": Decimal(row["value"].strip()),
                "timestamp": datetime.fromisoformat(row["timestamp"].strip()),
            }
            if row.get("bid") and row["bid"].strip():
                item["bid"] = Decimal(row["bid"].strip())
            if row.get("ask") and row["ask"].strip():
                item["ask"] = Decimal(row["ask"].strip())
            if row.get("currency") and row["currency"].strip():
                item["currency"] = row["currency"].strip()
            if row.get("source") and row["source"].strip():
                item["source"] = row["source"].strip()
            rows.append(item)
        except (KeyError, ValueError, InvalidOperation) as exc:
            raise BondForgeInputError(str(path), f"invalid CSV row {row_idx}: {exc}") from exc
    return rows


def _parse_json_quotes(path: Path) -> list[dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal, parse_int=int)
    except (json.JSONDecodeError, ValueError) as exc:
        raise BondForgeInputError(str(path), f"invalid JSON syntax: {exc}") from exc
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise BondForgeInputError(str(path), "JSON market data must be a list of quote objects")
    return raw


def evaluate_market_qa(
    quotes: list[MarketQuoteInput],
    *,
    as_of: datetime | None = None,
    max_age_seconds: int = 86400,
) -> MarketSnapshot:
    """Validate and flag stale, non-positive, crossed, and duplicate quotes."""
    if not quotes:
        raise BondForgeInputError("<quotes>", "market quote batch must not be empty")
    if max_age_seconds < 0:
        raise ValueError("max_age_seconds must be >= 0")

    effective_as_of = as_of if as_of is not None else max(q.timestamp for q in quotes)
    stale_cutoff = effective_as_of - timedelta(seconds=max_age_seconds)
    id_counts = Counter(q.instrument_id for q in quotes)

    flagged: list[FlaggedQuote] = []
    flag_counter: Counter[QuoteFlag] = Counter()
    clean_count = 0

    for q in quotes:
        q_flags: list[QuoteFlag] = []
        if q.timestamp < stale_cutoff:
            q_flags.append(QuoteFlag.STALE)
        if q.quote_type == QuoteType.CLEAN_PRICE and q.value <= Decimal(0):
            q_flags.append(QuoteFlag.NON_POSITIVE_PRICE)
        if q.bid is not None and q.ask is not None and q.bid > q.ask:
            q_flags.append(QuoteFlag.CROSSED_QUOTE)
        if id_counts[q.instrument_id] > 1:
            q_flags.append(QuoteFlag.DUPLICATE_INSTRUMENT)

        for fl in q_flags:
            flag_counter[fl] += 1
        if q_flags:
            flagged.append(FlaggedQuote(quote=q, flags=tuple(q_flags)))
        else:
            clean_count += 1

    report = MarketDataQAReport(
        as_of=effective_as_of,
        max_age_seconds=max_age_seconds,
        total_quotes=len(quotes),
        clean_quotes=clean_count,
        flagged_quotes=tuple(flagged),
        flag_counts={fl: flag_counter[fl] for fl in QuoteFlag if flag_counter[fl] > 0},
    )
    return MarketSnapshot(quotes=tuple(quotes), qa_report=report)


def load_market_snapshot(
    path: Path,
    *,
    as_of: datetime | None = None,
    max_age_seconds: int = 86400,
) -> MarketSnapshot:
    """Load CSV or JSON market quotes and return a MarketSnapshot with QA report."""
    if not path.is_file():
        raise BondForgeInputError(str(path), "market data file does not exist")

    ext = path.suffix.lower()
    if ext == ".csv":
        raw_rows = _parse_csv_quotes(path)
    elif ext == ".json":
        raw_rows = _parse_json_quotes(path)
    else:
        raise BondForgeInputError(str(path), f"unsupported extension {ext!r}; expected .csv/.json")

    try:
        parsed = [MarketQuoteInput.model_validate(row) for row in raw_rows]
    except Exception as exc:
        raise BondForgeInputError(str(path), f"quote validation failed: {exc}") from exc

    return evaluate_market_qa(parsed, as_of=as_of, max_age_seconds=max_age_seconds)
