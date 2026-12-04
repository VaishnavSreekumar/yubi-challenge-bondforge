Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Vaishnav Sreekumar
Institution & Roll Identifier: VIT Bhopal | 23BCE11411
GitHub Repository Link: https://github.com/VaishnavSreekumar/yubi-challenge-bondforge
Target Commit Hash: <TO_BE_FILLED_AT_FREEZE>

## 1. Problem Definition

Bond valuation and book-building require exact day-count conventions, holiday rules, and deterministic arithmetic without floating-point drift or slow pure-`Decimal` batch loops. BondForge pairs an exact `Decimal` (`prec=34`) reference engine with a scope-guarded `float64` fast path, curve bootstrapping, and EBP elasticity estimation. Indian-market scope covers SEBI-style `ACT/ACT` for corporate NCDs with the coupon-following/redemption-preceding holiday rule (to be verified against SEBI master circular), RBI G-Sec `30/360` (`30E/360` variant as a stated assumption), RBI T-bill `ACT/365` yield, and staggered-redemption NCDs.

## 2. Solution Approach & Use Case

1. A debt desk loads an NCD term sheet (`JSON`/`YAML`), calendar (`YAML`), quotes (`CSV`/`JSON`), and order book (`CSV`).
2. `bondforge.io` parses inputs without Python `float` leaks and validates ISINs via Pydantic v2.
3. `bondforge.pricing` prices at a quoted yield in `Decimal`, outputting clean/dirty/accrued, DV01, convexity, and YTW.
4. `bondforge.curves` bootstraps an `ACT/365F` zero curve and Z/G/I spreads; `bondforge.demand` clears the book with cut-off, integer allotments, and elasticity CI.
5. `bondforge.fastpath` reprices on each tick in `float64`, routing irregular stubs and `money_market_final_period` to `Decimal`.

Decision trade-offs: `Decimal` truth + `float64` speed with enforced `< 1e-9` parity avoids drift at scale; street-convention yield matches market quoting; deterministic YTW avoids lattice overhead.

## 3. User Interface

The Typer CLI (`bondforge`) provides `run`, `price`, `bench`, `report`, `gen`, and `invariants`. `make run` (or `.\scripts\run.ps1`) builds a pinned Docker image and writes six artifacts in `artifacts/` (see README), including offline `report.html`.

## 4. System Architecture & Technical Approach

- **Street-convention pricing:** $P_{\text{dirty}} = \sum_{k=0}^{n-1} CF_k (1 + y/f)^{-(w + k)}$, $w = \text{yf}(s, c_1)/\text{yf}(c_0, c_1)$ (`ADR-0004`); standard street (ICMA-style) yield convention.
- **Dual engine:** `Decimal(prec=34, ROUND_HALF_EVEN)` prevents drift; cached NumPy `float64` matrices vectorize tick repricing while dispatching out-of-scope bonds to `Decimal`.
- **Yield solver:** Safeguarded Newton-Raphson with Brent fallback; converges to `|price error| < 1e-15` per 100 face or raises typed `YieldConvergenceError`.
- **Zero-curve interpolation:** $C^1$ $\ln DF$, hence continuous ($C^0$) forwards, positive when inputs imply positive forwards; Gauss-Seidel sweeps (`max 15`) reprice inputs to `< 1e-13`.
- **Elasticity estimation:** Bid-level percentile bootstrap (`2,000` resamples, `seed=42`, cached `Decimal` yield-to-price); valid under i.i.d. investors; concentrated books widen CIs (stratified bootstrap proposed, `ADR-0006`).

## 5. Invariants, Concurrency & Edge Conditions

`INVARIANT_REGISTRY` (`INV-01`..`INV-20`) proves: zero float leaks (`INV-01`), ISO 6166 ISINs (`INV-02`), `ACT/ACT_IN_CORP` non-additivity (`INV-06`), round-trip `< 1e-12` (`INV-10`), callable `YTW <= YTM`; puttable optimal `YTP >= YTM` (`INV-15`), row-order-invariant allotment (`INV-16`), duration-elasticity identity `< 1e-9` (`INV-18`), fast-vs-reference `< 1e-9` (`INV-19`), and bit-identical SHA-256 outputs (`INV-20`). Adversarial tests: ex-dividend, 29 Feb, `sebi_corp`, `< 3`-level books, malformed inputs, 1,000+ generated sheets. Concurrency: multiprocessing fan-out is bit-identical to single-process; chunked `1M`-bond runs cap `tracemalloc` `< 500 MB`.

## 6. Empirical Benchmarks

Environment: `Windows-11-10.0.26200-SP0`, Intel64 28-core, Python `3.12.16`, NumPy `2.5.5`:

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
- **Smoothness vs. locality:** Fritsch-Carlson on $\ln DF$ gives $C^1$ forwards but non-local tangents (`ADR-0005`).
- **Deterministic YTW vs. stochastic:** Avoids lattice overhead for deterministic option schedules.
- **10x bottleneck & remedy:** At 10M bonds, Python schedule setup (`~30 us/bond`) dominates; streaming Parquet chunks into a mmap cache and a C/Rust SIMD kernel removes it.

## 8. AI Assistance Audit Log

Tools: **Google Antigravity** (Gemini 3.1 Pro) and **Claude** (planning/review). Key caught errors (`docs/AI_AUDIT_LOG.md`):

1. **Docker bind-mount UID mismatch:** Passed on Windows Docker Desktop but failed CI `e2e` on Linux (`PermissionError`); fixed via `--user` UID/GID mapping and `OSError` exit `2`.
2. **QuantLib oracle narrowing & circular bound:** Earlier checks labelled `1.67` price gaps `"pass"` and used an observed bound; replaced with `ActualActual.ISMA` yield DC and exact dirty-price/duration identities (`~1e-12`).
3. **Planning-assistant errors:** Proposed 364-day T-bill basis (corrected to `ACT/365F` per RBI primer) and log-normal elasticity DGP without constant elasticity (replaced with Pareto-grid DGP).
