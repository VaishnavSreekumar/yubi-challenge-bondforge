"""CLI smoke, error-handling, and determinism tests."""

from __future__ import annotations

import hashlib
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

    file_a = out_a / "validated_term_sheets.json"
    file_b = out_b / "validated_term_sheets.json"
    assert file_a.is_file()
    assert file_b.is_file()

    hash_a = hashlib.sha256(file_a.read_bytes()).hexdigest()
    hash_b = hashlib.sha256(file_b.read_bytes()).hexdigest()
    assert hash_a == hash_b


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


def test_cli_stub_commands_exit_zero() -> None:
    for cmd in ("price", "bench", "report"):
        res = runner.invoke(app, [cmd])
        assert res.exit_code == 0
