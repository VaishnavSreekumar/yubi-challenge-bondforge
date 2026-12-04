"""Documentation truth tests: verify every referenced file path and pytest node ID exists."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

from bondforge.invariants import INVARIANT_REGISTRY

_REPO_ROOT = Path(__file__).resolve().parents[1]

_NODE_ID_RE = re.compile(r"(tests/[A-Za-z0-9_./-]+\.py::[A-Za-z0-9_]+)")
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
_BACKTICK_PATH_RE = re.compile(
    r"`((?:src|tests|docs|data|scripts|benchmarks)/[A-Za-z0-9_./*-]+"
    r"|Makefile|Dockerfile|pyproject\.toml|uv\.lock|README\.md|REVIEWER_GUIDE\.md|SUBMISSION\.md)`"
)


def _collect_pytest_node_ids() -> set[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "--collect-only", "-q"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    nodes: set[str] = set()
    for raw in proc.stdout.splitlines():
        line = raw.strip().replace("\\", "/")
        if "::" in line and line.startswith("tests/"):
            nodes.add(line.split("[", 1)[0])
    return nodes


def _function_exists_in_ast(rel_path: str, func_name: str) -> bool:
    target = _REPO_ROOT / rel_path
    if not target.is_file():
        return False
    tree = ast.parse(target.read_text(encoding="utf-8"), filename=str(target))
    return any(
        isinstance(node, ast.FunctionDef) and node.name == func_name for node in ast.walk(tree)
    )


def _extract_doc_paths(doc_path: Path) -> set[str]:
    text = doc_path.read_text(encoding="utf-8")
    paths: set[str] = set()
    for match in _MD_LINK_RE.findall(text):
        if match.startswith(("http://", "https://", "mailto:")):
            continue
        paths.add(match)
    for match in _BACKTICK_PATH_RE.findall(text):
        if "*" in match:
            continue
        paths.add(match)
    return paths


def test_all_documented_test_node_ids_exist() -> None:
    """Every pytest node ID in INVARIANT_REGISTRY and REVIEWER_GUIDE.md exists."""
    collected = _collect_pytest_node_ids()
    reviewer_text = (_REPO_ROOT / "REVIEWER_GUIDE.md").read_text(encoding="utf-8")
    referenced = {inv.test_node_id for inv in INVARIANT_REGISTRY}
    referenced.update(_NODE_ID_RE.findall(reviewer_text))
    assert referenced, "expected at least one test node ID"

    missing: list[str] = []
    for node_id in sorted(referenced):
        if node_id in collected:
            continue
        if node_id.startswith("tests/oracle/"):
            rel_file, fn_name = node_id.split("::", 1)
            if _function_exists_in_ast(rel_file, fn_name):
                continue
        missing.append(node_id)

    assert not missing, f"Broken test node IDs in docs/registry: {missing}"


def test_all_documented_file_paths_exist() -> None:
    """Every repo file/directory path referenced in README.md and REVIEWER_GUIDE.md exists."""
    missing: list[str] = []
    for doc_name in ("README.md", "REVIEWER_GUIDE.md"):
        doc_path = _REPO_ROOT / doc_name
        for rel in sorted(_extract_doc_paths(doc_path)):
            candidate = (_REPO_ROOT / rel).resolve()
            if not candidate.exists():
                missing.append(f"{doc_name} -> {rel}")
    assert not missing, f"Broken file paths in documentation: {missing}"


def test_submission_wordcount_under_800() -> None:
    """SUBMISSION.md must stay <= 800 words (including tables and header)."""
    words = len((_REPO_ROOT / "SUBMISSION.md").read_text(encoding="utf-8").split())
    assert words <= 800, f"SUBMISSION.md has {words} words (max 800)"
