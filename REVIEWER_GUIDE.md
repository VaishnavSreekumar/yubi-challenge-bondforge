# BondForge Reviewer Guide

This guide maps every challenge mandate and scoring pillar to its exact implementation file, proving pytest node ID, and verification command.

## Verify in 60 Seconds

```bash
make run                  # Build pinned Docker image & run end-to-end pipeline -> artifacts/
uv run bondforge report   # Re-render artifacts/report.html & artifacts/evaluation_report.json
make verify               # Ruff lint/format, mypy --strict, pytest + artifacts/junit.xml
```

## Artifacts vs. Committed Evidence

- `artifacts/` is **gitignored** and populated locally on each `make run`, `make verify`, or `bondforge report` invocation.
- `evidence/` is **committed** (`make evidence` / `scripts/evidence.ps1`) and stores a verified snapshot (`junit.xml`, `parity.json`, `coverage.xml`, `benchmarks.json`, `evaluation_report.json`, `MANIFEST.json`). When `artifacts/junit.xml` is absent (e.g. inside the runtime Docker container), `report.html` labels invariant statuses explicitly as `"from evidence snapshot @ <sha>, <environment>"`.
- Evidence generated at `2e712a0`; verify engine unchanged with `git diff --stat 2e712a0 HEAD -- src/bondforge ':!src/bondforge/report'`.

## Proof Matrix

