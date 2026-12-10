#!/usr/bin/env python3
"""Print the CHANGELOG.md section for a tag, for GitHub release notes.

Usage: python3 scripts/release_notes.py v1.5.1 > release-notes.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def section_for(tag: str, text: str) -> str:
    version = tag.lstrip("v")
    headings = list(re.finditer(r"^##\s+\[([^\]]+)\][^\n]*$", text, re.M))
    for index, match in enumerate(headings):
        if match.group(1).strip() != version:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[match.end():end]
        # Drop link-reference definitions (e.g. "[1.5.1]: https://…").
        body = re.sub(r"^\[[^\]]+\]:.*$", "", body, flags=re.M)
        body = body.strip()
        if body:
            return body + "\n"
    return f"Release {tag}\n"


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: release_notes.py <tag>", file=sys.stderr)
        return 2
    tag = sys.argv[1]
    path = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    sys.stdout.write(section_for(tag, text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
