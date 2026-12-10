#!/usr/bin/env python3
"""Fail when a release tag does not match main.py's APP_VERSION.

Usage: python3 scripts/check_version.py v1.5.1
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def app_version(text: str) -> str | None:
    match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return match.group(1) if match else None


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: check_version.py <tag>", file=sys.stderr)
        return 2
    tag = sys.argv[1].strip()
    version = tag[1:] if tag.startswith("v") else tag
    path = Path(__file__).resolve().parents[1] / "main.py"
    text = path.read_text(encoding="utf-8")
    actual = app_version(text)
    if actual is None:
        print("error: APP_VERSION not found in main.py", file=sys.stderr)
        return 1
    if actual != version:
        print(
            f"error: tag {tag} does not match APP_VERSION {actual} in main.py. "
            "Bump APP_VERSION and commit it before tagging.",
            file=sys.stderr,
        )
        return 1
    print(f"version OK: {tag} == APP_VERSION {actual}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
