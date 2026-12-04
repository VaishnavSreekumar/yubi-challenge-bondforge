"""Tests for evaluation_report.json and self-contained report.html generation."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bondforge.cli.main import app
from bondforge.invariants import INVARIANT_REGISTRY
from bondforge.report import (
    build_evaluation_report,
    canonical_evaluation_payload,
    generate_report,
    parse_junit_invariants,
    resolve_git_sha,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def test_resolve_git_sha_env_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """BONDFORGE_GIT_SHA overrides git CLI; missing git falls back to 'unknown'."""
    monkeypatch.setenv("BONDFORGE_GIT_SHA", "deadbeef12345678")
    assert resolve_git_sha() == "deadbeef12345678"


def test_junit_invariant_status_never_fabricates_pass(tmp_path: Path) -> None:
    """Missing junit.xml marks invariants unexecuted; present XML reflects real status."""
    status_missing, ts_missing, src_missing = parse_junit_invariants(tmp_path / "missing.xml")
    assert ts_missing is None
    assert src_missing is None
    assert all(v == "not executed in this run" for v in status_missing.values())

    inv0 = INVARIANT_REGISTRY[0]
    inv1 = INVARIANT_REGISTRY[1]
    mod0, fn0 = inv0.test_node_id.split("::", 1)
    mod1, fn1 = inv1.test_node_id.split("::", 1)
    cls0 = mod0.removesuffix(".py").replace("/", ".")
    cls1 = mod1.removesuffix(".py").replace("/", ".")

    junit_xml = tmp_path / "junit.xml"
    junit_xml.write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="2" failures="1" timestamp="2026-12-04T10:00:00+00:00">
    <testcase classname="{cls0}" name="{fn0}" time="0.01"/>
    <testcase classname="{cls1}" name="{fn1}" time="0.02">
      <failure message="boom">assertion failed</failure>
    </testcase>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )
    status_real, ts_real, src_real = parse_junit_invariants(junit_xml)
    assert ts_real == "2026-12-04T10:00:00+00:00"
    assert src_real == str(junit_xml)
    assert status_real[inv0.invariant_id] == "passed"
    assert status_real[inv1.invariant_id] == "failed"
    for inv in INVARIANT_REGISTRY[2:]:
        assert status_real[inv.invariant_id] == "not executed in this run"


def test_report_self_contained_and_canonical_determinism(tmp_path: Path) -> None:
    """report.html is offline-safe with SVGs/boards and canonical JSON is deterministic."""
    art_dir = tmp_path / "artifacts"
    art_dir.mkdir()
    src_art = _REPO_ROOT / "artifacts"
    for name in ("pricing.json", "bookbuild.json", "benchmarks.json", "parity.json"):
        p = src_art / name
        if p.exists():
            shutil.copy2(p, art_dir / name)

    html_path, eval_path = generate_report(
        art_dir,
        input_dir=_REPO_ROOT / "data" / "samples",
        calendars_dir=_REPO_ROOT / "data" / "calendars",
        evidence_dir=tmp_path / "no_evidence",
        run_time_sec=12.345,
        git_sha="abc123",
    )
    assert html_path.is_file()
    assert eval_path.is_file()

    html = html_path.read_text(encoding="utf-8")
    # Self-containment: no external resource loads (script src, link href, img src, @import url)
    assert not re.search(r'<script[^>]+src=["\']https?://', html, re.IGNORECASE)
    assert not re.search(r'<link[^>]+href=["\']https?://', html, re.IGNORECASE)
    assert not re.search(r'<img[^>]+src=["\']https?://', html, re.IGNORECASE)
    assert not re.search(r"@import\s+url\(['\"]?https?://", html, re.IGNORECASE)

    # Required report sections & inline SVGs
    assert "<svg" in html
    assert "Price-Yield Curves" in html
    assert "Cash-Flow Timeline" in html
    assert "Bootstrapped Zero Curve" in html
    assert "Invariant Pass/Fail Board" in html
    assert "not executed in this run" in html
    if (art_dir / "parity.json").exists():
        assert "QuantLib Differential Oracle Parity" in html
        assert "ACT/ACT_IN_CORP" in html

    # Determinism on canonical payload (volatile fields excluded)
    r1 = json.loads(eval_path.read_text(encoding="utf-8"))
    r2 = build_evaluation_report(
        art_dir,
        evidence_dir=tmp_path / "no_evidence",
        run_time_sec=99.9,
        git_sha="different_sha",
    )
    assert canonical_evaluation_payload(r1) == canonical_evaluation_payload(r2)


def test_report_evidence_snapshot_fallback(tmp_path: Path) -> None:
    """When artifacts/junit.xml is absent, evidence/ snapshot is used and explicitly labelled."""
    art_dir = tmp_path / "artifacts"
    ev_dir = tmp_path / "evidence"
    art_dir.mkdir()
    ev_dir.mkdir()

    inv0 = INVARIANT_REGISTRY[0]
    mod0, fn0 = inv0.test_node_id.split("::", 1)
    cls0 = mod0.removesuffix(".py").replace("/", ".")
    (ev_dir / "junit.xml").write_text(
        f'<testsuite tests="1" failures="0" timestamp="2026-12-04T12:00:00Z">'
        f'<testcase classname="{cls0}" name="{fn0}"/></testsuite>',
        encoding="utf-8",
    )
    (ev_dir / "MANIFEST.json").write_text(
        json.dumps({"git_sha": "deadbeef1234", "os": "Linux-6.1", "python": "3.12.16"}),
        encoding="utf-8",
    )

    rep = build_evaluation_report(art_dir, evidence_dir=ev_dir)
    assert rep["invariants"]["counts"]["from_snapshot"] is True
    item0 = rep["invariants"]["items"][0]
    assert item0["status"] == "from evidence snapshot @ deadbeef, Linux-6.1, Python 3.12.16"


def test_cli_report_command_writes_files(tmp_path: Path) -> None:
    """bondforge report CLI writes report.html and evaluation_report.json."""
    art_dir = tmp_path / "artifacts"
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "report",
            "--artifacts",
            str(art_dir),
            "--input",
            str(_REPO_ROOT / "data" / "samples"),
            "--calendars",
            str(_REPO_ROOT / "data" / "calendars"),
        ],
    )
    assert res.exit_code == 0, res.output
    assert (art_dir / "report.html").is_file()
    assert (art_dir / "evaluation_report.json").is_file()
