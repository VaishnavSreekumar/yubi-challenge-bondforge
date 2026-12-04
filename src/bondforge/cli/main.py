"""Typer CLI entrypoint for BondForge."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any

import typer

from bondforge import __version__
from bondforge.conventions.calendars import CalendarCoverageError, load_calendar_registry
from bondforge.demand.bookbuild import allocate_book, price_distinct_yields
from bondforge.demand.elasticity import (
    InsufficientDemandLevelsError,
    UndefinedYieldElasticityError,
    compute_elasticity,
)
from bondforge.demand.orderbook import load_order_book_csv
from bondforge.fastpath.bench import run_benchmarks
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.instruments.generator import generate_random_term_sheets
from bondforge.invariants import INVARIANT_REGISTRY
from bondforge.io.loader import BondForgeInputError, load_term_sheet, load_term_sheets_from_dir
from bondforge.io.quotes import load_market_quotes
from bondforge.io.schema import DECIMAL_CONTEXT, TermSheet
from bondforge.pricing.engine import (
    InvalidYieldError,
    PricingInputError,
    YieldConvergenceError,
    price_from_yield,
    risk_measures,
    yield_from_price,
)
from bondforge.report import generate_report

app = typer.Typer(
    name="bondforge",
    help="BondForge: Deterministic, high-precision bond pricing engine.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)

_PRICE_DISPLAY_Q = Decimal("0.000001")
_YIELD_PCT_DISPLAY_Q = Decimal("0.0001")
_DEFAULT_CALENDARS_DIR = Path("data/calendars")


def _round_display(val: Decimal, quant: Decimal) -> str:
    return str(val.quantize(quant, rounding=ROUND_HALF_EVEN))


def _price_instrument_record(
    sheet: TermSheet,
    settle_date: date,
    calendars_dir: Path,
    *,
    ytm: Decimal | None = None,
    clean_price_pct: Decimal | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Compute full-precision pricing + risk dict and display block for one instrument."""
    calendars = load_calendar_registry(calendars_dir)
    if sheet.calendar not in calendars:
        raise BondForgeInputError(
            sheet.isin, f"calendar {sheet.calendar!r} not found in {calendars_dir}"
        )
    cal = calendars[sheet.calendar]
    flows = build_cash_flows(sheet, cal)

    iterations = 0
    solver_method = "direct_yield"
    price_err_pct = Decimal(0)

    if ytm is not None:
        resolved_ytm = ytm
    elif clean_price_pct is not None:
        y_res = yield_from_price(sheet, flows, clean_price_pct, settle_date)
        resolved_ytm = y_res.ytm
        iterations = y_res.iterations
        solver_method = y_res.method
        price_err_pct = y_res.price_error_pct
    else:
        raise PricingInputError("either yield or clean price must be provided")

    p_res = price_from_yield(sheet, flows, resolved_ytm, settle_date)
    r_res = risk_measures(sheet, flows, resolved_ytm, settle_date)
    ytm_pct = DECIMAL_CONTEXT.multiply(resolved_ytm, Decimal(100))

    full_precision: dict[str, Any] = {
        "isin": sheet.isin,
        "currency": sheet.currency,
        "settlement_date": settle_date.isoformat(),
        "ytm": str(resolved_ytm),
        "dirty_price": str(p_res.dirty_price),
        "clean_price": str(p_res.clean_price),
        "accrued_interest": str(p_res.accrued_interest),
        "dirty_pct": str(p_res.dirty_pct),
        "clean_pct": str(p_res.clean_pct),
        "accrued_pct": str(p_res.accrued_pct),
        "is_ex_dividend": p_res.is_ex_dividend,
        "macaulay_duration": str(r_res.macaulay_duration),
        "modified_duration": str(r_res.modified_duration),
        "convexity": str(r_res.convexity),
        "dv01": str(r_res.dv01),
        "dv01_pct": str(r_res.dv01_pct),
        "effective_duration": str(r_res.effective_duration),
        "solver_method": solver_method,
        "solver_iterations": iterations,
        "solver_price_error_pct": str(price_err_pct),
    }
    display: dict[str, str] = {
        "clean_pct": _round_display(p_res.clean_pct, _PRICE_DISPLAY_Q),
        "dirty_pct": _round_display(p_res.dirty_pct, _PRICE_DISPLAY_Q),
        "accrued_pct": _round_display(p_res.accrued_pct, _PRICE_DISPLAY_Q),
        "ytm_pct": _round_display(ytm_pct, _YIELD_PCT_DISPLAY_Q),
    }
    return full_precision, display


