# Emaar Sukuk 2029 — BondForge market-pricing case study

Instrument: Emaar Sukuk Limited Trust Certificates, Series 4 (ISIN **XS2052469165**).

This case study applies BondForge's Decimal pricing engine to a publicly listed USD Sukuk and compares its indicative secondary-market yield with a same-date U.S. Treasury par benchmark.

## Instrument terms and legal structure

The signed DFSA Final Terms and Nasdaq Dubai listing are the primary sources:
- Issuer / trustee / seller / lessor: Emaar Sukuk Limited.
- Buyer / obligor / lessee: Emaar Properties PJSC.
- Issue size: USD 500m; calculation amount / face value: USD 1,000.
- Issue date: 17 September 2019; maturity: 17 September 2029.
- Fixed periodic distribution: 3.875% per annum, payable semi-annually.
- Payment dates: 17 March and 17 September in each year.
- Day-count fraction: 30/360.
- Redemption: 100% of aggregate face amount.
- Additional financial centre specified: London.

Official sources:
- Signed DFSA Final Terms: https://www.dfsa.ae/application/files/5115/8253/7822/Emaar-Sukuk-Limited-Final-Terms-signed_2.pdf
- Nasdaq Dubai listing: https://www.nasdaqdubai.com/listing/listed-securities/5c370d88-ce9a-4cc4-97fe-bfecd05288f2

A third-party FSM Global factsheet has a one-day mismatch (16 September dates) versus the signed DFSA Final Terms and Nasdaq Dubai (17 September). This case study follows the signed legal terms and exchange listing. The issue date in the term sheet is the actual issue date, not a synthetic schedule anchor.

## Parent obligor and contractual covenants

The Final Terms identify Emaar Properties PJSC as Buyer, Obligor and Lessee. They also specify:
- Consolidated Total Net Indebtedness / Total Equity: maximum 1.5:1.
- Consolidated EBITDA / Consolidated Net Finance Charges Payable: minimum 1.5:1.

These are contractual tests. The workbook separately shows Emaar's company-reported gearing ratio (negative 188% for 2025; negative 89% for 2024) and an EBITDA / finance-costs-on-borrowings screening proxy. Neither is presented as an independently verified calculation under the exact defined terms in the Base Prospectus. A legal covenant test requires those definitions, adjustments and any formal compliance certificate.

The Sukuk is issued by a Cayman SPV, while Emaar Properties PJSC is the contractual obligor under the transaction structure. Do not describe it as a simple standalone SPV credit, nor label it an unconditional parent guarantee unless the Base Prospectus and transaction documents support that precise legal conclusion.

## Market quote

Bondfish snapshot dated **9 December 2026**:
- Bid clean price: 95.51 per 100.
- Bid yield to maturity: 5.64%.
- Ask clean price: 95.61; ask yield: 5.60%.

Source: https://bondfish.com/en/bonds/XS2052469165

The model uses the bid clean price. Settlement 11-Dec-2026 is an explicit T+2 modelling assumption; the vendor snapshot itself is dated 9-Dec-2026 and does not expressly state this settlement date. The quote is indicative vendor data, not a confirmed transaction or official exchange closing price.

## Treasury benchmark and spread definition

U.S. Treasury Daily Treasury Par Yield Curve for **9 December 2026**:
- 2-year par CMT: 4.78%.
- 3-year par CMT: 4.74%.
- 5-year par CMT: 4.78%.

Official source: https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?page=0&type=daily_treasury_yield_curve

The Treasury par curve is interpolated to the bond's maturity using the 2Y and 3Y observations. BondForge's G-spread routine computes bond YTM less the interpolated government benchmark yield. This is an **indicative G-spread proxy**: Treasury CMT points are par yields, not a zero-coupon spot curve. Do not call the result a Z-spread. A proper Z-spread requires a same-date zero-coupon discount curve and discounting every bond cash flow from that curve.

## Model conventions and limitations

- The Final Terms specify London as an additional financial centre. BondForge calendar `NONE` is weekend-only and does not encode London bank holidays; adjusted dates must be checked against the applicable contractual business-day definition before describing the schedule as legally complete.
- The case-study term sheet uses 30/360, semi-annual periods and the 17th-of-month schedule confirmed by the signed Final Terms.
- The settlement date is assumed T+2 for the pricing exercise.
- Bondfish's stated 5.64% yield is retained as an external cross-check. The BondForge yield is solved independently from the observed bid clean price; differences can arise from settlement, schedule, convention and vendor calculation practices.
- This is an educational valuation exercise, not investment advice, a formal credit rating, covenant-compliance certificate or executable quote.

## Run

From the repository root:

    uv sync --frozen
    uv run python scripts/emaar_sukuk_case_study.py

The script writes `artifacts/emaar_sukuk_case_study.json`, including solved YTM, repricing check, accrued interest, duration, DV01, convexity, coupon cash flows and indicative G-spread.


## Corporate credit, liability management and funding strategy extension

The broader Emaar credit workbook uses the 30-Sep-2026 interim financial statements and an indicative Dubai Islamic Bank Sukuk list dated 22-Dec-2026. The 22-Dec list shows Series 4 (XS2052469165) at DIB buy 94.50 / sell 97.25, with indicative yields of 6.09% / 4.96%; these are dealer indications, not executed trades or an issuer tender offer. It adds a debt maturity / liquidity bridge, 2026E–2028E credit forecast, FY2027–FY2031 funding-needs scenarios, a Series 4 partial-tender screen, a like-for-like refinancing comparison, an Aldar peer screen and rate / sales sensitivities.

Workbook-only scenario assumptions are explicitly labelled as illustrative. In particular, tender prices and costs, cash yield, funding alternatives, development / land outlays, future dividends, forecast growth and downside cash conversion are not company guidance or firm market quotes. Customer-advance escrow is excluded from the model-defined adjusted liquidity proxy; time deposits over three months are not treated as same-day cash.

### Synthetic new-issue book-building demonstration

The additional files:
- \`emaar_new_sukuk_2027.yaml\`: hypothetical 5-year USD Sukuk terms.
- \`emaar_bookbuilding_demand.csv\`: synthetic demand by investor category and yield point.
- \`scripts/emaar_bookbuilding_simulation.py\`: prices each yield point with BondForge and selects the lowest yield meeting the 1.50x coverage threshold.
- \`BOOKBUILDING_RESULTS.md\`: describes the scenario and limitations.

Run the original and additional scripts from the repository root:

    uv sync --frozen
    uv run python scripts/emaar_sukuk_case_study.py
    uv run python scripts/emaar_bookbuilding_simulation.py

All investor-type demand in the book-building file is synthetic training data. It is not actual investor interest, orders, market soundings or a live syndicate book. The issue terms and financing alternatives are hypothetical.
