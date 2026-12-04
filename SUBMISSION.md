Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Vaishnav Sreekumar
Institution & Roll Identifier: VIT Bhopal | 23BCE11411
GitHub Repository Link: https://github.com/VaishnavSreekumar/yubi-challenge-bondforge
Target Commit Hash: <TO_BE_FILLED_AT_FREEZE>

## 1. Problem Definition

Fixed-income valuation and book-building require exact day-count conventions, business-day rules, and deterministic arithmetic. Binary floating-point introduces rounding drift in monetary amounts, while pure-`Decimal` loops cannot scale to large portfolios. BondForge pairs an exact `Decimal` (`prec=34`) reference engine with a scope-guarded vectorized `float64` fast path, zero-curve bootstrapping, and EBP demand-elasticity estimation. Indian-market scope covers SEBI-style `ACT/ACT` for corporate NCDs with the coupon-following/redemption-preceding holiday rule (to be verified against SEBI master circular), RBI G-Sec `30/360` (`30E/360` variant as a stated assumption), RBI T-bill `ACT/365` yield, and staggered-redemption NCDs.

## 2. Solution Approach & Use Case

1. A debt desk loads an NCD term sheet (`JSON`/`YAML`), holiday calendar (`YAML`), market quotes (`CSV`/`JSON`), and EBP order book (`CSV`).
2. `bondforge.io` parses inputs without Python `float` leaks and validates ISIN check digits via Pydantic v2.
3. The desk prices the bond at a quoted yield in `Decimal` (`bondforge.pricing`) and inspects clean/dirty/accrued prices, DV01, convexity, and callable YTW.
4. `bondforge.curves` bootstraps a continuous `ACT/365F` zero curve and computes Z/G/I spreads.
5. `bondforge.demand` clears the EBP book and outputs cut-off yield/price, exact integer allotments, and elasticity with a 95% bootstrap CI.
6. `bondforge.fastpath` reprices the portfolio on each market tick in vectorized `float64`, routing irregular stubs and `money_market_final_period` to `Decimal`.

Decision trade-offs: `Decimal` truth + `float64` speed with enforced `< 1e-9` parity avoids float drift without sacrificing throughput; standard street-convention yield matches market quoting; deterministic YTW/YTP avoids stochastic lattice overhead for option schedules.

## 3. User Interface

The Typer CLI (`bondforge`) provides `run`, `price`, `bench`, `report`, `gen`, and `invariants`. `make run` (or `.\scripts\run.ps1`) builds a pinned Docker image and writes six artifacts in `artifacts/` (see README), including self-contained offline `report.html` (inline CSS/SVG charts, QuantLib parity table, JUnit invariant board).

## 4. System Architecture & Technical Approach

- **Street-convention pricing:** $P_{\text{dirty}} = \sum_{k=0}^{n-1} CF_k (1 + y/f)^{-(w + k)}$, $w = \text{yf}(s, c_1)/\text{yf}(c_0, c_1)$ (`ADR-0004`); standard street (ICMA-style) yield convention.
- **Dual engine:** `Decimal(prec=34, ROUND_HALF_EVEN)` prevents monetary drift; cached NumPy `float64` matrices vectorize tick repricing while dispatching out-of-scope bonds to `Decimal`.
- **Yield solver:** Safeguarded Newton-Raphson with Brent fallback; converges to `|price error| < 1e-15` per 100 face or raises typed `YieldConvergenceError`.
- **Zero-curve interpolation:** $C^1$ $\ln DF$, hence continuous ($C^0$) forwards, positive when inputs imply positive forwards; Gauss-Seidel sweeps (`max 15`) reprice inputs to `< 1e-13`.
- **Elasticity estimation:** Bid-level percentile bootstrap (`2,000` resamples, `seed=42`, cached `Decimal` yield-to-price); valid under i.i.d. investors; concentrated books widen CIs (stratified bootstrap proposed, `ADR-0006`).

## 5. Invariants, Concurrency & Edge Conditions

