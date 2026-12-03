"""Order-book Pydantic v2 models and zero-float CSV loader for EBP book-building."""

from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bondforge.io.loader import BondForgeInputError
from bondforge.io.schema import StrictDecimal, validate_isin


class AllotmentMode(StrEnum):
    """Book-building yield allotment pricing modes."""

    UNIFORM_YIELD = "uniform_yield"
    MULTIPLE_YIELD = "multiple_yield"


class TieBreakMode(StrEnum):
    """Tie-breaking rules at the marginal cut-off yield."""

    PRO_RATA = "pro_rata"
    TIME_PRIORITY = "time_priority"


class BidEntry(BaseModel):
    """Single investor bid in lots at a bid yield."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    investor_id: str = Field(min_length=1, max_length=64)
    lots: int = Field(gt=0)
    bid_yield: StrictDecimal = Field(ge=Decimal("-0.05"), le=Decimal("1.0"))
    timestamp: datetime

    @field_validator("investor_id")
    @classmethod
    def _strip_id(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("investor_id must not be blank")
        return s


class OrderBook(BaseModel):
    """Validated EBP order book for a bond issuance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    isin: str
    settlement_date: date
    issue_lots: int = Field(gt=0)
    green_shoe_lots: int = Field(default=0, ge=0)
    lot_size: StrictDecimal = Field(default=Decimal("100000"), gt=Decimal("0"))
    allotment_mode: AllotmentMode = AllotmentMode.UNIFORM_YIELD
    tie_break_mode: TieBreakMode = TieBreakMode.PRO_RATA
    bids: list[BidEntry] = Field(min_length=1)

    @field_validator("isin")
    @classmethod
    def _check_isin(cls, v: str) -> str:
        return validate_isin(v)


def load_order_book_csv(path: Path) -> OrderBook:
    """Load an EBP order-book CSV (with # key=value metadata header) using zero floats."""
    source = str(path)
    if not path.is_file():
        raise BondForgeInputError(source, "order-book CSV file does not exist")

    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise BondForgeInputError(source, f"unable to read order-book CSV: {exc}") from exc

    meta: dict[str, str] = {}
    csv_lines: list[str] = []
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            body = stripped[1:].strip()
            if "=" in body and not body.upper().startswith("ILLUSTRATIVE"):
                for part in body.split(","):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        meta[k.strip()] = v.strip()
            continue
        csv_lines.append(line)

    if not csv_lines:
        raise BondForgeInputError(source, "order-book CSV has no bid rows")

    bids: list[dict[str, object]] = []
    reader = csv.DictReader(csv_lines)
    for row_idx, row in enumerate(reader, start=1):
        try:
            bids.append(
                {
                    "investor_id": row["investor_id"],
                    "lots": int(row["lots"].strip()),
                    "bid_yield": Decimal(row["bid_yield"].strip()),
                    "timestamp": datetime.fromisoformat(row["timestamp"].strip()),
                }
            )
        except (KeyError, ValueError, InvalidOperation) as exc:
            raise BondForgeInputError(source, f"invalid bid row {row_idx}: {exc}") from exc

    try:
        payload: dict[str, object] = {
            "isin": meta["isin"],
            "settlement_date": date.fromisoformat(meta["settlement_date"]),
            "issue_lots": int(meta["issue_lots"]),
            "green_shoe_lots": int(meta.get("green_shoe_lots", "0")),
            "lot_size": Decimal(meta.get("lot_size", "100000")),
            "allotment_mode": meta.get("allotment_mode", AllotmentMode.UNIFORM_YIELD.value),
            "tie_break_mode": meta.get("tie_break_mode", TieBreakMode.PRO_RATA.value),
            "bids": bids,
        }
        return OrderBook.model_validate(payload)
    except (KeyError, ValueError, InvalidOperation, ValidationError) as exc:
        raise BondForgeInputError(source, f"order-book validation failed: {exc}") from exc
