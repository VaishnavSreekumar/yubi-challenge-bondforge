"""Typer CLI entrypoint for BondForge."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Annotated

import typer

from bondforge import __version__
from bondforge.io.loader import BondForgeInputError, load_term_sheets_from_dir

app = typer.Typer(
    name="bondforge",
    help="BondForge: Deterministic, high-precision bond pricing engine.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)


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
) -> None:
    """Validate term sheets and run the BondForge pipeline."""
    try:
        loaded = load_term_sheets_from_dir(input_dir)
    except BondForgeInputError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    records = [
        {
            "source_file": path.name,
            "term_sheet": sheet.model_dump(mode="json"),
        }
        for path, sheet in loaded
    ]
    payload = {
        "engine_version": __version__,
        "count": len(records),
        "instruments": records,
    }
    serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    output_file = out_dir / "validated_term_sheets.json"

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        output_file.write_text(serialized, encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        typer.echo(
            f"error: cannot write to {out_dir}/ ({reason}). "
            "Check that the output directory is writable.",
            err=True,
        )
        raise typer.Exit(code=2) from None

    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    typer.echo(f"BondForge v{__version__} — validated {len(records)} term sheet(s):")
    for path, sheet in loaded:
        typer.echo(
            f"  - {path.name}: {sheet.isin} | {sheet.currency} {sheet.face_value} | "
            f"{sheet.coupon_type.value} | {sheet.day_count.value} | {sheet.frequency.value}"
        )
    typer.echo(f"Wrote {output_file} (sha256={digest[:16]}...)")


@app.command("price")
def price_cmd() -> None:
    """Price bond instruments (scheduled for Phase 3)."""
    typer.echo("bondforge price: stub (pricing engine will be wired in Phase 3).")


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
