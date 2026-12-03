# BondForge — Yubi Engineering Campus Challenge Submission

- **Problem:** Problem 1 — High-Precision Bond Pricing Engine
- **Language / Runtime:** Python 3.12 (`uv`-managed, `uv.lock` committed)
- **Container:** Multi-stage `Dockerfile` with `python:3.12-slim` and `ghcr.io/astral-sh/uv:0.13.12` pinned by `sha256` digest, non-root user, no network access at runtime.
- **Reference Precision:** `decimal.Decimal` with explicit `Context(prec=34, rounding=ROUND_HALF_EVEN)`; zero `float` values in the reference path, including at JSON/YAML parse time.
- **Sample Data:** All files in `data/samples/` are illustrative synthetic term sheets and quotes, not real securities.
