"""Pydantic v2 term-sheet schema with strict Decimal precision and financial invariants."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)

_ISIN_PATTERN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_ISIN_BODY_PATTERN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}$")
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


def _parse_strict_decimal(value: Any) -> Decimal:
    """Reject Python float inputs and parse int/str/Decimal into Decimal."""
    if isinstance(value, float):
        raise ValueError(
            "float values are forbidden in reference Decimal fields; use str or Decimal"
        )
    if isinstance(value, bool):
        raise ValueError("bool is not a valid Decimal value")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("non-finite Decimal values (NaN/Inf) are forbidden")
        return value
    if isinstance(value, (int, str)):
        try:
            parsed = Decimal(str(value).strip()) if isinstance(value, str) else Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(f"invalid Decimal literal: {value!r}") from exc
        if not parsed.is_finite():
            raise ValueError("non-finite Decimal values (NaN/Inf) are forbidden")
        return parsed
    raise ValueError(f"expected Decimal, int, or str; got {type(value).__name__}")


StrictDecimal = Annotated[Decimal, BeforeValidator(_parse_strict_decimal)]


def compute_isin_check_digit(isin_body: str) -> str:
    """Compute the ISO 6166 Luhn mod-10 check digit for an 11-character ISIN body."""
    if not _ISIN_BODY_PATTERN.match(isin_body):
        raise ValueError(f"invalid 11-character ISIN body: {isin_body!r}")
    digits_str = "".join(str(ord(ch) - ord("A") + 10) if ch.isalpha() else ch for ch in isin_body)
    total = 0
    for idx, ch in enumerate(reversed(digits_str)):
        d = int(ch)
        if idx % 2 == 0:
            d *= 2
            if d > 9:
                d = (d // 10) + (d % 10)
        total += d
    check_digit = (10 - (total % 10)) % 10
    return str(check_digit)


def validate_isin(isin: str) -> str:
    """Validate ISO 6166 ISIN format and check digit."""
    normalized = isin.strip().upper()
    if not _ISIN_PATTERN.match(normalized):
        raise ValueError(
            f"ISIN {isin!r} must match 2 uppercase letters + 9 alphanumeric chars + 1 check digit"
        )
    expected = compute_isin_check_digit(normalized[:11])
    if normalized[11] != expected:
        raise ValueError(
            f"ISIN {normalized!r} has invalid check digit {normalized[11]!r}; expected {expected!r}"
        )
    return normalized


class CouponType(StrEnum):
    """Supported bond coupon structures."""

    FIXED = "fixed"
    ZERO = "zero"
    STEP_UP = "step-up"
    AMORTISING = "amortising"
    DISCOUNT_BILL = "discount-bill"


class Frequency(StrEnum):
    """Coupon payment frequency."""

    ANNUAL = "annual"
    SEMI_ANNUAL = "semi-annual"
    QUARTERLY = "quarterly"
    MONTHLY = "monthly"
    ZERO = "zero"


class DayCount(StrEnum):
    """Day-count fraction conventions."""

    THIRTY_360 = "30/360"
    THIRTY_E_360 = "30E/360"
    THIRTY_E_360_ISDA = "30E/360_ISDA"
    ACT_360 = "ACT/360"
    ACT_364 = "ACT/364"
    ACT_365F = "ACT/365F"
    ACT_ACT_ICMA = "ACT/ACT_ICMA"
    ACT_ACT_ISDA = "ACT/ACT_ISDA"
    ACT_ACT_IN_CORP = "ACT/ACT_IN_CORP"


class BusinessDayConvention(StrEnum):
    """Business-day adjustment conventions."""

    FOLLOWING = "following"
    MODIFIED_FOLLOWING = "modified_following"
    PRECEDING = "preceding"
    MODIFIED_PRECEDING = "modified_preceding"
    UNADJUSTED = "unadjusted"
    SEBI_CORP = "sebi_corp"


class StubType(StrEnum):
    """Schedule stub period placement."""

    NONE = "none"
    SHORT_FIRST = "short_first"
    LONG_FIRST = "long_first"
    SHORT_LAST = "short_last"
    LONG_LAST = "long_last"


class StepRateEntry(BaseModel):
    """Single step in a step-up coupon schedule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    effective_date: date
    coupon_rate: StrictDecimal = Field(ge=Decimal("0"))


class RedemptionEntry(BaseModel):
    """Scheduled principal redemption event."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    date: date
    amount: StrictDecimal = Field(gt=Decimal("0"))


class OptionEntry(BaseModel):
    """Call or put exercise date and clean redemption price (per face_value or % of par)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    date: date
    price: StrictDecimal = Field(gt=Decimal("0"))


