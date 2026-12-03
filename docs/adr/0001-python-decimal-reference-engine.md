# ADR-0001: Python `decimal.Decimal` Reference Pricing Engine

- **Date:** 2026-12-03
- **Status:** Accepted

## Context

Fixed-income pricing, accrued interest, and staggered-redemption schedules are sensitive to binary floating-point representation errors (e.g., `0.1 + 0.2 != 0.3` or `7.18` becoming `7.17999999999999971578...` in IEEE-754 `float64`). In addition, JSON and YAML parsers default to IEEE-754 `float` for decimal literals, which would silently introduce representation error before the engine even runs.

## Decision

1. All monetary amounts, coupon rates, yields, and day-count fractions in the BondForge reference engine use `decimal.Decimal` under an explicit context: `Context(prec=34, rounding=ROUND_HALF_EVEN)` (IEEE 754 decimal128 / banker's rounding).
2. Python `float` values are explicitly rejected by `StrictDecimal` (`BeforeValidator`) in `src/bondforge/io/schema.py`.
3. JSON inputs are parsed with `json.loads(..., parse_float=Decimal, parse_int=int)`, and YAML inputs are parsed with a custom `yaml.SafeLoader` subclass (`_DecimalSafeLoader`) that constructs `Decimal` directly from raw scalar text.
4. High-throughput vectorized pricing (in `src/bondforge/fastpath/`) will be kept strictly separated from the reference engine and cross-checked against the `Decimal` reference within documented tolerances.

## Alternatives Considered

- **IEEE-754 `float64` everywhere:** Fast, but violates exactness and determinism across platforms/accumulations and fails cent/basis-point rounding invariants.
- **Integer minor units (paise/cents):** Exact for currency amounts, but awkward for arbitrary-precision rates, yields, and day-count fractions.

## Consequences

- Bit-identical deterministic outputs across platforms for the reference path.
- Slight CPU overhead in the reference path, mitigated by the separate `fastpath` module in later phases.
- All JSON/YAML numeric fields must be finite decimal literals or strings.
