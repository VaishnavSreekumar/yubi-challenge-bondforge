"""Typer CLI entrypoint for BondForge."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any

import typer

from bondforge import __version__
from bondforge.conventions.calendars import CalendarCoverageError, load_calendar_registry
from bondforge.instruments.cashflows import build_cash_flows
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

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "validated_term_sheets.json").write_text(validated_json, encoding="utf-8")
        (out_dir / "pricing.json").write_text(pricing_json, encoding="utf-8")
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
def bench_cmd() -> None:
    """Run throughput benchmarks (scheduled for Phase 6)."""
    typer.echo("bondforge bench: stub (benchmark suite will be wired in Phase 6).")


@app.command("report")
def report_cmd() -> None:
    """Generate pricing & invariant report (scheduled for Phase 7)."""
    typer.echo("bondforge report: stub (report generator will be wired in Phase 7).")


if __name__ == "__main__":
    app()
