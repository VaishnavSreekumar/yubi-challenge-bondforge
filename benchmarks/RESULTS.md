# BondForge Benchmark Results

- **Mode:** `full` (`repeats=5`)
- **Machine:** `Windows-11-10.0.26200-SP0` | CPU: `Intel64 Family 6 Model 183 Stepping 1, GenuineIntel` (`28` cores) | Python `3.12.16` | NumPy `2.5.5`
- **Single-bond latency (us):** Reference p50=`838.5`, p95=`892.9`, p99=`1053.8` | FastPath p50=`32.2`, p95=`34.3`, p99=`41.5`
- **Peak memory (`tracemalloc`):** `1514.17 MB` per 1M bonds

| N | Matrix Build (s) | Fast Mean (bonds/s) | Fast 95% CI (bonds/s) | Speedup vs Ref | Fast Routed % |
| ---: | ---: | ---: | :---: | ---: | ---: |
| 1,000 | 0.0276 | 2,514,863 | [2,085,333, 2,944,393] | 2124.0x | 100.0% |
| 10,000 | 0.2649 | 1,526,769 | [1,456,368, 1,597,169] | 1289.5x | 100.0% |
| 100,000 | 2.8950 | 1,518,945 | [1,493,124, 1,544,766] | 1282.9x | 100.0% |
| 1,000,000 | 29.0468 | 1,509,492 | [1,473,978, 1,545,006] | 1274.9x | 100.0% |
