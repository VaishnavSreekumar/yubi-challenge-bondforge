# BondForge Benchmark Results

- **Mode:** `full` (`repeats=5`, `workers=1`)
- **Machine:** `Windows-11-10.0.26200-SP0` | CPU: `Intel64 Family 6 Model 183 Stepping 1, GenuineIntel` (`28` cores) | Python `3.12.16` | NumPy `2.5.5`
- **Single-bond latency (us):** Reference mean=`880.3` (p50=`849.5`, p95=`1069.1`, p99=`1333.1`) | FastPath p50=`32.1`, p95=`35.9`, p99=`64.1`
- **Reference baseline:** Extrapolated from n=500 single-bond Decimal price_from_yield calls (mean=880.27 us +/- 97.36 us)
- **Use-case framing:** The cash-flow matrix is built once per term sheet and cached by term-sheet hash; the fast path reprices on each market tick. Pricing-only throughput is therefore the steady-state metric, while end-to-end throughput (cache build + pricing) is the cold-start metric.
- **Peak memory (`tracemalloc`, N=1,000,000):** `1514.17 MB` (`1514.17 MB` per 1M bonds)

| N | Cache Build (us/bond) | Pricing-Only (bonds/s) | End-to-End (bonds/s) | Pricing Speedup (vs Ref Extrap.) | E2E Speedup (vs Ref Extrap.) | Fast % |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 26.76 | 2,553,477 | 36,825 | 2247.8x | 32.4x | 100.0% |
| 10,000 | 28.84 | 1,328,950 | 33,788 | 1169.8x | 29.7x | 100.0% |
| 100,000 | 29.07 | 1,283,068 | 33,497 | 1129.4x | 29.5x | 100.0% |
| 1,000,000 | 30.64 | 1,509,733 | 31,944 | 1329.0x | 28.1x | 100.0% |