@app.command("run")
def run_pipeline(
    input_dir: Annotated[
        Path,
        typer.Option("--input", "-i", help="Directory containing term-sheet JSON/YAML files."),
    ] = Path("data/samples"),
    out_dir: Annotated[
        Path,
        typer.Option("--out", "-o", help="Directory where output artifacts will be written."),
    ] = Path("artifacts"),
    calendars_dir: Annotated[
        Path,
        typer.Option("--calendars", "-c", help="Directory containing calendar YAML files."),
    ] = _DEFAULT_CALENDARS_DIR,
) -> None:
    """Validate term sheets, price all sample instruments, and write deterministic artifacts."""
    pipeline_t0 = time.perf_counter()
    try:
        loaded = load_term_sheets_from_dir(input_dir)
        quotes_path = input_dir / "market_quotes.csv"
        quotes = load_market_quotes(quotes_path) if quotes_path.is_file() else {}
    except BondForgeInputError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    validated_records = [
        {
            "source_file": path.name,
            "term_sheet": sheet.model_dump(mode="json"),
        }
        for path, sheet in loaded
    ]
    validated_payload = {
        "engine_version": __version__,
        "count": len(validated_records),
        "instruments": validated_records,
    }
    validated_json = json.dumps(validated_payload, indent=2, sort_keys=True) + "\n"

    full_records: list[dict[str, Any]] = []
    display_records: list[dict[str, Any]] = []
    try:
        for path, sheet in loaded:
            quote = quotes.get(sheet.isin)
            if quote is not None:
                settle = quote.settlement_date
                full_rec, disp_rec = _price_instrument_record(
                    sheet, settle, calendars_dir, ytm=quote.yield_to_maturity
                )
            else:
                settle = sheet.issue_date
                fallback_ytm = (
                    sheet.coupon_rate if sheet.coupon_rate is not None else Decimal("0.05")
                )
                full_rec, disp_rec = _price_instrument_record(
                    sheet, settle, calendars_dir, ytm=fallback_ytm
                )
            full_rec["source_file"] = path.name
            full_records.append(full_rec)
            display_records.append({"isin": sheet.isin, **disp_rec})
    except (
        BondForgeInputError,
        CalendarCoverageError,
        InvalidYieldError,
        PricingInputError,
        YieldConvergenceError,
    ) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    full_block = {
        "engine_version": __version__,
        "count": len(full_records),
        "instruments": full_records,
    }
    full_canonical = json.dumps(full_block, sort_keys=True, separators=(",", ":"))
    full_hash = hashlib.sha256(full_canonical.encode("utf-8")).hexdigest()

    pricing_payload = {
        **full_block,
        "full_precision_sha256": full_hash,
        "display": display_records,
    }
    pricing_json = json.dumps(pricing_payload, indent=2, sort_keys=True) + "\n"

    # Book-building & elasticity on orderbook_*.csv
    sheet_by_isin = {sheet.isin: sheet for _, sheet in loaded}
    calendars = load_calendar_registry(calendars_dir)
    orderbook_files = sorted(input_dir.glob("orderbook_*.csv"))
    bookbuild_records: list[dict[str, Any]] = []
    try:
        for ob_path in orderbook_files:
            ob = load_order_book_csv(ob_path)
            if ob.isin not in sheet_by_isin:
                raise BondForgeInputError(
                    str(ob_path), f"order book ISIN {ob.isin} not found in term sheets"
                )
            ob_sheet = sheet_by_isin[ob.isin]
            ob_flows = build_cash_flows(ob_sheet, calendars[ob_sheet.calendar])
            p_cache = price_distinct_yields(ob_sheet, ob_flows, ob.bids, ob.settlement_date)
            bb = allocate_book(ob, ob_sheet, ob_flows, price_cache=p_cache)
            el = compute_elasticity(
                ob.bids,
                bb.demand_curve,
                ob_sheet,
                ob_flows,
                ob.settlement_date,
                bb.cut_off_yield,
                bb.cut_off_dirty_price,
                n_resamples=2000,
                seed=42,
            )
            bookbuild_records.append(
                {
                    "source_file": ob_path.name,
                    "isin": bb.isin,
                    "settlement_date": bb.settlement_date.isoformat(),
                    "allotment_mode": bb.allotment_mode.value,
                    "tie_break_mode": bb.tie_break_mode.value,
                    "target_lots": bb.target_lots,
                    "total_demand_lots": bb.total_demand_lots,
                    "total_allotted_lots": bb.total_allotted_lots,
                    "bid_to_cover": str(bb.bid_to_cover),
                    "cut_off_yield": str(bb.cut_off_yield),
                    "cut_off_dirty_price": str(bb.cut_off_dirty_price),
                    "weighted_avg_yield": str(bb.weighted_avg_yield),
                    "elasticity": {
                        "point_price_elasticity": f"{el.point_price_elasticity:.12g}",
                        "ci_95_low": f"{el.ci_95_low:.12g}",
                        "ci_95_high": f"{el.ci_95_high:.12g}",
                        "bootstrap_resamples": el.bootstrap_resamples,
                        "skipped_resamples": el.skipped_resamples,
                        "ci_reliable": el.ci_reliable,
                        "yield_elasticity": f"{el.yield_elasticity:.12g}",
                        "modified_duration_at_cutoff": str(el.modified_duration_at_cutoff),
                        "arc_elasticities": [
                            {
                                "price_high": str(arc.price_high),
                                "price_low": str(arc.price_low),
                                "cum_lots_low": arc.cum_lots_low,
                                "cum_lots_high": arc.cum_lots_high,
                                "arc_elasticity": f"{arc.arc_elasticity:.12g}",
                            }
                            for arc in el.arc_elasticities
                        ],
                    },
                    "allotments": [
                        {
                            "investor_id": a.investor_id,
                            "bid_lots": a.bid_lots,
                            "bid_yield": str(a.bid_yield),
                            "allotted_lots": a.allotted_lots,
                            "clearing_yield": str(a.clearing_yield),
                        }
                        for a in bb.allotments
                    ],
                }
            )
    except (
        BondForgeInputError,
        InsufficientDemandLevelsError,
        UndefinedYieldElasticityError,
        CalendarCoverageError,
        InvalidYieldError,
        PricingInputError,
    ) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    bb_block = {
        "engine_version": __version__,
        "count": len(bookbuild_records),
        "books": bookbuild_records,
    }
    bb_canonical = json.dumps(bb_block, sort_keys=True, separators=(",", ":"))
    bb_hash = hashlib.sha256(bb_canonical.encode("utf-8")).hexdigest()
    bookbuild_json = (
        json.dumps({**bb_block, "full_precision_sha256": bb_hash}, indent=2, sort_keys=True) + "\n"
    )

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "validated_term_sheets.json").write_text(validated_json, encoding="utf-8")
        (out_dir / "pricing.json").write_text(pricing_json, encoding="utf-8")
        if bookbuild_records:
            (out_dir / "bookbuild.json").write_text(bookbuild_json, encoding="utf-8")
        bench_res = run_benchmarks(quick=True, repeats=3, out_json=out_dir / "benchmarks.json")
        html_path, eval_path = generate_report(
            out_dir,
            input_dir=input_dir,
            calendars_dir=calendars_dir,
            run_time_sec=time.perf_counter() - pipeline_t0,
        )
    except OSError as exc:
        reason = exc.strerror or str(exc)
        typer.echo(
            f"error: cannot write to {out_dir}/ ({reason}). "
            "Check that the output directory is writable.",
            err=True,
        )
        raise typer.Exit(code=2) from None

    typer.echo(f"BondForge v{__version__} — validated and priced {len(full_records)} bond(s):")
    for rec, disp in zip(full_records, display_records, strict=True):
        typer.echo(
            f"  - {rec['isin']}: clean={disp['clean_pct']}% | dirty={disp['dirty_pct']}% | "
            f"ytm={disp['ytm_pct']}% | mod_dur={rec['modified_duration'][:8]}"
        )
    typer.echo(f"Wrote {out_dir / 'pricing.json'} (full_precision_sha256={full_hash[:16]}...)")
    if bookbuild_records:
        typer.echo(
            f"Wrote {out_dir / 'bookbuild.json'} for {len(bookbuild_records)} book(s) "
            f"(sha256={bb_hash[:16]}...)"
        )
    t10k = next((r for r in bench_res["throughput"] if r["n"] == 10_000), None)
    if t10k is not None:
        typer.echo(
            f"Wrote {out_dir / 'benchmarks.json'} "
            f"(N=10k pricing-only: {t10k['fast_pricing_only_bonds_per_sec']['mean']:,.0f} bonds/s, "
            f"{t10k['speedup_pricing_only_vs_ref_extrap']:.1f}x vs extrapolated ref)"
        )
    typer.echo(f"Wrote {html_path} & {eval_path}")


