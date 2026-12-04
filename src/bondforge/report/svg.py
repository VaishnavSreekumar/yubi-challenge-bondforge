"""Pure-Python inline SVG chart generators for self-contained HTML reports."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import Any

_PALETTE = ("#1d4ed8", "#0f766e", "#b45309", "#7c3aed", "#be123c", "#334155")


def _empty_svg(title: str, message: str, width: int = 640, height: int = 240) -> str:
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{escape(title)}">'
        f'<rect width="{width}" height="{height}" rx="6" fill="#f8fafc" stroke="#cbd5e1"/>'
        f'<text x="{width / 2:.1f}" y="{height / 2:.1f}" text-anchor="middle" '
        f'font-family="ui-sans-serif, system-ui, sans-serif" font-size="13" fill="#475569">'
        f"{escape(message)}</text></svg>"
    )


def _scale(val: float, lo: float, hi: float, out_lo: float, out_hi: float) -> float:
    if hi <= lo:
        return (out_lo + out_hi) / 2.0
    return out_lo + ((val - lo) / (hi - lo)) * (out_hi - out_lo)


def render_price_yield_svg(
    series: Sequence[tuple[str, Sequence[tuple[float, float]]]],
    *,
    width: int = 680,
    height: int = 300,
) -> str:
    """Render clean-price (% of face) vs. yield (%) curves as an inline SVG."""
    valid = [(label, pts) for label, pts in series if len(pts) >= 2]
    if not valid:
        return _empty_svg("Price-Yield Curves", "No price-yield series available.", width, height)

    pad_l, pad_r, pad_t, pad_b = 58.0, 20.0, 28.0, 44.0
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    all_x = [x for _, pts in valid for x, _ in pts]
    all_y = [y for _, pts in valid for _, y in pts]
    x_min, x_max = min(all_x), max(all_x)
    y_min, y_max = min(all_y), max(all_y)
    y_pad = max((y_max - y_min) * 0.06, 0.5)
    y_lo, y_hi = y_min - y_pad, y_max + y_pad

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Price-Yield Curves">',
        f'<rect width="{width}" height="{height}" rx="6" fill="#ffffff" stroke="#e2e8f0"/>',
    ]

    # Grid lines and ticks
    for i in range(5):
        frac = i / 4.0
        yv = y_lo + frac * (y_hi - y_lo)
        yp = pad_t + plot_h - frac * plot_h
        parts.append(
            f'<line x1="{pad_l:.1f}" y1="{yp:.1f}" x2="{pad_l + plot_w:.1f}" y2="{yp:.1f}" '
            f'stroke="#e2e8f0" stroke-dasharray="3,3"/>'
        )
        parts.append(
            f'<text x="{pad_l - 8:.1f}" y="{yp + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#475569">{yv:.1f}%</text>'
        )

        xv = x_min + frac * (x_max - x_min)
        xp = pad_l + frac * plot_w
        parts.append(
            f'<line x1="{xp:.1f}" y1="{pad_t:.1f}" x2="{xp:.1f}" y2="{pad_t + plot_h:.1f}" '
            f'stroke="#f1f5f9"/>'
        )
        parts.append(
            f'<text x="{xp:.1f}" y="{pad_t + plot_h + 18:.1f}" text-anchor="middle" '
            f'font-size="11" fill="#475569">{xv:.1f}%</text>'
        )

    parts.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 6:.1f}" text-anchor="middle" '
        f'font-size="11" fill="#334155">Yield to Maturity (%)</text>'
    )
    parts.append(
        f'<text x="14" y="{pad_t + plot_h / 2:.1f}" text-anchor="middle" '
        f'transform="rotate(-90 14 {pad_t + plot_h / 2:.1f})" '
        f'font-size="11" fill="#334155">Clean Price (% Face)</text>'
    )

    for idx, (label, pts) in enumerate(valid):
        color = _PALETTE[idx % len(_PALETTE)]
        coords = " ".join(
            f"{_scale(x, x_min, x_max, pad_l, pad_l + plot_w):.2f},"
            f"{_scale(y, y_lo, y_hi, pad_t + plot_h, pad_t):.2f}"
            for x, y in pts
        )
        parts.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="2.2" points="{coords}"/>'
        )
        lx = pad_l + 8 + (idx % 3) * 185
        ly = 16 + (idx // 3) * 14
        parts.append(f'<rect x="{lx}" y="{ly - 8}" width="10" height="3" fill="{color}"/>')
        parts.append(
            f'<text x="{lx + 14}" y="{ly - 4}" font-size="10" fill="#1e293b">{escape(label)}</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def render_cashflow_timeline_svg(
    isin: str,
    flows: Sequence[tuple[str, float, float]],
    *,
    width: int = 680,
    height: int = 270,
) -> str:
    """Render stacked coupon + principal cash-flow bars across payment dates."""
    if not flows:
        return _empty_svg("Cash-Flow Timeline", "No future cash flows available.", width, height)

    pad_l, pad_r, pad_t, pad_b = 58.0, 20.0, 30.0, 50.0
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    totals = [c + p for _, c, p in flows]
    max_total = max(max(totals), 1.0)
    n = len(flows)
    slot_w = plot_w / n
    bar_w = max(min(slot_w * 0.65, 28.0), 4.0)

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Cash-Flow Timeline">',
        f'<rect width="{width}" height="{height}" rx="6" fill="#ffffff" stroke="#e2e8f0"/>',
        f'<text x="{pad_l}" y="18" font-size="11" font-weight="600" fill="#0f172a">'
        f"Cash-Flow Timeline: {escape(isin)}</text>",
        f'<rect x="{width - 175}" y="9" width="10" height="10" fill="#1d4ed8"/>',
        f'<text x="{width - 161}" y="18" font-size="10" fill="#334155">Coupon</text>',
        f'<rect x="{width - 105}" y="9" width="10" height="10" fill="#0f766e"/>',
        f'<text x="{width - 91}" y="18" font-size="10" fill="#334155">Principal</text>',
    ]

    for i in range(5):
        frac = i / 4.0
        yv = frac * max_total
        yp = pad_t + plot_h - frac * plot_h
        parts.append(
            f'<line x1="{pad_l:.1f}" y1="{yp:.1f}" x2="{pad_l + plot_w:.1f}" y2="{yp:.1f}" '
            f'stroke="#e2e8f0" stroke-dasharray="3,3"/>'
        )
        parts.append(
            f'<text x="{pad_l - 6:.1f}" y="{yp + 4:.1f}" text-anchor="end" '
            f'font-size="10" fill="#475569">{yv:,.0f}</text>'
        )

    step_label = max(1, n // 6)
    for idx, (dt, cpn, prin) in enumerate(flows):
        cx = pad_l + (idx + 0.5) * slot_w
        bx = cx - bar_w / 2.0
        c_h = (cpn / max_total) * plot_h
        p_h = (prin / max_total) * plot_h
        cy = pad_t + plot_h - c_h
        py = cy - p_h
        if c_h > 0:
            parts.append(
                f'<rect x="{bx:.2f}" y="{cy:.2f}" width="{bar_w:.2f}" height="{c_h:.2f}" '
                f'fill="#1d4ed8"/>'
            )
        if p_h > 0:
            parts.append(
                f'<rect x="{bx:.2f}" y="{py:.2f}" width="{bar_w:.2f}" height="{p_h:.2f}" '
                f'fill="#0f766e"/>'
            )
        if idx % step_label == 0 or idx == n - 1:
            parts.append(
                f'<text x="{cx:.1f}" y="{pad_t + plot_h + 16:.1f}" text-anchor="middle" '
                f'font-size="9" fill="#475569">{escape(dt[:7])}</text>'
            )

    parts.append("</svg>")
    return "".join(parts)


def render_zero_curve_svg(
    points: Sequence[tuple[float, float, float]],
    *,
    width: int = 680,
    height: int = 270,
) -> str:
    """Render bootstrapped continuous zero rate (%) vs. maturity (years)."""
    if len(points) < 2:
        return _empty_svg(
            "Bootstrapped Zero Curve", "Insufficient curve nodes to plot.", width, height
        )

    pad_l, pad_r, pad_t, pad_b = 58.0, 24.0, 28.0, 42.0
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    xs = [t for t, _, _ in points]
    ys = [r for _, r, _ in points]
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    y_pad = max((y_max - y_min) * 0.15, 0.25)
    y_lo, y_hi = y_min - y_pad, y_max + y_pad

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Bootstrapped Zero Curve">',
        f'<rect width="{width}" height="{height}" rx="6" fill="#ffffff" stroke="#e2e8f0"/>',
        f'<text x="{pad_l}" y="18" font-size="11" font-weight="600" fill="#0f172a">'
        f"Bootstrapped Continuous ACT/365F Zero Curve (Monotone Cubic Log-DF)</text>",
    ]

    for i in range(5):
        frac = i / 4.0
        yv = y_lo + frac * (y_hi - y_lo)
        yp = pad_t + plot_h - frac * plot_h
        parts.append(
            f'<line x1="{pad_l:.1f}" y1="{yp:.1f}" x2="{pad_l + plot_w:.1f}" y2="{yp:.1f}" '
            f'stroke="#e2e8f0" stroke-dasharray="3,3"/>'
        )
        parts.append(
            f'<text x="{pad_l - 8:.1f}" y="{yp + 4:.1f}" text-anchor="end" '
            f'font-size="10" fill="#475569">{yv:.2f}%</text>'
        )

    coords = " ".join(
        f"{_scale(t, x_min, x_max, pad_l, pad_l + plot_w):.2f},"
        f"{_scale(r, y_lo, y_hi, pad_t + plot_h, pad_t):.2f}"
        for t, r, _ in points
    )
    parts.append(f'<polyline fill="none" stroke="#0f766e" stroke-width="2.4" points="{coords}"/>')

    for t, r, df in points:
        px = _scale(t, x_min, x_max, pad_l, pad_l + plot_w)
        py = _scale(r, y_lo, y_hi, pad_t + plot_h, pad_t)
        parts.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="4" fill="#0f766e"/>')
        parts.append(
            f'<text x="{px:.2f}" y="{py - 8:.2f}" text-anchor="middle" '
            f'font-size="9" fill="#0f172a">{r:.2f}% (DF {df:.3f})</text>'
        )
        parts.append(
            f'<text x="{px:.2f}" y="{pad_t + plot_h + 16:.1f}" text-anchor="middle" '
            f'font-size="10" fill="#475569">{t:.2f}y</text>'
        )

    parts.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 6:.1f}" text-anchor="middle" '
        f'font-size="11" fill="#334155">Maturity (Years, ACT/365F)</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_demand_curve_svg(
    book: dict[str, Any],
    *,
    width: int = 680,
    height: int = 270,
) -> str:
    """Render cumulative demand (lots) vs. dirty price with cut-off & target lines."""
    arcs = book.get("elasticity", {}).get("arc_elasticities", [])
    if not arcs:
        return _empty_svg(
            "Book-Building Demand Curve", "No demand levels available.", width, height
        )

    pts: list[tuple[float, float]] = []
    first = arcs[0]
    pts.append((float(first["price_high"]), float(first["cum_lots_low"])))
    for arc in arcs:
        pts.append((float(arc["price_low"]), float(arc["cum_lots_high"])))
    pts.sort(key=lambda pair: pair[0])

    pad_l, pad_r, pad_t, pad_b = 58.0, 24.0, 32.0, 42.0
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    xs = [p for p, _ in pts]
    ys = [q for _, q in pts]
    x_min, x_max = min(xs), max(xs)
    x_pad = max((x_max - x_min) * 0.08, 0.1)
    x_lo, x_hi = x_min - x_pad, x_max + x_pad
    y_lo, y_hi = 0.0, max(max(ys), float(book.get("target_lots", 0))) * 1.12

    cutoff_p = float(book["cut_off_dirty_price"])
    target_lots = float(book["target_lots"])
    el = book["elasticity"]
    title = (
        f"{book['isin']} ({book['allotment_mode']}) | "
        f"e={float(el['point_price_elasticity']):.2f} "
        f"[{float(el['ci_95_low']):.2f}, {float(el['ci_95_high']):.2f}]"
    )

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Book-Building Demand Curve">',
        f'<rect width="{width}" height="{height}" rx="6" fill="#ffffff" stroke="#e2e8f0"/>',
        f'<text x="{pad_l}" y="19" font-size="11" font-weight="600" fill="#0f172a">'
        f"{escape(title)}</text>",
    ]

    for i in range(5):
        frac = i / 4.0
        yv = y_lo + frac * (y_hi - y_lo)
        yp = pad_t + plot_h - frac * plot_h
        parts.append(
            f'<line x1="{pad_l:.1f}" y1="{yp:.1f}" x2="{pad_l + plot_w:.1f}" y2="{yp:.1f}" '
            f'stroke="#e2e8f0" stroke-dasharray="3,3"/>'
        )
        parts.append(
            f'<text x="{pad_l - 6:.1f}" y="{yp + 4:.1f}" text-anchor="end" '
            f'font-size="10" fill="#475569">{yv:,.0f}</text>'
        )

    coords = " ".join(
        f"{_scale(p, x_lo, x_hi, pad_l, pad_l + plot_w):.2f},"
        f"{_scale(q, y_lo, y_hi, pad_t + plot_h, pad_t):.2f}"
        for p, q in pts
    )
    parts.append(f'<polyline fill="none" stroke="#1d4ed8" stroke-width="2.4" points="{coords}"/>')

    for p, q in pts:
        px = _scale(p, x_lo, x_hi, pad_l, pad_l + plot_w)
        py = _scale(q, y_lo, y_hi, pad_t + plot_h, pad_t)
        parts.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3.5" fill="#1d4ed8"/>')

    cut_x = _scale(cutoff_p, x_lo, x_hi, pad_l, pad_l + plot_w)
    tgt_y = _scale(target_lots, y_lo, y_hi, pad_t + plot_h, pad_t)
    parts.append(
        f'<line x1="{cut_x:.2f}" y1="{pad_t:.1f}" x2="{cut_x:.2f}" y2="{pad_t + plot_h:.1f}" '
        f'stroke="#be123c" stroke-width="1.6" stroke-dasharray="5,3"/>'
    )
    parts.append(
        f'<line x1="{pad_l:.1f}" y1="{tgt_y:.2f}" x2="{pad_l + plot_w:.1f}" y2="{tgt_y:.2f}" '
        f'stroke="#b45309" stroke-width="1.4" stroke-dasharray="4,3"/>'
    )
    parts.append(
        f'<text x="{cut_x + 5:.2f}" y="{pad_t + 14:.1f}" font-size="10" fill="#be123c">'
        f"Cut-off {cutoff_p:.2f}%</text>"
    )
    parts.append(
        f'<text x="{pad_l + 6:.1f}" y="{tgt_y - 5:.2f}" font-size="10" fill="#b45309">'
        f"Target {int(target_lots)} lots</text>"
    )
    parts.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 6:.1f}" text-anchor="middle" '
        f'font-size="11" fill="#334155">Dirty Price (% Face)</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_benchmark_svg(
    throughput_rows: Sequence[dict[str, Any]],
    *,
    width: int = 680,
    height: int = 250,
) -> str:
    """Render pricing-only vs. end-to-end throughput bars across batch sizes N."""
    if not throughput_rows:
        return _empty_svg("Benchmark Throughput", "No benchmark data available.", width, height)

    pad_l, pad_r, pad_t, pad_b = 70.0, 24.0, 32.0, 42.0
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    max_tp = max(float(r["fast_pricing_only_bonds_per_sec"]["mean"]) for r in throughput_rows)
    max_tp = max(max_tp, 1.0)
    n_groups = len(throughput_rows)
    group_w = plot_w / n_groups
    bar_w = min(group_w * 0.3, 36.0)

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Benchmark Throughput">',
        f'<rect width="{width}" height="{height}" rx="6" fill="#ffffff" stroke="#e2e8f0"/>',
        f'<text x="{pad_l}" y="18" font-size="11" font-weight="600" fill="#0f172a">'
        f"FastPath Throughput (bonds/s)</text>",
        f'<rect x="{width - 220}" y="9" width="10" height="10" fill="#1d4ed8"/>',
        f'<text x="{width - 206}" y="18" font-size="10" fill="#334155">Pricing-Only</text>',
        f'<rect x="{width - 115}" y="9" width="10" height="10" fill="#0f766e"/>',
        f'<text x="{width - 101}" y="18" font-size="10" fill="#334155">End-to-End</text>',
    ]

    for i in range(5):
        frac = i / 4.0
        yv = frac * max_tp
        yp = pad_t + plot_h - frac * plot_h
        parts.append(
            f'<line x1="{pad_l:.1f}" y1="{yp:.1f}" x2="{pad_l + plot_w:.1f}" y2="{yp:.1f}" '
            f'stroke="#e2e8f0" stroke-dasharray="3,3"/>'
        )
        parts.append(
            f'<text x="{pad_l - 6:.1f}" y="{yp + 4:.1f}" text-anchor="end" '
            f'font-size="10" fill="#475569">{yv:,.0f}</text>'
        )

    for idx, row in enumerate(throughput_rows):
        cx = pad_l + (idx + 0.5) * group_w
        tp_only = float(row["fast_pricing_only_bonds_per_sec"]["mean"])
        tp_e2e = float(row["fast_end_to_end_bonds_per_sec"]["mean"])
        h1 = (tp_only / max_tp) * plot_h
        h2 = max((tp_e2e / max_tp) * plot_h, 2.0)
        parts.append(
            f'<rect x="{cx - bar_w - 2:.2f}" y="{pad_t + plot_h - h1:.2f}" '
            f'width="{bar_w:.2f}" height="{h1:.2f}" fill="#1d4ed8"/>'
        )
        parts.append(
            f'<rect x="{cx + 2:.2f}" y="{pad_t + plot_h - h2:.2f}" '
            f'width="{bar_w:.2f}" height="{h2:.2f}" fill="#0f766e"/>'
        )
        parts.append(
            f'<text x="{cx:.1f}" y="{pad_t + plot_h + 16:.1f}" text-anchor="middle" '
            f'font-size="10" fill="#334155">N={int(row["n"]):,}</text>'
        )
        parts.append(
            f'<text x="{cx - bar_w / 2 - 2:.2f}" y="{pad_t + plot_h - h1 - 4:.2f}" '
            f'text-anchor="middle" font-size="9" fill="#1e293b">'
            f"{float(row['speedup_pricing_only_vs_ref_extrap']):.0f}x</text>"
        )

    parts.append("</svg>")
    return "".join(parts)
