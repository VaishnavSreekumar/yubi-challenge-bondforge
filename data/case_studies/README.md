# Emaar Sukuk 2029 — BondForge market-pricing case study

Instrument: Emaar Sukuk Limited Trust Certificates, Series 4 (ISIN **XS2052469165**).

This case study demonstrates how BondForge's Decimal pricing engine can be applied to a real, publicly listed USD Sukuk and compared with a same-date U.S. Treasury par benchmark.

## Instrument terms and source hierarchy

Nasdaq Dubai's listed-security record reports:
- Issuer: Emaar Sukuk Limited; trading symbol EMAAR0929USD.
- Issue size: USD 500m; face value: USD 1,000.
- Fixed distribution rate: 3.875%; semi-annual payments.
- Day-count convention: 30/360.
- Maturity: 17 September 2029.
- Next distribution shown: 17 March 2027.

Primary listing: https://www.nasdaqdubai.com/listing/listed-securities/5c370d88-ce9a-4cc4-97fe-bfecd05288f2

**Source discrepancy to disclose:** FSM Global's factsheet / linked pricing supplement metadata describes an issue date and maturity on 16 September, while the Nasdaq Dubai instrument record reports maturity on 17 September and next distribution on 17 March. Aephel's schedule metadata also describes 17th-of-month cash flows but reports 30E/360 rather than Nasdaq Dubai's 30/360. The term sheet in this folder follows the Nasdaq Dubai listing for its forward coupon cycle and maturity; it uses 17-Sep-2019 only as a schedule-cycle anchor, not as a verified legal issue date. Before describing the output as a contractual valuation, inspect the final pricing supplement and confirm exact dates, day-count definition and business-day convention.

## Market quote

Bondfish snapshot dated **9 December 2026**:
- Bid clean price: 95.51 per 100.
- Bid yield to maturity: 5.64%.
- Ask clean price: 95.61; ask yield: 5.60%.

Source: https://bondfish.com/en/bonds/XS2052469165

The model uses the bid clean price. Settlement 11-Dec-2026 is an explicit T+2 modelling assumption; the vendor snapshot itself is dated 9-Dec-2026 and should not be misrepresented as reporting that settlement date. The quote is indicative vendor data, not a confirmed transaction or official exchange closing price.

## Treasury benchmark and spread definition

U.S. Treasury Daily Treasury Par Yield Curve for **9 December 2026**:
- 2-year par CMT: 4.78%.
- 3-year par CMT: 4.74%.
- 5-year par CMT: 4.78%.

Official source: https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?page=0&type=daily_treasury_yield_curve

The Treasury par curve is interpolated to the bond's maturity using the 2Y and 3Y observations. BondForge's G-spread routine computes the bond's yield-to-maturity less the interpolated government benchmark yield. This is an **indicative G-spread proxy**: Treasury CMT points are par yields, not a zero-coupon spot curve. Do not call the result a Z-spread. A proper Z-spread requires a same-date zero-coupon discount curve and discounting every bond cash flow from that curve.

## Model conventions and limitations

- calendar NONE uses BondForge's built-in weekend-only calendar; it does not encode all New York, London or other relevant bank holidays.
- following rolls scheduled payments forward when they fall on weekends. The exact contractual business-day rule and relevant financial centres must be confirmed from the final pricing supplement.
- The 30/360 convention is selected from the Nasdaq Dubai listing; confirm the precise 30/360 variant in the legal terms.
- The settlement date is assumed T+2 for the pricing exercise.
- Bondfish's stated 5.64% yield is retained as an external cross-check. The BondForge yield is solved independently from the observed bid clean price; differences can arise from settlement date, schedule, day-count variant, calendar treatment and vendor conventions.
- This is an educational valuation exercise, not investment advice, a formal credit rating or an executable quote.

## Run

From the repository root:

    uv sync --frozen
    uv run python scripts/emaar_sukuk_case_study.py

The script writes artifacts/emaar_sukuk_case_study.json, including solved YTM, repricing check, accrued interest, duration, DV01, convexity, coupon cash flows and indicative G-spread.
