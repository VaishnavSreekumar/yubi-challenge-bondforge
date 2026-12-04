"""Self-contained HTML report & machine-readable evaluation_report.json generator."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import jinja2
import numpy as np
import pydantic

from bondforge import __version__
from bondforge.conventions.calendars import load_calendar_registry
from bondforge.curves.bootstrap import (
    CalibrationInstrument,
    InterpolationMethod,
    bootstrap_zero_curve,
)
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.invariants import INVARIANT_REGISTRY
from bondforge.io.loader import load_term_sheets_from_dir
from bondforge.io.market import QuoteType
from bondforge.io.quotes import load_market_quotes
from bondforge.io.schema import TermSheet
from bondforge.pricing.engine import price_from_yield
from bondforge.report.svg import (
    render_benchmark_svg,
    render_cashflow_timeline_svg,
    render_demand_curve_svg,
    render_price_yield_svg,
    render_zero_curve_svg,
)

VOLATILE_REPORT_FIELDS: tuple[str, ...] = (
    "git_sha",
    "generated_at_utc",
    "run_time_sec",
    "junit_timestamp",
    "benchmarks",
)


def resolve_git_sha() -> str:
    """Resolve current Git SHA from BONDFORGE_GIT_SHA env var or git CLI, never raising."""
    env_sha = os.environ.get("BONDFORGE_GIT_SHA", "").strip()
    if env_sha and env_sha.lower() != "unknown":
        return env_sha
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        out = proc.stdout.strip()
        if proc.returncode == 0 and out:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def parse_junit_invariants(
    junit_path: Path | None,
) -> tuple[dict[str, str], str | None, str | None]:
    """Map each registered invariant to passed / failed / not executed in this run."""
    default_status = {inv.invariant_id: "not executed in this run" for inv in INVARIANT_REGISTRY}
    if junit_path is None or not junit_path.exists():
        return default_status, None, None

    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError):
        return default_status, None, None

    root = tree.getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    junit_ts = suite.attrib.get("timestamp") if suite is not None else None
    if not junit_ts:
        mtime = datetime.fromtimestamp(junit_path.stat().st_mtime, tz=UTC)
        junit_ts = mtime.isoformat()

    outcomes_by_node: dict[str, list[str]] = {}
    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        if not classname or not name:
            continue
        file_part = classname.replace(".", "/") + ".py"
        base_name = name.split("[", 1)[0]
        node_exact = f"{file_part}::{name}"
        node_base = f"{file_part}::{base_name}"

        if tc.find("failure") is not None or tc.find("error") is not None:
            outcome = "failed"
        elif tc.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "passed"

        outcomes_by_node.setdefault(node_exact, []).append(outcome)
        if node_base != node_exact:
            outcomes_by_node.setdefault(node_base, []).append(outcome)

    resolved: dict[str, str] = {}
    for inv in INVARIANT_REGISTRY:
        hits = outcomes_by_node.get(inv.test_node_id, [])
        if not hits:
            resolved[inv.invariant_id] = "not executed in this run"
        elif "failed" in hits:
            resolved[inv.invariant_id] = "failed"
        elif any(h == "passed" for h in hits):
            resolved[inv.invariant_id] = "passed"
        else:
            resolved[inv.invariant_id] = "not executed in this run"

    return resolved, junit_ts, str(junit_path)


def _read_json_optional(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return data
    return None


def _compute_report_visuals(
    input_dir: Path,
    calendars_dir: Path,
    pricing_data: dict[str, Any] | None,
    bookbuild_data: dict[str, Any] | None,
    benchmarks_data: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute inline SVG strings and convention-enriched bond rows."""
    sheets_by_isin: dict[str, TermSheet] = {}
    if input_dir.exists():
        for _, sheet in load_term_sheets_from_dir(input_dir):
            sheets_by_isin[sheet.isin] = sheet

    calendars = load_calendar_registry(calendars_dir) if calendars_dir.exists() else {}

    # Enrich pricing instruments with term-sheet conventions
    enriched_bonds: list[dict[str, Any]] = []
    display_by_isin: dict[str, dict[str, str]] = {}
    if pricing_data is not None:
        for d_row in pricing_data.get("display", []):
            display_by_isin[d_row["isin"]] = d_row
        for inst in pricing_data.get("instruments", []):
            isin = str(inst["isin"])
            sheet_opt = sheets_by_isin.get(isin)
            disp = display_by_isin.get(isin, {})
            enriched_bonds.append(
                {
                    "isin": isin,
                    "currency": inst.get("currency", ""),
                    "settlement_date": inst.get("settlement_date", ""),
                    "instrument_type": sheet_opt.coupon_type.value if sheet_opt else "unknown",
                    "day_count": sheet_opt.day_count.value if sheet_opt else "unknown",
                    "coupon_rate_pct": (
                        f"{float(sheet_opt.coupon_rate) * 100:.3f}%"
                        if sheet_opt and sheet_opt.coupon_rate is not None
                        else "0.000%"
                    ),
                    "frequency": sheet_opt.frequency.value if sheet_opt else "n/a",
                    "business_day_rule": (
                        sheet_opt.business_day_convention.value if sheet_opt else "n/a"
                    ),
                    "clean_pct": disp.get("clean_pct", inst.get("clean_pct", "")),
                    "dirty_pct": disp.get("dirty_pct", inst.get("dirty_pct", "")),
                    "accrued_pct": disp.get("accrued_pct", inst.get("accrued_pct", "")),
                    "ytm_pct": disp.get("ytm_pct", ""),
                    "modified_duration": f"{float(inst['modified_duration']):.4f}",
                    "convexity": f"{float(inst['convexity']):.2f}",
                    "dv01_pct": f"{float(inst['dv01_pct']):.5f}",
                }
            )

    # Price-yield convexity curves (using loaded term sheets + pricing settlement dates)
    py_series: list[tuple[str, list[tuple[float, float]]]] = []
    cf_isin = ""
    cf_bars: list[tuple[str, float, float]] = []
    if pricing_data is not None and calendars:
        yield_grid = [Decimal(str(bps)) / Decimal(10000) for bps in range(200, 1250, 50)]
        for inst in pricing_data.get("instruments", [])[:4]:
            isin = str(inst["isin"])
            sheet_opt = sheets_by_isin.get(isin)
            if sheet_opt is None or sheet_opt.calendar not in calendars:
                continue
            cal = calendars[sheet_opt.calendar]
            flows = build_cash_flows(sheet_opt, cal)
            settle = date.fromisoformat(str(inst["settlement_date"]))
            pts: list[tuple[float, float]] = []
            for y in yield_grid:
                p_res = price_from_yield(sheet_opt, flows, y, settle)
                pts.append((float(y) * 100.0, float(p_res.clean_pct)))
            py_series.append((isin, pts))

            if not cf_bars and len(flows) > 1:
                cf_isin = isin
                cf_bars = [
                    (cf.pay_date.isoformat(), float(cf.coupon), float(cf.principal))
                    for cf in flows
                    if cf.pay_date > settle
                ]

    # Bootstrapped INR zero curve from sample quotes if available
    curve_pts: list[tuple[float, float, float]] = []
    quotes_path = input_dir / "market_quotes.csv"
    if quotes_path.exists() and sheets_by_isin and "IN_MUMBAI" in calendars:
        quotes = load_market_quotes(quotes_path)
        inr_quotes = [
            q for q in quotes.values() if q.currency == "INR" and q.isin in sheets_by_isin
        ]
        if len(inr_quotes) >= 2:
            curve_date = inr_quotes[0].settlement_date
            cal_instrs = [
                CalibrationInstrument(
                    sheet=sheets_by_isin[q.isin],
                    quote_type=QuoteType.YIELD,
                    quote_value=q.yield_to_maturity,
                )
                for q in inr_quotes
                if q.yield_to_maturity is not None and q.settlement_date == curve_date
            ]
            if len(cal_instrs) >= 2:
                zc = bootstrap_zero_curve(
                    curve_date,
                    cal_instrs,
                    calendars["IN_MUMBAI"],
                    interpolation=InterpolationMethod.MONOTONE_CUBIC_LOG_DF,
                )
                for t_dec, nr, ln_df in zip(zc.times, zc.zero_rates, zc.log_dfs, strict=True):
                    df_val = float(ln_df.exp())
                    curve_pts.append((float(t_dec), float(nr) * 100.0, df_val))

    demand_svgs: list[dict[str, str]] = []
    if bookbuild_data is not None:
        for book in bookbuild_data.get("books", []):
            demand_svgs.append(
                {
                    "isin": str(book["isin"]),
                    "svg": render_demand_curve_svg(book),
                }
            )

    bench_svg = render_benchmark_svg(
        benchmarks_data.get("throughput", []) if benchmarks_data is not None else []
    )

    return {
        "enriched_bonds": enriched_bonds,
        "price_yield_svg": render_price_yield_svg(py_series),
        "cashflow_svg": render_cashflow_timeline_svg(cf_isin or "Sample", cf_bars),
        "zero_curve_svg": render_zero_curve_svg(curve_pts),
        "demand_svgs": demand_svgs,
        "benchmark_svg": bench_svg,
    }


