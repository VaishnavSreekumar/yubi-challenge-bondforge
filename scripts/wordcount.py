"""Count words in SUBMISSION.md (including tables and header) and enforce <= 750 words."""

from __future__ import annotations

import sys
from pathlib import Path

MAX_WORDS = 750


def count_words(path: Path) -> int:
    """Return whitespace-delimited word count of a Markdown file."""
    return len(path.read_text(encoding="utf-8").split())


def main() -> int:
    """Print word count and exit non-zero if SUBMISSION.md exceeds MAX_WORDS."""
    target = Path(__file__).resolve().parents[1] / "SUBMISSION.md"
    words = count_words(target)
    print(f"SUBMISSION.md word count: {words} / {MAX_WORDS}")
    if words > MAX_WORDS:
        print(
            f"ERROR: SUBMISSION.md exceeds {MAX_WORDS} words by {words - MAX_WORDS}.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
