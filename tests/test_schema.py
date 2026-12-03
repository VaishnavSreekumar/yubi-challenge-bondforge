"""Unit, edge-case, zero-float, and Hypothesis property tests for term-sheet schema & loaders."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from bondforge.io.loader import BondForgeInputError, load_term_sheet, load_term_sheets_from_dir
from bondforge.io.schema import (
    DECIMAL_CONTEXT,
    TermSheet,
    compute_isin_check_digit,
    validate_isin,
)

SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"


def _base_valid_sheet() -> dict[str, Any]:
    return {
        "issuer": "Test Issuer",
        "isin": "IN9900000013",
        "currency": "INR",
        "face_value": "100",
        "issue_date": "2024-01-15",
        "maturity_date": "2029-01-15",
        "coupon_type": "fixed",
        "coupon_rate": "0.075",
        "frequency": "semi-annual",
        "day_count": "30/360",
        "business_day_convention": "following",
        "calendar": "IN_MUMBAI",
        "end_of_month": False,
        "stub_type": "none",
        "settlement_lag": 1,
    }


def test_decimal_context_configuration() -> None:
    assert DECIMAL_CONTEXT.prec == 34
    assert DECIMAL_CONTEXT.rounding == "ROUND_HALF_EVEN"


def test_all_sample_term_sheets_validate() -> None:
    loaded = load_term_sheets_from_dir(SAMPLES_DIR)
    assert len(loaded) == 6
    isins = {sheet.isin for _, sheet in loaded}
    assert isins == {
        "IN9900000013",
        "IN9900000021",
        "IN9900000039",
        "IN9900000047",
        "US9900000053",
        "XS9900000068",
    }


def test_no_float_leak_json_and_yaml(tmp_path: Path) -> None:
    """Prove numeric literals like 0.1 and 7.18 never pass through IEEE-754 float."""
    json_payload = """{
      "issuer": "Float Leak Check JSON",
      "isin": "IN9900000013",
      "currency": "INR",
      "face_value": 100.1,
      "issue_date": "2024-01-15",
      "maturity_date": "2029-01-15",
      "coupon_type": "fixed",
      "coupon_rate": 7.18,
      "frequency": "semi-annual",
      "day_count": "30/360",
      "business_day_convention": "following",
      "calendar": "IN_MUMBAI"
    }"""
    yaml_payload = """