`INVARIANT_REGISTRY` (`INV-01`..`INV-20`) enforces: zero float leaks (`INV-01`), ISO 6166 ISINs (`INV-02`), day-count bounds and `ACT/ACT_IN_CORP` non-additivity (`INV-04`..`INV-07`), yield round-trip `< 1e-12` (`INV-10`), `D_mod`/convexity signs (`INV-11`), callable `YTW <= YTM`; puttable optimal `YTP >= YTM` (`INV-15`), row-order-invariant EBP allotment (`INV-16`), duration-elasticity identity `< 1e-9` (`INV-18`), fast-vs-reference `< 1e-9` (`INV-19`), and bit-identical SHA-256 outputs (`INV-20`). Adversarial tests cover ex-dividend negative accrued, 29 Feb, `sebi_corp` split rules, `< 3`-level books, Hypothesis garbage inputs, and 1,000+ generated sheets. Concurrency: multiprocessing fan-out is bit-identical to single-process, and chunked `1M`-bond evaluation caps `tracemalloc` peak `< 500 MB`.

## 6. Empirical Benchmarks

Environment: `Windows-11-10.0.26200-SP0`, Intel64 28-core, Python `3.12.16`, NumPy `2.5.5`:

| Metric | Value | Source |
| :--- | :--- | :--- |
| QuantLib parity (`ACT/ACT_ICMA`, `ACT/365F`, `ACT/360`) | `< 1e-8` full (`6.25e-13` ICMA clean) | `evidence/parity.json` |
| QuantLib parity (`30/360`, `30E/360`, `30E/360_ISDA`) | Coupon `< 1e-8`; `w`-identity `<= 1.34e-12` | `evidence/parity.json` |
| Round-trip & fastpath parity | `< 1e-12` round-trip; `< 1e-9` (10k bonds) | `evidence/evaluation_report.json` |
| `N=1M` pricing-only (steady-state) / E2E (cold) | `1,509,733/s` (`1,329.0x`) / `31,944/s` (`28.1x`) vs ref (`880.27 us`) | `evidence/benchmarks.json` |
| Elasticity CI calibration (200 trials) | Coverage `0.925`, false cov (`+0.5`) `0.035`, power `0.965` | `tests/test_demand.py` |
| Default suite & coverage | `131` passed (`0` fail/skip), `16` oracle passed, `91.99%` | `evidence/MANIFEST.json`, `evidence/coverage.xml` |
| Linux reproducibility | CI `e2e` `make run` on `ubuntu-latest` `< 180s` gate | `.github/workflows/ci.yml` |

## 7. Trade-offs & Scalability Limits

- **Decimal vs. speed:** `Decimal` costs `~880 us/bond` (`evidence/benchmarks.json`); cached `(N, K)` `float64` matrices trade `30.64 us/bond` setup for `1.51M bonds/s` steady-state repricing.
- **Padding vs. ragged arrays:** Zero-padded `(N, K)` matrices use `1514 MB` unchunked at `1M` but enable vectorized `np.exp`; `chunk_size` caps RAM `< 500 MB`.
- **Cubic smoothness vs. locality:** Fritsch-Carlson on $\ln DF$ gives $C^1$ forwards at the cost of non-local tangents requiring Gauss-Seidel sweeps (`ADR-0005`).
- **Deterministic YTW/YTP vs. stochastic:** Avoids lattice calibration overhead for deterministic call/put schedules.
- **10x bottleneck & remedy:** At 10M bonds, Python schedule setup (`~30 us/bond`) and `TermSheet` materialization dominate; streaming Parquet/Arrow chunks into a memory-mapped cache and a C/Rust SIMD kernel removes both.

## 8. AI Assistance Audit Log

Tools: **Google Antigravity** (Gemini 3.1 Pro) and **Claude** (planning/review). Key caught errors (full log in `docs/AI_AUDIT_LOG.md`):

1. **Docker bind-mount UID mismatch:** Passed on Windows Docker Desktop but failed CI `e2e` on Linux (`PermissionError`); fixed via `--user` UID/GID mapping and `OSError` exit code `2`.
2. **QuantLib oracle narrowing & circular bound:** Earlier checks labelled `1.67` price gaps `"pass"` and used an observed bound; replaced with `ActualActual.ISMA` yield DC and exact dirty-price/duration identities (`~1e-12`).
3. **Planning-assistant errors:** Proposed 364-day T-bill basis (corrected to `ACT/365F` per RBI primer) and log-normal elasticity DGP without constant elasticity (replaced with Pareto-grid DGP).
