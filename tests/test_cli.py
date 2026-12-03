"""CLI smoke, error-handling, pricing, and determinism tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from typer.testing import CliRunner

from bondforge.cli.main import app

runner = CliRunner()
SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "samples"


def test_cli_run_samples_deterministic(tmp_path: Path) -> None:
    out_a = tmp_path / "out_a"
    out_b = tmp_path / "out_b"

    res_a = runner.invoke(app, ["run", "--input", str(SAMPLES_DIR), "--out", str(out_a)])
    res_b = runner.invoke(app, ["run", "--input", str(SAMPLES_DIR), "--out", str(out_b)])

    assert res_a.exit_code == 0, res_a.output
    assert res_b.exit_code == 0, res_b.output

    for fname in ("validated_term_sheets.json", "pricing.json", "bookbuild.json"):
        fa = out_a / fname
        fb = out_b / fname
        assert fa.is_file()
        assert fb.is_file()
        assert (
            hashlib.sha256(fa.read_bytes()).hexdigest()
            == hashlib.sha256(fb.read_bytes()).hexdigest()
        )

    pricing = json.loads((out_a / "pricing.json").read_text(encoding="utf-8"))
    assert pricing["count"] == 6
    assert len(pricing["display"]) == 6
    assert "full_precision_sha256" in pricing

    bb = json.loads((out_a / "bookbuild.json").read_text(encoding="utf-8"))
    assert bb["count"] == 2
    assert "full_precision_sha256" in bb


def test_cli_price_yield_and_price_modes() -> None:
    sheet = SAMPLES_DIR / "01_in_gsec_30_360_semi.json"
    res_y = runner.invoke(
        app, ["price", "--sheet", str(sheet), "--yield", "0.0695", "--settle", "2026-12-02"]
    )
    assert res_y.exit_code == 0, res_y.output
    data_y = json.loads(res_y.output)
    clean_pct = data_y["full_precision"]["clean_pct"]

    res_p = runner.invoke(
        app, ["price", "--sheet", str(sheet), "--price", clean_pct, "--settle", "2026-12-02"]
    )
    assert res_p.exit_code == 0, res_p.output
    data_p = json.loads(res_p.output)
    assert abs(float(data_p["full_precision"]["ytm"]) - 0.0695) < 1e-11


def test_cli_run_rejects_malformed_input_without_traceback(tmp_path: Path) -> None:
    bad_dir = tmp_path / "bad_inputs"
    bad_dir.mkdir()
    (bad_dir / "bad.json").write_text('{"issuer": "X"}', encoding="utf-8")

    result = runner.invoke(app, ["run", "--input", str(bad_dir), "--out", str(tmp_path / "out")])
    assert result.exit_code == 1
    assert "ERROR:" in result.output
    assert "Traceback" not in result.output


def test_cli_run_unwritable_output_exits_two_without_traceback(tmp_path: Path) -> None:
    not_a_dir = tmp_path / "occupied_file"
    not_a_dir.write_text("blocker", encoding="utf-8")

    result = runner.invoke(app, ["run", "--input", str(SAMPLES_DIR), "--out", str(not_a_dir)])
    assert result.exit_code == 2
    assert "error: cannot write to" in result.output
    assert "Traceback" not in result.output


def test_cli_stub_commands_exit_zero(tmp_path: Path) -> None:
    res_bench = runner.invoke(
        app,
        [
            "bench",
            "--quick",
            "--repeats",
            "1",
            "--out",
            str(tmp_path / "b.json"),
            "--md",
            str(tmp_path / "b.md"),
        ],
    )
    assert res_bench.exit_code == 0
    assert (tmp_path / "b.json").is_file()

    res_report = runner.invoke(app, ["report"])
    assert res_report.exit_code == 0