@app.command("price")
def price_cmd(
    sheet_path: Annotated[
        Path,
        typer.Option("--sheet", "-s", help="Path to term-sheet JSON/YAML file."),
    ],
    settle: Annotated[
        str,
        typer.Option("--settle", "-d", help="Settlement date (YYYY-MM-DD)."),
    ],
    ytm: Annotated[
        str | None,
        typer.Option("--yield", "-y", help="Yield to maturity as decimal (e.g. 0.0718)."),
    ] = None,
    price: Annotated[
        str | None,
        typer.Option("--price", "-p", help="Clean price as % of face (e.g. 101.25)."),
    ] = None,
    calendars_dir: Annotated[
        Path,
        typer.Option("--calendars", "-c", help="Directory containing calendar YAML files."),
    ] = _DEFAULT_CALENDARS_DIR,
) -> None:
    """Price a single bond term sheet from yield or clean price."""
    if (ytm is None) == (price is None):
        typer.echo("ERROR: provide exactly one of --yield or --price.", err=True)
        raise typer.Exit(code=1)

    try:
        settle_date = date.fromisoformat(settle.strip())
        ytm_dec = Decimal(ytm.strip()) if ytm is not None else None
        price_dec = Decimal(price.strip()) if price is not None else None
        sheet = load_term_sheet(sheet_path)
        full_rec, disp_rec = _price_instrument_record(
            sheet,
            settle_date,
            calendars_dir,
            ytm=ytm_dec,
            clean_price_pct=price_dec,
        )
    except (
        ValueError,
        InvalidOperation,
        BondForgeInputError,
        CalendarCoverageError,
        InvalidYieldError,
        PricingInputError,
        YieldConvergenceError,
    ) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    output = {"full_precision": full_rec, "display": disp_rec}
    typer.echo(json.dumps(output, indent=2, sort_keys=True))


