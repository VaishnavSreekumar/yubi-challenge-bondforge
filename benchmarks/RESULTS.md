# BondForge Benchmark Results

- **Mode:** `full` (`repeats=5`, `workers=1`)
- **Machine:** `Windows-11-10.0.26200-SP0` | CPU: `Intel64 Family 6 Model 183 Stepping 1, GenuineIntel` (`28` cores) | Python `3.12.16` | NumPy `2.5.5`
- **Single-bond latency (us):** Reference mean=`878.3` (p50=`851.1`, p95=`1023.3`, p99=`1238.9`) | FastPath p50=`33.1`, p95=`39.6`, p99=`82.1`
- **Reference baseline:** Extrapolated from n=500 single-bond Decimal price_from_yield calls (mean=878.30 us +/- 89.69 us)
- **Use-case framing:** The cash-flow matrix is built once per term sheet and cached by term-sheet hash; the fast path reprices on each market tick. Pricing-only throughput is therefore the steady-state metric, while end-to-end throughput (cache build + pricing) is the cold-start metric.
- **Peak memory (`tracemalloc`, N=1,000,000):** `1514.17 MB` (`1514.17 MB` per 1M bonds)

| N | Cache Build (us/bond) | Pricing-Only (bonds/s) | End-to-End (bonds/s) | Pricing Speedup (vs Ref Extrap.) | E2E Speedup (vs Ref Extrap.) | Fast % |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 27.29 | 2,433,438 | 36,097 | 2137.3x | 31.7x | 100.0% |
| 10,000 | 28.50 | 1,545,145 | 34,306 | 1357.1x | 30.1x | 100.0% |
| 100,000 | 28.52 | 1,580,646 | 34,299 | 1388.3x | 30.1x | 100.0% |
| 1,000,000 | 30.43 | 1,547,563 | 32,183 | 1359.2x | 28.3x | 100.0% |
