"""CLI wrapper for BondForge benchmark suite."""

from __future__ import annotations

import json
from pathlib import Path

from bondforge.fastpath.bench import run_benchmarks

if __name__ == "__main__":
    res = run_benchmarks(
        quick=False,
        repeats=5,
        out_json=Path("artifacts/benchmarks.json"),
        out_md=Path("benchmarks/RESULTS.md"),
    )
    print(json.dumps(res, indent=2))
