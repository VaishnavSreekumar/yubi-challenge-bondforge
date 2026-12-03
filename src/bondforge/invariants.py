"""BondForge Invariant Registry mapping every financial & engineering invariant to its test."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class InvariantRecord:
    """Single registered system invariant and its proving pytest node id."""

    invariant_id: str
    category: str
    statement: str
    test_node_id: str


INVARIANT_REGISTRY: tuple[InvariantRecord, ...] = (
    InvariantRecord(
        "INV-01",
        "Precision & IO",
        "DECIMAL_CONTEXT uses prec=34, ROUND_HALF_EVEN; zero float leaks at parse.",
        "tests/test_schema.py::test_no_float_leak_json_and_yaml",
    ),
    InvariantRecord(
        "INV-02",
        "Precision & IO",
        "ISO 6166 ISIN check-digit validation holds across valid and corrupted ISINs.",
        "tests/test_schema.py::test_property_isin_check_digit_roundtrip",
    ),
    InvariantRecord(
        "INV-03",
        "Precision & IO",
        "Malformed JSON/YAML or arbitrary dicts never crash parser; typed errors only.",
        "tests/test_schema.py::test_property_garbage_files_never_crash_loader",
    ),
    InvariantRecord(
        "INV-04",
        "Day Counts",
        "All year fractions satisfy yf >= 0 and yf(d, d) == 0.",
        "tests/test_conventions.py::test_property_day_count_non_negative_and_zero_for_identical_dates",
    ),
    InvariantRecord(
        "INV-05",
        "Day Counts",
        "Additive ACT conventions satisfy yf(a, b) + yf(b, c) == yf(a, c).",
        "tests/test_conventions.py::test_property_additive_act_conventions",
    ),
    InvariantRecord(
        "INV-06",
        "Day Counts",
        "ACT/ACT_IN_CORP is non-additive across Feb 29 and uses /366 vs /365.",
        "tests/test_conventions.py::test_act_act_in_corp_feb29_and_non_additivity",
    ),
    InvariantRecord(
        "INV-07",
        "Day Counts",
        "30/360 variants match 32 hand-computed ISDA 2006 Section 4.16 edge cases.",
        "tests/test_conventions.py::test_isda_30_360_family_table",
    ),
    InvariantRecord(
        "INV-08",
        "Calendars & Schedule",
        "Adjusted dates are business days; Modified rules never cross month ends.",
        "tests/test_conventions.py::test_property_adjusted_date_is_business_day_and_month_bounds",
    ),
    InvariantRecord(
        "INV-09",
        "Calendars & Schedule",
        "Schedule dates increase strictly from issue to maturity without gaps.",
        "tests/test_schedule.py::test_property_schedule_invariants",
    ),
    InvariantRecord(
        "INV-10",
        "Pricing & Risk",
        "Round-trip yield -> price -> yield recovers yield < 1e-12 across 1m-40Y.",
        "tests/test_pricing.py::test_property_yield_price_roundtrip_and_invariants",
    ),
    InvariantRecord(
        "INV-11",
        "Pricing & Risk",
        "Price decreases in yield, convexity > 0, analytic DV01 matches FD < 1e-6.",
        "tests/test_pricing.py::test_property_yield_price_roundtrip_and_invariants",
    ),
    InvariantRecord(
        "INV-12",
        "Pricing & Risk",
        "Regular ACT/ACT_ICMA bond at yield == coupon on coupon date prices at par.",
        "tests/test_pricing.py::test_property_par_on_coupon_date_when_yield_equals_coupon",
    ),
    InvariantRecord(
        "INV-13",
        "Pricing & Risk",
        "Sum of principal cash flows equals face_value across all instruments.",
        "tests/test_pricing.py::test_principal_sum_equals_face_all_samples",
    ),
    InvariantRecord(
        "INV-14",
        "Curves & Options",
        "Bootstrapped curves reprice inputs < 1e-10; linear/log-linear are local.",
        "tests/test_curves.py::test_sequential_locality_invariant",
    ),
    InvariantRecord(
        "INV-15",
        "Curves & Options",
        "Callable YTW <= YTM always; puttable optimal put yield >= YTM always.",
        "tests/test_options.py::test_property_callable_ytw_and_puttable_ytp_invariants",
    ),
    InvariantRecord(
        "INV-16",
        "Demand & Elasticity",
        "EBP allotment conserves lots and is row-order invariant in both modes.",
        "tests/test_demand.py::test_row_order_invariance_both_modes",
    ),
    InvariantRecord(
        "INV-17",
        "Demand & Elasticity",
        "200-trial calibration achieves [0.90, 0.99] CI coverage; false cov <= 0.20.",
        "tests/test_demand.py::test_constant_elasticity_calibration_200_trials",
    ),
    InvariantRecord(
        "INV-18",
        "Demand & Elasticity",
        "Duration-elasticity identity e_P == -e_y / (D_mod * y) holds < 1e-9.",
        "tests/test_demand.py::test_duration_elasticity_identity_within_1e9",
    ),
    InvariantRecord(
        "INV-19",
        "FastPath & Parity",
        "10,000-bond vectorized fastpath matches Decimal reference < 1e-9.",
        "tests/test_fastpath.py::test_differential_parity_10000_bonds",
    ),
    InvariantRecord(
        "INV-20",
        "Determinism",
        "CLI pipeline produces bit-identical SHA-256 hashes across repeated runs.",
        "tests/test_cli.py::test_cli_run_samples_deterministic",
    ),
)