| Requirement | Where implemented | Test that proves it | Command |
| :--- | :--- | :--- | :--- |
| One-command Docker build & run (`< 3 min`) | [Makefile](Makefile), [Dockerfile](Dockerfile), [scripts/run.ps1](scripts/run.ps1) | `tests/test_cli.py::test_cli_run_samples_deterministic` | `make run` |
| Strict `Decimal` (`prec=34, ROUND_HALF_EVEN`) & zero float leaks | [src/bondforge/io/schema.py](src/bondforge/io/schema.py), [src/bondforge/io/loader.py](src/bondforge/io/loader.py) | `tests/test_schema.py::test_no_float_leak_json_and_yaml` | `uv run pytest tests/test_schema.py` |
| Term-sheet schema, ISIN check digit & garbage-input safety | [src/bondforge/io/schema.py](src/bondforge/io/schema.py) | `tests/test_schema.py::test_property_isin_check_digit_roundtrip`, `tests/test_schema.py::test_property_garbage_files_never_crash_loader` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_schema.py` |
| Day-count registry (`ACT/*`, `30/360*`, `ACT/ACT_ICMA`, `ACT/ACT_IN_CORP`) | [src/bondforge/conventions/daycount.py](src/bondforge/conventions/daycount.py) | `tests/test_conventions.py::test_isda_30_360_family_table`, `tests/test_conventions.py::test_act_act_in_corp_feb29_and_non_additivity` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_conventions.py` |
| Input-driven calendars, joint union & coverage bounds | [src/bondforge/conventions/calendars.py](src/bondforge/conventions/calendars.py), [data/calendars/](data/calendars/) | `tests/test_conventions.py::test_property_adjusted_date_is_business_day_and_month_bounds` | `uv run pytest tests/test_conventions.py` |
| SEBI corporate rule (`sebi_corp`) & G-Sec `30E/360` | [src/bondforge/conventions/calendars.py](src/bondforge/conventions/calendars.py), [docs/adr/0003-indian-market-conventions.md](docs/adr/0003-indian-market-conventions.md) | `tests/test_conventions.py::test_sebi_corp_following_coupons_preceding_redemption` | `uv run pytest tests/test_conventions.py tests/test_schedule.py` |
| Schedule generator (freq 1/2/4/12/0, EOM, stubs, unadjusted vs adjusted) | [src/bondforge/schedule/generator.py](src/bondforge/schedule/generator.py) | `tests/test_schedule.py::test_property_schedule_invariants` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_schedule.py` |
| Cash-flow builder (fixed, zero, step-up, amortising, discount-bill) | [src/bondforge/instruments/cashflows.py](src/bondforge/instruments/cashflows.py) | `tests/test_pricing.py::test_principal_sum_equals_face_all_samples` | `uv run pytest tests/test_pricing.py` |
| Reference pricing, ex-dividend accrued, Newton-Brent solver & risk | [src/bondforge/pricing/engine.py](src/bondforge/pricing/engine.py) | `tests/test_pricing.py::test_property_yield_price_roundtrip_and_invariants`, `tests/test_pricing.py::test_property_par_on_coupon_date_when_yield_equals_coupon` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_pricing.py` |
| CLI `bondforge run` & deterministic `artifacts/pricing.json` | [src/bondforge/cli/main.py](src/bondforge/cli/main.py) | `tests/test_cli.py::test_cli_run_samples_deterministic`, `tests/test_cli.py::test_cli_price_yield_and_price_modes` | `uv run pytest tests/test_cli.py` |
| Zero-curve bootstrap (`linear_zero`, `log_linear_df`, Fritsch-Carlson `monotone_cubic_log_df`), locality & spreads | [src/bondforge/curves/bootstrap.py](src/bondforge/curves/bootstrap.py), [src/bondforge/curves/spreads.py](src/bondforge/curves/spreads.py) | `tests/test_curves.py::test_sequential_locality_invariant` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_curves.py` |
| Deterministic callable YTW (`<= YTM`) & puttable YTP (`>= YTM`) | [src/bondforge/pricing/options.py](src/bondforge/pricing/options.py) | `tests/test_options.py::test_property_callable_ytw_and_puttable_ytp_invariants` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_options.py` |
| EBP book-building, exact integer allotment & row-order invariance | [src/bondforge/demand/bookbuild.py](src/bondforge/demand/bookbuild.py) | `tests/test_demand.py::test_row_order_invariance_both_modes` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_demand.py` |
| Elasticity calibration (200 trials) & duration-elasticity identity (`< 1e-9`) | [src/bondforge/demand/elasticity.py](src/bondforge/demand/elasticity.py) | `tests/test_demand.py::test_constant_elasticity_calibration_200_trials`, `tests/test_demand.py::test_duration_elasticity_identity_within_1e9` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_demand.py` |
| Vectorized `float64` fastpath (`1,509,733 bonds/s` pricing-only at `N=1M` in `evidence/benchmarks.json`), 10k parity (`< 1e-9`) & MP determinism | [src/bondforge/fastpath/engine.py](src/bondforge/fastpath/engine.py) | `tests/test_fastpath.py::test_differential_parity_10000_bonds`, `tests/test_fastpath.py::test_multiprocessing_matches_single_process` | `HYPOTHESIS_PROFILE=ci uv run pytest tests/test_fastpath.py` |
| QuantLib differential oracle (`ACT/ACT_ICMA`, `ACT/365F`, `ACT/360` full parity `< 1e-8`; all 6 conventions `< 1e-8` on coupon dates; `30/360*` mid-period exact `w`-adjustment identity `< 1e-8` in `artifacts/parity.json`) | [tests/oracle/test_quantlib_parity.py](tests/oracle/test_quantlib_parity.py) | `tests/oracle/test_quantlib_parity.py::test_quantlib_coupon_date_parity_by_convention`, `tests/oracle/test_quantlib_parity.py::test_quantlib_parity_by_convention`, `tests/oracle/test_quantlib_parity.py::test_quantlib_ex_coupon_parity`, `tests/oracle/test_quantlib_parity.py::test_quantlib_mid_period_near_coupon_parity` | `uv run pytest tests/oracle -m oracle` |
| Out-of-sample generator, adversarial boundaries, & chunked 1M stress (`< 500 MB`) | [src/bondforge/instruments/generator.py](src/bondforge/instruments/generator.py), [tests/test_adversarial.py](tests/test_adversarial.py), [tests/test_stress.py](tests/test_stress.py) | `tests/test_adversarial.py::test_out_of_sample_1000_generated_sheets_no_crash`, `tests/test_stress.py::test_stress_1m_chunked_fastpath_under_500mb` | `uv run pytest -m stress` |
| Self-contained HTML report, real JUnit invariant status & doc-truth verification | [src/bondforge/report/generator.py](src/bondforge/report/generator.py), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | `tests/test_report.py::test_report_self_contained_and_canonical_determinism`, `tests/test_docs.py::test_all_documented_test_node_ids_exist`, `tests/test_docs.py::test_all_documented_file_paths_exist` | `uv run pytest tests/test_report.py tests/test_docs.py` |