class TermSheet(BaseModel):
    """Validated bond term sheet."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    issuer: str = Field(min_length=1, max_length=200)
    isin: str
    currency: str
    face_value: StrictDecimal = Field(gt=Decimal("0"))
    issue_date: date
    maturity_date: date
    coupon_type: CouponType
    coupon_rate: StrictDecimal | None = Field(default=None, ge=Decimal("0"))
    step_schedule: list[StepRateEntry] = Field(default_factory=list)
    frequency: Frequency
    day_count: DayCount
    business_day_convention: BusinessDayConvention
    calendar: str = Field(min_length=1, max_length=64)
    end_of_month: bool = False
    stub_type: StubType = StubType.NONE
    redemption_schedule: list[RedemptionEntry] = Field(default_factory=list)
    call_schedule: list[OptionEntry] = Field(default_factory=list)
    put_schedule: list[OptionEntry] = Field(default_factory=list)
    settlement_lag: int = Field(default=1, ge=0, le=30)
    record_date_days: int = Field(default=0, ge=0, le=60)
    money_market_final_period: bool = False
    illustrative: bool = True
    notes: str | None = None

    @field_validator("issuer", "calendar")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("field must not be blank or whitespace-only")
        return stripped

    @field_validator("isin")
    @classmethod
    def _check_isin(cls, value: str) -> str:
        return validate_isin(value)

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not _CURRENCY_PATTERN.match(normalized):
            raise ValueError(f"currency {value!r} must be a 3-letter ISO 4217 code (e.g. INR, USD)")
        return normalized

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> TermSheet:
        if self.maturity_date <= self.issue_date:
            raise ValueError(
                f"maturity_date ({self.maturity_date}) must be strictly after "
                f"issue_date ({self.issue_date})"
            )

        self._validate_coupon_structure()
        self._validate_redemptions()
        self._validate_options("call_schedule", self.call_schedule)
        self._validate_options("put_schedule", self.put_schedule)
        return self

    def _validate_coupon_structure(self) -> None:
        if self.coupon_type in (CouponType.ZERO, CouponType.DISCOUNT_BILL):
            if self.frequency != Frequency.ZERO:
                raise ValueError(
                    f"coupon_type {self.coupon_type.value!r} requires frequency='zero', "
                    f"got {self.frequency.value!r}"
                )
            if self.coupon_rate is not None and self.coupon_rate != Decimal("0"):
                raise ValueError(
                    f"coupon_type {self.coupon_type.value!r} cannot have non-zero "
                    f"coupon_rate ({self.coupon_rate})"
                )
            if self.step_schedule:
                raise ValueError(
                    f"coupon_type {self.coupon_type.value!r} cannot define step_schedule"
                )
        elif self.coupon_type in (CouponType.FIXED, CouponType.AMORTISING):
            if self.frequency == Frequency.ZERO:
                raise ValueError(
                    f"coupon_type {self.coupon_type.value!r} cannot have frequency='zero'"
                )
            if self.coupon_rate is None:
                raise ValueError(f"coupon_type {self.coupon_type.value!r} requires coupon_rate")
            if self.step_schedule:
                raise ValueError(
                    f"coupon_type {self.coupon_type.value!r} cannot define step_schedule"
                )
        elif self.coupon_type == CouponType.STEP_UP:
            if self.frequency == Frequency.ZERO:
                raise ValueError("coupon_type 'step-up' cannot have frequency='zero'")
            if not self.step_schedule:
                raise ValueError("coupon_type 'step-up' requires a non-empty step_schedule")
            prev_date: date | None = None
            for idx, entry in enumerate(self.step_schedule):
                if (
                    entry.effective_date < self.issue_date
                    or entry.effective_date >= self.maturity_date
                ):
                    raise ValueError(
                        f"step_schedule[{idx}].effective_date ({entry.effective_date}) must be "
                        f"in [issue_date, maturity_date)"
                    )
                if prev_date is not None and entry.effective_date <= prev_date:
                    raise ValueError("step_schedule dates must be strictly increasing")
                prev_date = entry.effective_date

    def _validate_redemptions(self) -> None:
        if self.coupon_type == CouponType.AMORTISING and not self.redemption_schedule:
            raise ValueError("coupon_type 'amortising' requires a non-empty redemption_schedule")
        if not self.redemption_schedule:
            return

        total = Decimal("0")
        prev_date: date | None = None
        for idx, entry in enumerate(self.redemption_schedule):
            if entry.date <= self.issue_date or entry.date > self.maturity_date:
                raise ValueError(
                    f"redemption_schedule[{idx}].date ({entry.date}) must be in "
                    f"(issue_date, maturity_date]"
                )
            if prev_date is not None and entry.date <= prev_date:
                raise ValueError("redemption_schedule dates must be strictly increasing")
            prev_date = entry.date
            total = DECIMAL_CONTEXT.add(total, entry.amount)

        if total != self.face_value:
            raise ValueError(
                f"redemption_schedule amounts sum to {total}, which must equal "
                f"face_value ({self.face_value})"
            )

    def _validate_options(self, field_name: str, entries: list[OptionEntry]) -> None:
        prev_date: date | None = None
        for idx, entry in enumerate(entries):
            if entry.date <= self.issue_date or entry.date >= self.maturity_date:
                raise ValueError(
                    f"{field_name}[{idx}].date ({entry.date}) must be strictly between "
                    f"issue_date ({self.issue_date}) and maturity_date ({self.maturity_date})"
                )
            if prev_date is not None and entry.date <= prev_date:
                raise ValueError(f"{field_name} dates must be strictly increasing")
            prev_date = entry.date
