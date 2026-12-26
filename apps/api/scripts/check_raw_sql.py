"""CI grep: fail if application code interpolates SQL with f-strings."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src"
PATTERNS = (
    re.compile(r"""text\(\s*f["']"""),
    re.compile(r"""execute\(\s*f["']"""),
    re.compile(r"""executemany\(\s*f["']"""),
)


def main() -> int:
    violations: list[str] = []
    for path in ROOT.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for idx, line in enumerate(source.splitlines(), start=1):
            if any(pattern.search(line) for pattern in PATTERNS):
                violations.append(f"{path.relative_to(ROOT.parent)}:{idx}: {line.strip()}")
    if violations:
        print("Raw SQL interpolation is forbidden:", file=sys.stderr)
        for item in violations:
            print(item, file=sys.stderr)
        return 1
    print("No interpolated SQL f-strings found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
