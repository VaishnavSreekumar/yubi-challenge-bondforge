"""Rule-based holiday calendars, joint calendars, and business-day adjusters."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from bondforge.io.schema import BusinessDayConvention


class CalendarCoverageError(Exception):
    """Raised when a date falls outside a calendar's declared [valid_from, valid_to] range."""

    def __init__(
        self, calendar_name: str, target_date: date, valid_from: date, valid_to: date
    ) -> None:
        self.calendar_name = calendar_name
        self.target_date = target_date
        self.valid_from = valid_from
        self.valid_to = valid_to
        super().__init__(
            f"date {target_date} is outside calendar {calendar_name!r} "
            f"coverage [{valid_from}, {valid_to}]"
        )


class BusinessCalendar(Protocol):
    """Protocol for holiday calendars."""

    @property
    def name(self) -> str: ...

    def is_business_day(self, d: date) -> bool: ...


@dataclass(frozen=True, slots=True)
class RuleCalendar:
    """Weekend-rule + explicit holiday-set calendar with strict coverage bounds."""

    name: str
    valid_from: date
    valid_to: date
    holidays: frozenset[date] = frozenset()
    weekends: frozenset[int] = frozenset({5, 6})

    def __post_init__(self) -> None:
        if self.valid_to < self.valid_from:
            raise ValueError(
                f"calendar {self.name!r}: valid_to ({self.valid_to}) "
                f"< valid_from ({self.valid_from})"
            )

    def is_business_day(self, d: date) -> bool:
        if d < self.valid_from or d > self.valid_to:
            raise CalendarCoverageError(self.name, d, self.valid_from, self.valid_to)
        if d.weekday() in self.weekends:
            return False
        return d not in self.holidays


@dataclass(frozen=True, slots=True)
class JointCalendar:
    """Union of multiple calendars: a day is a business day iff it is open in every calendar."""

    name: str
    calendars: tuple[BusinessCalendar, ...]

    def __post_init__(self) -> None:
        if not self.calendars:
            raise ValueError("JointCalendar requires at least one constituent calendar")

    def is_business_day(self, d: date) -> bool:
        return all(cal.is_business_day(d) for cal in self.calendars)


class _CalendarFileModel(BaseModel):
    """Pydantic model for validating data/calendars/*.yaml files."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    illustrative: bool = True
    weekends: list[int] = Field(default_factory=lambda: [5, 6])
    valid_from: date
    valid_to: date
    holidays: list[date] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_bounds(self) -> _CalendarFileModel:
        if self.valid_to < self.valid_from:
            raise ValueError("valid_to must be >= valid_from")
        for wd in self.weekends:
            if wd < 0 or wd > 6:
                raise ValueError(f"weekend weekday {wd} must be in 0..6")
        return self


def load_calendar_yaml(path: Path) -> RuleCalendar:
    """Load and validate a holiday calendar from a YAML file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    model = _CalendarFileModel.model_validate(raw)
    return RuleCalendar(
        name=model.name,
        valid_from=model.valid_from,
        valid_to=model.valid_to,
        holidays=frozenset(model.holidays),
        weekends=frozenset(model.weekends),
    )


def load_calendar_registry(calendars_dir: Path) -> dict[str, BusinessCalendar]:
    """Load all *.yaml/*.yml calendars from a directory into a name-keyed registry."""
    registry: dict[str, BusinessCalendar] = {
        "NONE": RuleCalendar(
            name="NONE",
            valid_from=date(1900, 1, 1),
            valid_to=date(2100, 12, 31),
            holidays=frozenset(),
            weekends=frozenset({5, 6}),
        )
    }
    if calendars_dir.is_dir():
        for path in sorted(calendars_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in (".yaml", ".yml"):
                cal = load_calendar_yaml(path)
                registry[cal.name] = cal
    return registry


def join_calendars(calendars: Sequence[BusinessCalendar], name: str | None = None) -> JointCalendar:
    """Create a JointCalendar (union of holidays) from constituent calendars."""
    cals = tuple(calendars)
    joint_name = name or "+".join(c.name for c in cals)
    return JointCalendar(name=joint_name, calendars=cals)


class BusinessDayAdjuster(Protocol):
    """Protocol for business-day date adjustment conventions."""

    name: str

    def adjust(
        self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False
    ) -> date: ...


def _step_to_business_day(d: date, calendar: BusinessCalendar, step: int) -> date:
    cur = d
    delta = timedelta(days=step)
    while not calendar.is_business_day(cur):
        cur += delta
    return cur


class UnadjustedAdjuster:
    """Leaves dates unchanged."""

    name = BusinessDayConvention.UNADJUSTED.value

    def adjust(self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False) -> date:
        _ = (calendar, is_redemption)
        return d


class FollowingAdjuster:
    """Moves non-business days forward to the next business day."""

    name = BusinessDayConvention.FOLLOWING.value

    def adjust(self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False) -> date:
        _ = is_redemption
        return _step_to_business_day(d, calendar, 1)


class ModifiedFollowingAdjuster:
    """Following, unless it crosses a month boundary, in which case Preceding."""

    name = BusinessDayConvention.MODIFIED_FOLLOWING.value

    def adjust(self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False) -> date:
        _ = is_redemption
        candidate = _step_to_business_day(d, calendar, 1)
        if candidate.month != d.month:
            return _step_to_business_day(d, calendar, -1)
        return candidate


class PrecedingAdjuster:
    """Moves non-business days backward to the previous business day."""

    name = BusinessDayConvention.PRECEDING.value

    def adjust(self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False) -> date:
        _ = is_redemption
        return _step_to_business_day(d, calendar, -1)


class ModifiedPrecedingAdjuster:
    """Preceding, unless it crosses a month boundary, in which case Following."""

    name = BusinessDayConvention.MODIFIED_PRECEDING.value

    def adjust(self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False) -> date:
        _ = is_redemption
        candidate = _step_to_business_day(d, calendar, -1)
        if candidate.month != d.month:
            return _step_to_business_day(d, calendar, 1)
        return candidate


class SebiCorpAdjuster:
    """Indian corporate debt convention: coupons move Following; redemption moves Preceding."""

    name = BusinessDayConvention.SEBI_CORP.value

    def adjust(self, d: date, calendar: BusinessCalendar, *, is_redemption: bool = False) -> date:
        step = -1 if is_redemption else 1
        return _step_to_business_day(d, calendar, step)


ADJUSTER_REGISTRY: dict[BusinessDayConvention, BusinessDayAdjuster] = {
    BusinessDayConvention.UNADJUSTED: UnadjustedAdjuster(),
    BusinessDayConvention.FOLLOWING: FollowingAdjuster(),
    BusinessDayConvention.MODIFIED_FOLLOWING: ModifiedFollowingAdjuster(),
    BusinessDayConvention.PRECEDING: PrecedingAdjuster(),
    BusinessDayConvention.MODIFIED_PRECEDING: ModifiedPrecedingAdjuster(),
    BusinessDayConvention.SEBI_CORP: SebiCorpAdjuster(),
}


def get_adjuster(convention: BusinessDayConvention | str) -> BusinessDayAdjuster:
    """Look up a business-day adjuster by enum or canonical string name."""
    key = BusinessDayConvention(convention) if isinstance(convention, str) else convention
    return ADJUSTER_REGISTRY[key]
