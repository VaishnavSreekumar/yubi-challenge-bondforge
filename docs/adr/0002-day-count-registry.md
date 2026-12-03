# ADR-0002: Protocol-Based Day-Count and Adjuster Registries

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

BondForge supports 9 day-count conventions and 6 business-day adjustment rules across Indian and international fixed-income markets. Using monolithic `if/elif` chains couples dispatch to implementation, makes adding new market conventions error-prone, and obscures which conventions require period context (such as `ACT/ACT_ICMA` reference periods or `30E/360_ISDA` termination-date flags).

## Decision

1. Define a `DayCountCalculator` `Protocol` (`year_fraction(start, end, ctx=None) -> Decimal`) and a `DayCountContext` dataclass in `src/bondforge/conventions/daycount.py`.
2. Register each convention as a small, stateless class instance in `DAY_COUNT_REGISTRY: dict[DayCount, DayCountCalculator]`.
3. Apply the identical `Protocol` + dictionary-registry pattern (`BusinessDayAdjuster` and `ADJUSTER_REGISTRY`) in `src/bondforge/conventions/calendars.py`.
4. All arithmetic uses `DECIMAL_CONTEXT` (`prec=34, ROUND_HALF_EVEN`).

## Alternatives Considered

- **Single function with `match`/`if-elif`:** Simpler initially, but violates open/closed extensibility and mixes unrelated convention logic in one function.
- **Class inheritance hierarchy:** Unnecessary overhead when calculators are stateless pure functions over `(start, end, ctx)`.

## Consequences

- Adding a new day-count or business-day convention requires one small class, one enum value, and one registry entry.
- `ACT/ACT_ICMA` and `ACT/ACT_IN_CORP` are cleanly isolated from additive conventions (`ACT/360`, `ACT/365F`, `ACT/364`, `ACT/ACT_ISDA`), preventing false universal-additivity assumptions.
