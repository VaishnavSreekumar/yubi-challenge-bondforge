"""Zero-float JSON and YAML loaders for BondForge term sheets."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from bondforge.io.schema import TermSheet


class BondForgeInputError(Exception):
    """Typed, user-readable error raised for malformed or invalid input files."""

    def __init__(self, source: str, message: str) -> None:
        self.source = source
        self.message = message
        super().__init__(f"{source}: {message}")


class _DecimalSafeLoader(yaml.SafeLoader):
    """YAML SafeLoader that parses YAML float scalars directly as Decimal without float."""


def _construct_yaml_decimal(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> Decimal:
    raw = loader.construct_scalar(node)
    cleaned = raw.replace("_", "").strip()
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric literal in YAML: {raw!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"non-finite numeric literal in YAML is forbidden: {raw!r}")
    return dec


_DecimalSafeLoader.add_constructor("tag:yaml.org,2002:float", _construct_yaml_decimal)


def parse_raw_document(raw_text: str, suffix: str, source: str = "<memory>") -> Any:
    """Parse JSON or YAML text into Python objects with zero float conversions."""
    ext = suffix.lower()
    try:
        if ext == ".json":
            return json.loads(raw_text, parse_float=Decimal, parse_int=int)
        if ext in (".yaml", ".yml"):
            return yaml.load(raw_text, Loader=_DecimalSafeLoader)
    except (json.JSONDecodeError, yaml.YAMLError, ValueError) as exc:
        raise BondForgeInputError(source, f"failed to parse {ext} syntax: {exc}") from exc
    raise BondForgeInputError(
        source, f"unsupported file extension {suffix!r}; expected .json/.yaml/.yml"
    )


def load_term_sheet(path: Path) -> TermSheet:
    """Load and validate a single JSON or YAML term sheet from disk."""
    source = str(path)
    if not path.is_file():
        raise BondForgeInputError(source, "term-sheet file does not exist")
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BondForgeInputError(source, f"unable to read file: {exc}") from exc

    data = parse_raw_document(raw_text, path.suffix, source=source)
    if not isinstance(data, dict):
        raise BondForgeInputError(
            source,
            f"term sheet root must be a JSON/YAML object, got {type(data).__name__}",
        )

    try:
        return TermSheet.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in exc.errors()
        )
        raise BondForgeInputError(source, f"schema validation failed: {details}") from exc


def load_term_sheets_from_dir(directory: Path) -> list[tuple[Path, TermSheet]]:
    """Load and validate all .json/.yaml/.yml term sheets in a directory in deterministic order."""
    if not directory.is_dir():
        raise BondForgeInputError(str(directory), "input directory does not exist")

    files = sorted(
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in (".json", ".yaml", ".yml")
    )
    if not files:
        raise BondForgeInputError(str(directory), "no .json, .yaml, or .yml term sheets found")

    return [(path, load_term_sheet(path)) for path in files]
