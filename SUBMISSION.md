Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Vaishnav Sreekumar
Institution & Roll Identifier: VIT Bhopal | 23BCE11411
GitHub Repository Link: https://github.com/VaishnavSreekumar/yubi-challenge-bondforge
Target Commit Hash: <TO_BE_FILLED_AT_FREEZE>

## 1. Problem Definition

Bond pricing requires exact day counts and holiday rules without float drift or slow `Decimal` loops. BondForge pairs a `Decimal` (`prec=34`) reference engine with a `float64` fast path, curve bootstrapping, and EBP elasticity. Indian-market scope: SEBI-style `ACT/ACT` corporate NCDs with coupon-following/redemption-preceding holidays (to be verified against SEBI master circular), RBI G-Sec `30/360` (`30E/360` stated assumption), RBI T-bill `ACT/365` yield, and staggered-redemption NCDs.

## 2. Solution Approach & Use Case

1. Desk loads NCD term sheet (`JSON`/`YAML`), calendar (`YAML`), quotes (`CSV`/`JSON`), and order book (`CSV`).
2. `bondforge.io` rejects `float` leaks and validates ISINs (Pydantic v2).
3. `bondforge.pricing` prices at yield in `Decimal` (clean/dirty/accrued, DV01, convexity, YTW).
4. `bondforge.curves` bootstraps `ACT/365F` zero curves and Z/G/I spreads; `bondforge.demand` clears EBP books (cut-off, integer allotments, elasticity CI).
5. `bondforge.fastpath` reprices ticks in `float64`, routing stubs and `money_market_final_period` to `Decimal`.

Decision trade-offs: `Decimal` truth + `float64` speed (`< 1e-9` parity) avoids drift at scale; street-convention yield matches market quoting; deterministic YTW avoids lattice overhead.

## 3. User Interface

Typer CLI (`bondforge`: `run`, `price`, `bench`, `report`, `gen`, `invariants`). `make run` (`.\scripts\run.ps1`) builds Docker and writes six artifacts in `artifacts/` (see README), including offline `report.html`.

## 4. System Architecture & Technical Approach

- **Street-convention pricing:** $P_{\text{dirty}} = \sum_{k=0}^{n-1} CF_k (1 + y/f)^{-(w + k)}$, $w = \text{yf}(s, c_1)/\text{yf}(c_0, c_1)$; standard street (ICMA-style) yield convention.
- **Dual engine:** `Decimal(prec=34, ROUND_HALF_EVEN)` prevents drift; cached `float64` matrices vectorize repricing, dispatching out-of-scope bonds to `Decimal`.
- **Yield solver:** Safeguarded Newton-Raphson with Brent fallback; converges to `|price error| < 1e-15` per 100 face or raises typed `YieldConvergenceError`.
- **Zero-curve interpolation:** $C^1$ $\ln DF$, hence continuous ($C^0$) forwards, positive when inputs imply positive forwards; Gauss-Seidel sweeps (`max 15`) reprice inputs to `< 1e-13`.
- **Elasticity:** Bid-level percentile bootstrap (`2,000` resamples, `seed=42`, cached `Decimal` yield-to-price); valid under i.i.d. investors; concentrated books widen CIs (stratified bootstrap proposed, `ADR-0006`).

## 5. Invariants, Concurrency & Edge Conditions

`INVARIANT_REGISTRY` (`INV-01`..`INV-20`): zero float leaks (`INV-01`), ISINs (`INV-02`), `ACT/ACT_IN_CORP` non-additivity (`INV-06`), round-trip `< 1e-12` (`INV-10`), callable `YTW <= YTM`; puttable optimal `YTP >= YTM` (`INV-15`), row-order allotment (`INV-16`), duration-elasticity `< 1e-9` (`INV-18`), fast-vs-ref `< 1e-9` (`INV-19`), SHA-256 determinism (`INV-20`). Adversarial tests: ex-dividend, 29 Feb, `sebi_corp`, `< 3`-level books, malformed inputs, 1,000+ generated sheets. Concurrency: multiprocessing fan-out is bit-identical to single-process; chunked `1M`-bond runs cap `tracemalloc` `< 500 MB`.

## 6. Empirical Benchmarks

Env: `Windows-11-10.0.26200-SP0`, 28-core Intel64, Python `3.12.16`, NumPy `2.5.5`:

| Metric | Value | Source |
| :--- | :--- | :--- |
| QuantLib (`ACT/ACT_ICMA`, `ACT/365F`, `ACT/360`) | `< 1e-8` full (`6.25e-13` ICMA clean) | `evidence/parity.json` |
| QuantLib (`30/360`, `30E/360`, `30E/360_ISDA`) | Coupon `< 1e-8`; `w`-identity `<= 1.34e-12` | `evidence/parity.json` |
| Round-trip & fastpath parity | `< 1e-12` round-trip; `< 1e-9` (10k) | `evidence/evaluation_report.json` |
| `N=1M` pricing-only / E2E | `1,509,733/s` (`1,329.0x`) / `31,944/s` (`28.1x`) vs ref (`880.27 us`) | `evidence/benchmarks.json` |
| Elasticity CI (200 trials) | Coverage `0.925`, false (`+0.5`) `0.035`, power `0.965` | `tests/test_demand.py` |
| Suite & coverage | `131` passed (`0` fail/skip), `16` oracle, `91.99%` | `evidence/MANIFEST.json`, `evidence/coverage.xml` |
| Linux reproducibility | CI `e2e` `make run` on `ubuntu-latest` `< 180s` gate | `.github/workflows/ci.yml` |

## 7. Trade-offs & Scalability Limits

- **Decimal vs. speed:** `Decimal` costs `~880 us/bond` (`evidence/benchmarks.json`); cached `float64` matrices trade `30.64 us/bond` setup for `1.51M bonds/s`.
- **Padding vs. ragged:** Padded `(N, K)` matrices use `1514 MB` at `1M` for vectorized `np.exp`; `chunk_size` caps RAM `< 500 MB`.
- **Smoothness vs. locality:** Fritsch-Carlson on $\ln DF$ gives $C^1$ $\ln DF$ (continuous forwards) with non-local tangents.
- **Deterministic YTW vs. stochastic:** Avoids lattice overhead for deterministic option schedules.
- **10x bottleneck & remedy:** At 10M bonds, Python schedule setup (`~30 us/bond`) dominates; streaming Parquet chunks into a mmap cache and C/Rust SIMD removes it.

## 8. AI Assistance Audit Log

Tools: **Google Antigravity** (Gemini 3.1 Pro) and **Claude** (planning/review). Caught errors (`docs/AI_AUDIT_LOG.md`):

1. **Docker bind-mount UID mismatch:** Passed on Windows, failed CI `e2e` on Linux (`PermissionError`); fixed via `--user` UID/GID mapping and `OSError` exit `2`.
2. **QuantLib oracle narrowing:** Labelled `1.67` price gaps `"pass"` with an observed bound; replaced with `ActualActual.ISMA` yield DC and exact dirty-price/duration identities (`~1e-12`).
3. **Planning errors:** Proposed 364-day T-bill basis (fixed to `ACT/365F`, RBI primer) and log-normal DGP without constant elasticity (fixed to Pareto-grid DGP).
