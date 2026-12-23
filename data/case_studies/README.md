# Emaar Sukuk 2029 — Market Pricing Case Study

This directory contains an instrument-term input and a separately sourced indicative market quote for Emaar Sukuk Limited Trust Certificates (ISIN XS2052469165).

## Verified instrument terms

Nasdaq Dubai's instrument listing reports:
- USD-denominated trust certificates; USD 500m issue size.
- USD 1,000 face value.
- Fixed periodic distribution rate: 3.875%.
- Semi-annual distributions.
- 30/360 day-count convention.
- Issue date: 17 September 2019.
- Maturity: 17 September 2029.
- Next scheduled distribution shown by Nasdaq Dubai: 17 March 2027.

The DFSA-hosted final terms confirm the issue date, maturity, 3.875% fixed rate, semi-annual payment frequency and redemption at 100% of face amount.

## Indicative quote

The CSV records a Bondfish indicative market snapshot dated 9 December 2026: bid price 95.51 and bid yield 5.64%. This is vendor-indicative data, not a verified transaction or official exchange closing price. It is stored separately from legal instrument terms to avoid confusing security terms with market observations.

## Important calendar limitation

The existing US_NYSE calendar in BondForge is explicitly labelled illustrative. Do not represent a schedule generated from it as an official contractual schedule. Confirm the exact adjusted coupon dates and applicable business-day convention from the final terms / calculation agent before publishing final pricing outputs.

## Treasury comparison

The U.S. Treasury daily curve should be taken from the official Treasury source for the same quote date or, if not published that day, the nearest prior business day and that difference must be disclosed. A par yield is only a benchmark proxy; a proper Z-spread requires a same-date zero-coupon discount curve. Do not label a YTM-minus-par-yield difference as a Z-spread.