def canonical_evaluation_payload(report: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of evaluation_report.json with volatile runtime fields removed."""
    cleaned = dict(report)
    for key in VOLATILE_REPORT_FIELDS:
        cleaned.pop(key, None)
    return cleaned


def build_evaluation_report(
    artifacts_dir: Path,
    *,
    run_time_sec: float | None = None,
    junit_path: Path | None = None,
    evidence_dir: Path = Path("evidence"),
    git_sha: str | None = None,
) -> dict[str, Any]:
    """Assemble machine-readable evaluation_report.json from artifacts/."""
    pricing_data = _read_json_optional(artifacts_dir / "pricing.json")
    bookbuild_data = _read_json_optional(artifacts_dir / "bookbuild.json")
    benchmarks_data = _read_json_optional(artifacts_dir / "benchmarks.json")
    parity_data = _read_json_optional(artifacts_dir / "parity.json")

    resolved_junit = junit_path if junit_path is not None else artifacts_dir / "junit.xml"
    using_snapshot = False
    snapshot_label = ""
    if not resolved_junit.exists() and (evidence_dir / "junit.xml").exists():
        resolved_junit = evidence_dir / "junit.xml"
        using_snapshot = True
        manifest = _read_json_optional(evidence_dir / "MANIFEST.json") or {}
        snap_sha = str(manifest.get("git_sha", "unknown"))[:8]
        snap_env = f"{manifest.get('os', 'unknown')}, Python {manifest.get('python', '?')}"
        snapshot_label = f"{snap_sha}, {snap_env}"

    if parity_data is None and (evidence_dir / "parity.json").exists():
        parity_data = _read_json_optional(evidence_dir / "parity.json")

    inv_status, junit_ts, junit_src = parse_junit_invariants(resolved_junit)
    invariant_items: list[dict[str, Any]] = []
    for inv in INVARIANT_REGISTRY:
        raw_status = inv_status[inv.invariant_id]
        if using_snapshot:
            if raw_status == "passed":
                display_status = f"from evidence snapshot @ {snapshot_label}"
            elif raw_status == "failed":
                display_status = f"failed in evidence snapshot @ {snapshot_label}"
            else:
                display_status = "not executed in this run"
        else:
            display_status = raw_status
        invariant_items.append(
            {
                "invariant_id": inv.invariant_id,
                "category": inv.category,
                "statement": inv.statement,
                "test_node_id": inv.test_node_id,
                "status": display_status,
            }
        )

    counts = {
        "total": len(invariant_items),
        "passed": sum(
            1
            for item in invariant_items
            if item["status"] == "passed" or item["status"].startswith("from evidence snapshot")
        ),
        "failed": sum(1 for item in invariant_items if "failed" in item["status"]),
        "not_executed": sum(
            1 for item in invariant_items if item["status"] == "not executed in this run"
        ),
        "from_snapshot": using_snapshot,
    }

    report: dict[str, Any] = {
        "versions": {
            "bondforge": __version__,
            "python": platform.python_version(),
            "numpy": np.__version__,
            "pydantic": pydantic.__version__,
            "jinja2": jinja2.__version__,
        },
        "git_sha": git_sha if git_sha is not None else resolve_git_sha(),
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "run_time_sec": round(run_time_sec, 3) if run_time_sec is not None else None,
        "junit_source": junit_src,
        "junit_timestamp": junit_ts,
        "invariants": {
            "counts": counts,
            "items": invariant_items,
        },
        "pricing": {
            "count": pricing_data.get("count", 0) if pricing_data else 0,
            "full_precision_sha256": (
                pricing_data.get("full_precision_sha256") if pricing_data else None
            ),
        },
        "bookbuild": {
            "count": bookbuild_data.get("count", 0) if bookbuild_data else 0,
            "full_precision_sha256": (
                bookbuild_data.get("full_precision_sha256") if bookbuild_data else None
            ),
            "books": (
                [
                    {
                        "isin": b["isin"],
                        "allotment_mode": b["allotment_mode"],
                        "cut_off_yield": b["cut_off_yield"],
                        "cut_off_dirty_price": b["cut_off_dirty_price"],
                        "bid_to_cover": b["bid_to_cover"],
                        "point_price_elasticity": b["elasticity"]["point_price_elasticity"],
                        "ci_95_low": b["elasticity"]["ci_95_low"],
                        "ci_95_high": b["elasticity"]["ci_95_high"],
                        "ci_reliable": b["elasticity"]["ci_reliable"],
                        "skipped_resamples": b["elasticity"]["skipped_resamples"],
                    }
                    for b in bookbuild_data.get("books", [])
                ]
                if bookbuild_data
                else []
            ),
        },
        "benchmarks": benchmarks_data,
        "parity": parity_data,
    }
    return report


def generate_report(
    artifacts_dir: Path,
    *,
    input_dir: Path = Path("data/samples"),
    calendars_dir: Path = Path("data/calendars"),
    run_time_sec: float | None = None,
    junit_path: Path | None = None,
    evidence_dir: Path = Path("evidence"),
    git_sha: str | None = None,
) -> tuple[Path, Path]:
    """Generate artifacts/evaluation_report.json and self-contained artifacts/report.html."""
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    eval_report = build_evaluation_report(
        artifacts_dir,
        run_time_sec=run_time_sec,
        junit_path=junit_path,
        evidence_dir=evidence_dir,
        git_sha=git_sha,
    )
    eval_path = artifacts_dir / "evaluation_report.json"
    eval_path.write_text(json.dumps(eval_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    pricing_data = _read_json_optional(artifacts_dir / "pricing.json")
    bookbuild_data = _read_json_optional(artifacts_dir / "bookbuild.json")
    benchmarks_data = _read_json_optional(artifacts_dir / "benchmarks.json")
    visuals = _compute_report_visuals(
        input_dir, calendars_dir, pricing_data, bookbuild_data, benchmarks_data
    )

    canonical_json = json.dumps(
        canonical_evaluation_payload(eval_report), sort_keys=True, separators=(",", ":")
    )
    canonical_sha = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()

    env = jinja2.Environment(
        loader=jinja2.PackageLoader("bondforge.report", "templates"),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    template = env.get_template("report.html.j2")
    html = template.render(
        report=eval_report,
        canonical_sha256=canonical_sha,
        benchmarks=benchmarks_data,
        parity=eval_report.get("parity"),
        **visuals,
    )
    html_path = artifacts_dir / "report.html"
    html_path.write_text(html, encoding="utf-8")
    return html_path, eval_path
