"""Honest, reproducible throughput, latency, memory, and solver-histogram benchmarks."""

from __future__ import annotations

import json
import os
import platform
import tracemalloc
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import numpy as np

from bondforge.conventions.calendars import RuleCalendar
from bondforge.fastpath.engine import (
    build_fast_batch,
    clear_cashflow_cache,
    price_prepared_batch,
    yield_prepared_batch,
)
from bondforge.instruments.cashflows import build_cash_flows
from bondforge.io.schema import BusinessDayConvention, CouponType, DayCount, Frequency, TermSheet
from bondforge.pricing.engine import price_from_yield


def _machine_info() -> dict[str, Any]:
    total_ram_gb: float | None = None
    try:
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            total_ram_gb = round((pages * page_size) / (1024**3), 2)
    except (ValueError, OSError):
        total_ram_gb = None

    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
        "ram_gb": total_ram_gb,
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
    }


def _sample_benchmark_sheet(idx: int) -> TermSheet:
    return TermSheet(
        issuer=f"Bench_{idx}",
        isin="IN9900000013",
        currency="INR",
        face_value=Decimal("100"),
        issue_date=date(2024, 4, 15),
        maturity_date=date(2034, 4, 15),
        coupon_type=CouponType.FIXED,
        coupon_rate=Decimal("0.0718"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCount.THIRTY_E_360,
        business_day_convention=BusinessDayConvention.UNADJUSTED,
        calendar="NONE",
    )


def _mean_std_ci(samples: list[float]) -> dict[str, float]:
    arr = np.array(samples, dtype=np.float64)
    mean = float(np.mean(arr))
    std = float(np.std(arr, ddof=1)) if arr.size > 1 else 0.0
    se = std / float(np.sqrt(arr.size)) if arr.size > 1 else 0.0
    return {
        "mean": mean,
        "std": std,
        "ci_95_low": mean - 1.96 * se,
        "ci_95_high": mean + 1.96 * se,
    }


def run_benchmarks(
    *,
    quick: bool = False,
    repeats: int = 5,
    out_json: Path | None = None,
    out_md: Path | None = None,
) -> dict[str, Any]:
    """Run latency, throughput, solver-histogram, and memory benchmarks."""
    cal = RuleCalendar(name="NONE", valid_from=date(2000, 1, 1), valid_to=date(2080, 12, 31))
    sheet = _sample_benchmark_sheet(0)
    flows = build_cash_flows(sheet, cal)
    settle = date(2026, 12, 2)
    y_dec = Decimal("0.0695")

    # 1. Single-bond latency p50 / p95 / p99 (warm-up excluded)
    n_lat = 200 if quick else 500
    for _ in range(20):
        price_from_yield(sheet, flows, y_dec, settle)

    ref_lat_us: list[float] = []
    for _ in range(n_lat):
        t0 = perf_counter_ns()
        price_from_yield(sheet, flows, y_dec, settle)
        ref_lat_us.append((perf_counter_ns() - t0) / 1_000.0)

    single_batch = build_fast_batch([sheet], settle, cal)
    y_single = np.array([0.0695], dtype=np.float64)
    for _ in range(50):
        price_prepared_batch(single_batch, y_single)

    fast_lat_us: list[float] = []
    for _ in range(n_lat):
        t0 = perf_counter_ns()
        price_prepared_batch(single_batch, y_single)
        fast_lat_us.append((perf_counter_ns() - t0) / 1_000.0)

    ref_lat_stats: dict[str, float] = {
        "p50": float(np.percentile(ref_lat_us, 50)),
        "p95": float(np.percentile(ref_lat_us, 95)),
        "p99": float(np.percentile(ref_lat_us, 99)),
        **_mean_std_ci(ref_lat_us),
    }
    fast_lat_stats: dict[str, float] = {
        "p50": float(np.percentile(fast_lat_us, 50)),
        "p95": float(np.percentile(fast_lat_us, 95)),
        "p99": float(np.percentile(fast_lat_us, 99)),
        **_mean_std_ci(fast_lat_us),
    }
    latency: dict[str, Any] = {
        "n_samples": n_lat,
        "reference_us": ref_lat_stats,
        "fastpath_us": fast_lat_stats,
    }

    # 2. Throughput: quick mode caps at N <= 10k for < 45s make run; full mode tests 1k..1M
    sizes = [1_000, 10_000] if quick else [1_000, 10_000, 100_000, 1_000_000]
    rng = np.random.default_rng(42)
    ref_mean_s_per_bond = ref_lat_stats["mean"] * 1e-6
    ref_throughput_extrap = 1.0 / ref_mean_s_per_bond

    throughput_results: list[dict[str, Any]] = []
    for n in sizes:
        sheets_n = [sheet] * n
        yields_n = rng.uniform(0.03, 0.12, size=n)

        clear_cashflow_cache()
        tb0 = perf_counter_ns()
        batch_n = build_fast_batch(sheets_n, settle, cal)
        build_s = (perf_counter_ns() - tb0) / 1e9

        # Warm-up excluded from timed repeats
        price_prepared_batch(batch_n, yields_n)

        pricing_tputs: list[float] = []
        e2e_tputs: list[float] = []
        run_times_s: list[float] = []
        last_res = None
        for _ in range(repeats):
            t0 = perf_counter_ns()
            last_res = price_prepared_batch(batch_n, yields_n)
            dt_s = (perf_counter_ns() - t0) / 1e9
            run_times_s.append(dt_s)
            pricing_tputs.append(n / dt_s)
            e2e_tputs.append(n / (build_s + dt_s))

        pricing_stats = _mean_std_ci(pricing_tputs)
        e2e_stats = _mean_std_ci(e2e_tputs)
        throughput_results.append(
            {
                "n": n,
                "matrix_build_seconds": build_s,
                "matrix_build_us_per_bond": (build_s * 1e6) / n,
                "pricing_seconds_mean": float(np.mean(run_times_s)),
                "fast_pricing_only_bonds_per_sec": pricing_stats,
                "fast_end_to_end_bonds_per_sec": e2e_stats,
                "reference_extrapolated_bonds_per_sec": ref_throughput_extrap,
                "speedup_pricing_only_vs_ref_extrap": pricing_stats["mean"] / ref_throughput_extrap,
                "speedup_end_to_end_vs_ref_extrap": e2e_stats["mean"] / ref_throughput_extrap,
                "routing": {
                    "fast_count": last_res.fast_count if last_res else n,
                    "reference_fallback_count": last_res.reference_fallback_count
                    if last_res
                    else 0,
                    "fast_pct": last_res.fast_pct if last_res else 100.0,
                },
            }
        )

    # 3. Solver iteration histogram (yield_prepared_batch on N=10k random clean prices)
    n_hist = 10_000
    batch_10k = build_fast_batch([sheet] * n_hist, settle, cal)
    y_hist = rng.uniform(0.01, 0.20, size=n_hist)
    p_hist = price_prepared_batch(batch_10k, y_hist).clean_pct
    y_solved = yield_prepared_batch(batch_10k, p_hist)
    hist_counts = Counter(int(x) for x in y_solved.iterations)
    solver_histogram = {str(k): hist_counts[k] for k in sorted(hist_counts)}

    # 4. Peak memory (1M-bond tracemalloc only in full `make bench`, never in quick `make run`)
    mem_n = 10_000 if quick else 1_000_000
    tracemalloc.start()
    mem_batch = build_fast_batch([sheet] * mem_n, settle, cal)
    mem_res = price_prepared_batch(mem_batch, rng.uniform(0.04, 0.10, size=mem_n))
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    _ = mem_res
    peak_mb_measured = peak_bytes / (1024**2)
    peak_mb_per_1m = peak_mb_measured * (1_000_000 / mem_n)

    payload: dict[str, Any] = {
        "mode": "quick" if quick else "full",
        "repeats": repeats,
        "workers": 1,
        "machine": _machine_info(),
        "latency": latency,
        "reference_baseline_methodology": (
            f"Extrapolated from n={n_lat} single-bond Decimal price_from_yield calls "
            f"(mean={ref_lat_stats['mean']:.2f} us +/- {ref_lat_stats['std']:.2f} us)"
        ),
        "throughput": throughput_results,
        "solver_iteration_histogram": solver_histogram,
        "memory": {
            "measured_n": mem_n,
            "peak_mb_measured": round(peak_mb_measured, 2),
            "peak_mb_per_1m_bonds": round(peak_mb_per_1m, 2),
        },
    }

    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if out_md is not None:
        mach = payload["machine"]
        mem_info = payload["memory"]
        header_cols = (
            "| N | Cache Build (us/bond) | Pricing-Only (bonds/s) | "
            "End-to-End (bonds/s) | Pricing Speedup (vs Ref Extrap.) | "
            "E2E Speedup (vs Ref Extrap.) | Fast % |"
        )
        lines = [
            "# BondForge Benchmark Results",
            "",
            f"- **Mode:** `{payload['mode']}` (`repeats={repeats}`, `workers=1`)",
            (
                f"- **Machine:** `{mach['os']}` | CPU: `{mach['processor']}` "
                f"(`{mach['cpu_count']}` cores) | Python `{mach['python_version']}` | "
                f"NumPy `{mach['numpy_version']}`"
            ),
            (
                f"- **Single-bond latency (us):** "
                f"Reference mean=`{ref_lat_stats['mean']:.1f}` "
                f"(p50=`{ref_lat_stats['p50']:.1f}`, p95=`{ref_lat_stats['p95']:.1f}`, "
                f"p99=`{ref_lat_stats['p99']:.1f}`) | "
                f"FastPath p50=`{fast_lat_stats['p50']:.1f}`, "
                f"p95=`{fast_lat_stats['p95']:.1f}`, p99=`{fast_lat_stats['p99']:.1f}`"
            ),
            f"- **Reference baseline:** {payload['reference_baseline_methodology']}",
            (
                "- **Use-case framing:** The cash-flow matrix is built once per term sheet "
                "and cached by term-sheet hash; the fast path reprices on each market tick. "
                "Pricing-only throughput is therefore the steady-state metric, while "
                "end-to-end throughput (cache build + pricing) is the cold-start metric."
            ),
            (
                f"- **Peak memory (`tracemalloc`, N={mem_n:,}):** "
                f"`{mem_info['peak_mb_measured']:.2f} MB` "
                f"(`{mem_info['peak_mb_per_1m_bonds']:.2f} MB` per 1M bonds)"
            ),
            "",
            header_cols,
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in throughput_results:
            tp_p = row["fast_pricing_only_bonds_per_sec"]
            tp_e = row["fast_end_to_end_bonds_per_sec"]
            lines.append(
                f"| {row['n']:,} | {row['matrix_build_us_per_bond']:.2f} | "
                f"{tp_p['mean']:,.0f} | {tp_e['mean']:,.0f} | "
                f"{row['speedup_pricing_only_vs_ref_extrap']:.1f}x | "
                f"{row['speedup_end_to_end_vs_ref_extrap']:.1f}x | "
                f"{row['routing']['fast_pct']:.1f}% |"
            )
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return payload
