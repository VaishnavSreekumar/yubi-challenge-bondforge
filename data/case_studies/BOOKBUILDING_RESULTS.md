# Hypothetical Emaar Sukuk book-building simulation

This module adds a synthetic demand curve to the Emaar credit case study and prices each yield point using the existing BondForge cash-flow and pricing engine.

## Selected result

- Hypothetical size: USD 500m
- Minimum coverage threshold: 1.50x
- Lowest yield point meeting the threshold: 5.75%
- Synthetic demand at 5.75%: USD 850m / 1.70x coverage
- Indicative BondForge clean price: approximately 98.93 per USD 100 face
- Net proceeds after assumed 1.0% issue fee: approximately USD 489.7m

At 5.50%, synthetic orders total USD 550m, equal to 1.10x coverage and below the 1.50x threshold. The model therefore selects 5.75% as the lowest yield point meeting the assumed coverage requirement.

## Limitations

All investor orders by category are generated training assumptions. They are not actual investor indications, orders, market soundings or a live book. The coupon, issue size, fees, issue date and maturity are hypothetical. This is a demonstration of BondForge pricing and order-book mechanics, not a recommendation or an executable funding plan.