@app.command("bench")
def bench_cmd(
    out: Annotated[
        Path,
        typer.Option("--out", "-o", help="Output path for benchmarks JSON."),
    ] = Path("artifacts/benchmarks.json"),
    md: Annotated[
        Path | None,
        typer.Option("--md", help="Optional Markdown summary output path."),
    ] = Path("benchmarks/RESULTS.md"),
    quick: Annotated[
        bool,
        typer.Option("--quick", help="Run reduced benchmark (1k, 10k, 100k)."),
    ] = False,
    repeats: Annotated[
        int,
        typer.Option("--repeats", help="Repeated timing runs per batch size."),
    ] = 5,
) -> None:
    """Run honest latency, throughput, memory, and solver-histogram benchmarks."""
    res = run_benchmarks(quick=quick, repeats=repeats, out_json=out, out_md=md)
    typer.echo(
        f"Wrote {out} (mode={res['mode']}, mem_per_1M={res['memory']['peak_mb_per_1m_bonds']} MB)"
    )
    for row in res["throughput"]:
        tp = row["fast_pricing_only_bonds_per_sec"]
        typer.echo(
            f"  N={row['n']:>9,}: {tp['mean']:>12,.0f} bonds/s "
            f"({row['speedup_pricing_only_vs_ref_extrap']:.1f}x vs ref extrap, "
            f"fast={row['routing']['fast_pct']:.1f}%)"
        )


@app.command("report")
def report_cmd(
    artifacts_dir: Annotated[
        Path,
        typer.Option("--artifacts", "-a", help="Directory containing JSON/JUnit artifacts."),
    ] = Path("artifacts"),
    input_dir: Annotated[
        Path,
        typer.Option("--input", "-i", help="Directory containing term-sheet JSON/YAML files."),
    ] = Path("data/samples"),
    calendars_dir: Annotated[
        Path,
        typer.Option("--calendars", "-c", help="Directory containing calendar YAML files."),
    ] = _DEFAULT_CALENDARS_DIR,
    junit_path: Annotated[
        Path | None,
        typer.Option("--junit", help="Optional pytest junit.xml path for invariant status."),
    ] = None,
) -> None:
    """Render self-contained artifacts/report.html and evaluation_report.json."""
    html_path, eval_path = generate_report(
        artifacts_dir,
        input_dir=input_dir,
        calendars_dir=calendars_dir,
        junit_path=junit_path,
    )
    typer.echo(
        f"BondForge v{__version__} — {len(INVARIANT_REGISTRY)} invariants registered. "
        f"Wrote {html_path} & {eval_path}"
    )


@app.command("gen")
def gen_cmd(
    n: Annotated[int, typer.Option("--n", help="Number of term sheets to generate.")] = 100,
    seed: Annotated[int, typer.Option("--seed", help="Random seed.")] = 42,
    out: Annotated[Path, typer.Option("--out", "-o", help="Output JSONL/JSON directory.")] = Path(
        "artifacts/generated"
    ),
) -> None:
    """Generate N random valid out-of-sample term sheets."""
    sheets = generate_random_term_sheets(n, seed=seed)
    out.mkdir(parents=True, exist_ok=True)
    out_file = out / f"generated_{n}_seed_{seed}.json"
    payload = [s.model_dump(mode="json") for s in sheets]
    out_file.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    typer.echo(f"Generated {len(sheets)} valid term sheets -> {out_file}")


@app.command("invariants")
def invariants_cmd() -> None:
    """Print the registered BondForge invariants table."""
    typer.echo(f"{'ID':<8} | {'Category':<20} | {'Statement':<65} | {'Test Node'}")
    typer.echo("-" * 130)
    for inv in INVARIANT_REGISTRY:
        typer.echo(
            f"{inv.invariant_id:<8} | {inv.category:<20} | {inv.statement:<65} | {inv.test_node_id}"
        )


if __name__ == "__main__":
    app()
