"""Pytest configuration and deterministic Hypothesis profile registration."""

from __future__ import annotations

import os

from hypothesis import HealthCheck, settings

try:
    import QuantLib  # noqa: F401
except ImportError:
    collect_ignore_glob = ["oracle/*"]

settings.register_profile(
    "ci",
    derandomize=True,
    max_examples=500,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

settings.register_profile(
    "dev",
    derandomize=False,
    max_examples=200,
    deadline=None,
)

_default_profile = "ci" if os.getenv("CI") else "dev"
settings.load_profile(os.getenv("HYPOTHESIS_PROFILE", _default_profile))
