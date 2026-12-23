# Emaar Sukuk Series 4 — Execution Results

## Run status

The Emaar Sukuk case-study script was successfully executed locally on the feature branch using:

```bash
git fetch origin
git checkout case-study/emaar-sukuk-2029
uv sync --frozen
uv run python scripts/emaar_sukuk_case_study.py
```

The script wrote `artifacts/emaar_sukuk_case_study.json`.

## Reported local output

| Measure | Result |
|---|---:|
| BondForge YTM | 5.648101% |
| Vendor indicative bid YTM | 5.640000% |
| BondForge vs vendor difference | 0.81 bps |
| Interpolated U.S. Treasury par yield | 4.749096% |
| Indicative G-spread proxy | 89.90 bps |
| Modified duration | 2.551445 |
| DV01 per USD 1,000 face | USD 0.245995 |

## Interpretation

- BondForge solved the yield independently from the indicative bid clean price input.
- The solved yield is within approximately 0.81 basis points of the vendor-reported indicative bid yield.
- The modelled G-spread is the solved bond YTM less a linearly interpolated U.S. Treasury par CMT yield for the same quote date.
- The G-spread is an indicative par-curve proxy. It is not a Z-spread because Treasury par CMT yields are not zero-coupon spot rates.
- Modified duration of approximately 2.55 indicates the approximate percentage price sensitivity to a 100 bp yield move, before convexity and other effects. DV01 is approximately USD 0.246 per USD 1,000 face for a 1 bp yield move under the model's assumptions.

## Assumptions and remaining validation

- Bondfish's 9-Dec-2026 bid quote is an indicative vendor observation, not an executed trade or official exchange close.
- 11-Dec-2026 settlement is an assumed T+2 settlement date.
- The model follows the signed Final Terms / Nasdaq Dubai terms for a 3.875% semi-annual coupon, 30/360, 17 March / 17 September payment cycle and 17-Sep-2029 maturity.
- The BondForge `NONE` calendar is weekend-only and does not include London bank holidays. The contractual business-day convention and exact payment dates should be checked against the final terms and relevant financial-centre calendars before describing the result as a fully contractual market valuation.
- The BondForge script completed successfully in the user's local environment. The JSON output is generated under the local `artifacts/` directory; this markdown file records the terminal output supplied for the case study.

## Reproduction

From the repository root:

```bash
uv sync --frozen
uv run python scripts/emaar_sukuk_case_study.py
```

For the optional QuantLib oracle tests, restore the optional group first:

```bash
uv sync --frozen --group test-oracle
uv run pytest tests/oracle -m oracle
```


## Verification results supplied from the local Windows environment

The user reported the following successful test runs on the case-study branch:

| Command | Result |
|---|---:|
| `uv run pytest -m "not oracle and not stress"` | 133 passed; 3 deselected; 69.44 seconds |
| `uv sync --frozen --group test-oracle` | Installed QuantLib 1.44 |
| `uv run pytest tests/oracle -m oracle -v` | 16 passed; 36.13 seconds |

**Combined result: 149 passed, 3 deselected.** The deselected tests are marked separately as oracle or stress tests; the separate QuantLib oracle suite was then run and passed.

These results are reported from the user's local execution. They are not a GitHub Actions run and do not claim that stress tests, lint, formatting, mypy, or the full `make verify` target have passed.
