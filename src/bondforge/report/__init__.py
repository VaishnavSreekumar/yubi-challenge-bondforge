"""Report generation package."""

from bondforge.report.generator import (
    VOLATILE_REPORT_FIELDS,
    build_evaluation_report,
    canonical_evaluation_payload,
    generate_report,
    parse_junit_invariants,
    resolve_git_sha,
)

__all__ = [
    "VOLATILE_REPORT_FIELDS",
    "build_evaluation_report",
    "canonical_evaluation_payload",
    "generate_report",
    "parse_junit_invariants",
    "resolve_git_sha",
]