issuer: Float Leak Check YAML
isin: IN9900000013
currency: INR
face_value: 0.1
issue_date: 2024-01-15
maturity_date: 2029-01-15
coupon_type: fixed
coupon_rate: 7.18
frequency: semi-annual
day_count: 30/360
business_day_convention: following
calendar: IN_MUMBAI
"""
    jpath = tmp_path / "sheet.json"
    ypath = tmp_path / "sheet.yaml"
    jpath.write_text(json_payload, encoding="utf-8")
    ypath.write_text(yaml_payload, encoding="utf-8")

    jsheet = load_term_sheet(jpath)
    ysheet = load_term_sheet(ypath)

    assert isinstance(jsheet.face_value, Decimal)
    assert isinstance(jsheet.coupon_rate, Decimal)
    assert jsheet.face_value == Decimal("100.1")
    assert jsheet.coupon_rate == Decimal("7.18")
    assert str(jsheet.coupon_rate) == "7.18"

    assert isinstance(ysheet.face_value, Decimal)
    assert isinstance(ysheet.coupon_rate, Decimal)
    assert ysheet.face_value == Decimal("0.1")
    assert ysheet.coupon_rate == Decimal("7.18")
    assert str(ysheet.face_value) == "0.1"
    assert str(ysheet.coupon_rate) == "7.18"


def test_python_float_rejected_by_schema() -> None:
    bad = _base_valid_sheet()
    bad["coupon_rate"] = 0.075
    with pytest.raises(ValidationError, match="float values are forbidden"):
        TermSheet.model_validate(bad)


def test_isin_validation() -> None:
    assert validate_isin("US0378331005") == "US0378331005"
    assert validate_isin(" in9900000013 ") == "IN9900000013"
    with pytest.raises(ValueError, match="invalid check digit"):
        validate_isin("US0378331004")
    with pytest.raises(ValueError, match="must match"):
        validate_isin("BAD_ISIN")


@pytest.mark.parametrize(
    ("mutator", "expected_error"),
    [
        (
            lambda d: d.update({"maturity_date": "2020-01-01"}),
            "maturity_date",
        ),
        (
            lambda d: d.update({"maturity_date": "2024-01-15"}),
            "maturity_date",
        ),
        (
            lambda d: d.update({"face_value": "-100"}),
            "face_value",
        ),
        (
            lambda d: d.update({"face_value": "0"}),
            "face_value",
        ),
        (
            lambda d: d.update({"isin": "IN9900000019"}),
            "invalid check digit",
        ),
        (
            lambda d: d.update(
                {
                    "redemption_schedule": [
                        {"date": "2027-01-15", "amount": "40"},
                        {"date": "2029-01-15", "amount": "50"},
                    ]
                }
            ),
            "must equal face_value",
        ),
        (
            lambda d: d.update({"coupon_type": "amortising", "redemption_schedule": []}),
            "requires a non-empty redemption_schedule",
        ),
        (
            lambda d: d.update({"coupon_type": "zero", "frequency": "zero", "coupon_rate": "0.05"}),
            "cannot have non-zero coupon_rate",
        ),
        (
            lambda d: d.update(
                {"coupon_type": "discount-bill", "frequency": "annual", "coupon_rate": None}
            ),
            "requires frequency='zero'",
        ),
        (
            lambda d: d.update({"coupon_rate": None}),
            "requires coupon_rate",
        ),
        (
            lambda d: d.update({"coupon_type": "step-up", "step_schedule": []}),
            "requires a non-empty step_schedule",
        ),
        (
            lambda d: d.update({"call_schedule": [{"date": "2030-01-01", "price": "100"}]}),
            r"call_schedule\[0\]\.date",
        ),
        (
            lambda d: d.update({"unknown_field": "unexpected"}),
            "Extra inputs are not permitted",
        ),
    ],
)
def test_malformed_term_sheets_rejected(mutator: Any, expected_error: str) -> None:
    payload = _base_valid_sheet()
    mutator(payload)
    with pytest.raises(ValidationError, match=expected_error):
        TermSheet.model_validate(payload)


def test_malformed_json_and_yaml_produce_typed_error(tmp_path: Path) -> None:
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(BondForgeInputError, match="failed to parse .json syntax"):
        load_term_sheet(bad_json)

    bad_yaml = tmp_path / "broken.yaml"
    bad_yaml.write_text("issuer: [unclosed", encoding="utf-8")
    with pytest.raises(BondForgeInputError, match="failed to parse .yaml syntax"):
        load_term_sheet(bad_yaml)

    non_dict = tmp_path / "list.json"
    non_dict.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(BondForgeInputError, match="must be a JSON/YAML object"):
        load_term_sheet(non_dict)


@given(
    country=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=2, max_size=2),
    nsin=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=9, max_size=9),
)
def test_property_isin_check_digit_roundtrip(country: str, nsin: str) -> None:
    body = country + nsin
    chk = compute_isin_check_digit(body)
    valid = body + chk
    assert validate_isin(valid) == valid

    wrong_chk = str((int(chk) + 1) % 10)
    with pytest.raises(ValueError, match="invalid check digit"):
        validate_isin(body + wrong_chk)


@given(raw_text=st.text(max_size=500), ext=st.sampled_from([".json", ".yaml"]))
def test_property_garbage_files_never_crash_loader(
    tmp_path_factory: pytest.TempPathFactory, raw_text: str, ext: str
) -> None:
    tmp_dir = tmp_path_factory.mktemp("fuzz")
    fpath = tmp_dir / f"fuzz{ext}"
    fpath.write_text(raw_text, encoding="utf-8")
    try:
        sheet = load_term_sheet(fpath)
        assert isinstance(sheet, TermSheet)
        assert sheet.maturity_date > sheet.issue_date
    except BondForgeInputError:
        pass


@given(
    arbitrary=st.dictionaries(
        keys=st.text(max_size=20),
        values=st.one_of(
            st.none(),
            st.booleans(),
            st.integers(),
            st.floats(allow_nan=True, allow_infinity=True),
            st.text(max_size=30),
            st.dates(min_value=date(1990, 1, 1), max_value=date(2050, 12, 31)),
        ),
        max_size=12,
    )
)
def test_property_arbitrary_dicts_never_crash_validator(arbitrary: dict[str, Any]) -> None:
    try:
        sheet = TermSheet.model_validate(arbitrary)
        assert isinstance(sheet, TermSheet)
    except ValidationError:
        pass
