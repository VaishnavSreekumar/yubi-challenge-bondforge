# BondForge Reviewer Guide

This guide maps challenge requirements to their exact implementation files, proving tests, and verification commands.

## Proof Matrix

| Requirement | Where implemented | Test that proves it | Command |
| :--- | :--- | :--- | :--- |
| One-command Docker build & run (`< 3 min`) | [Makefile](Makefile), [Dockerfile](Dockerfile), [scripts/run.ps1](scripts/run.ps1) | CI `e2e` job in [.github/workflows/ci.yml](.github/workflows/ci.yml) | `make run` |
| Strict `Decimal` (`prec=34, ROUND_HALF_EVEN`) & zero float leaks | [src/bondforge/io/schema.py](src/bondforge/io/schema.py), [src/bondforge/io/loader.py](src/bondforge/io/loader.py) | `test_no_float_leak_json_and_yaml`, `test_python_float_rejected_by_schema` | `uv run pytest tests/test_schema.py` |
| Term-sheet schema & ISIN check-digit validation | [src/bondforge/io/schema.py](src/bondforge/io/schema.py) | `test_all_sample_term_sheets_validate`, `test_malformed_term_sheets_rejected`, Hypothesis fuzzing | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_schema.py` |
| Day-count registry (`ACT/*`, `30/360*`, `ACT/ACT_ICMA`, `ACT/ACT_IN_CORP`) | [src/bondforge/conventions/daycount.py](src/bondforge/conventions/daycount.py) | `test_isda_30_360_family_table` (≥30 ISDA §4.16 cases), `test_act_act_icma_stubs`, `test_act_act_in_corp_non_additive` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_conventions.py` |
| Input-driven calendars, joint union & coverage bounds | [src/bondforge/conventions/calendars.py](src/bondforge/conventions/calendars.py), [data/calendars/](data/calendars/) | `test_calendar_loaded_from_file_affects_adjustment`, `test_calendar_coverage_error`, `test_joint_calendar_union` | `uv run pytest tests/test_conventions.py` |
| SEBI corporate rule (`sebi_corp`) & G-Sec `30E/360` | [src/bondforge/conventions/calendars.py](src/bondforge/conventions/calendars.py), [docs/adr/0003-indian-market-conventions.md](docs/adr/0003-indian-market-conventions.md) | `test_sebi_corp_following_coupons_preceding_redemption`, `test_gsec_30e_360_accrued_31_and_feb_end` | `uv run pytest tests/test_conventions.py tests/test_schedule.py` |
| Schedule generator (freq 1/2/4/12/0, EOM, stubs, unadjusted vs adjusted) | [src/bondforge/schedule/generator.py](src/bondforge/schedule/generator.py) | `test_property_schedule_invariants`, `test_icma_regular_period_exact` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_schedule.py` |
| Cash-flow builder (fixed, zero, step-up, amortising, discount-bill) | [src/bondforge/instruments/cashflows.py](src/bondforge/instruments/cashflows.py) | `test_principal_sum_equals_face_all_samples`, `test_amortising_coupons_on_outstanding` | `uv run pytest tests/test_pricing.py` |
| Reference pricing, ex-dividend accrued, RBI T-bill `ACT/365F`, Newton-Brent solver & risk (`dirty = clean + accrued` by construction; hand-computed clean/dirty/accrued) | [src/bondforge/pricing/engine.py](src/bondforge/pricing/engine.py) | `test_hand_computed_*`, `test_property_yield_price_roundtrip_and_invariants`, `test_hand_computed_indian_corp_ncd_leap_and_nonleap` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_pricing.py` |
| CLI `bondforge price` & deterministic `artifacts/pricing.json` | [src/bondforge/cli/main.py](src/bondforge/cli/main.py) | `test_cli_run_samples_deterministic`, `test_cli_price_yield_and_price_modes` | `uv run pytest tests/test_cli.py` |
