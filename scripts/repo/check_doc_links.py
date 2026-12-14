#!/usr/bin/env python3
"""Check relative links in tracked Markdown files.

Scans every tracked ``*.md`` file for inline Markdown links and images whose
target is a repository-relative path (no scheme, no leading ``#``) and reports
targets that do not exist in the working tree. Anchors and query strings are
stripped; anchor validity is not checked.

Usage::

    python scripts/repo/check_doc_links.py            # report, exit 1 on broken links
    python scripts/repo/check_doc_links.py --baseline scripts/repo/doc_links_baseline.txt

A baseline file lists ``source -> target`` pairs that were already broken when the
check was introduced (mostly historical reports citing artefacts that were never
committed). Those are reported as "known" and do not fail the run; any new broken
link fails it. Shrink the baseline when fixing old links; never grow it to make a
new change pass.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r"!?\[(?:[^\]\\]|\\.)*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
FENCE = re.compile(r"^\s*(```|~~~)")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "ftp://", "data:", "#", "tel:")


def tracked_markdown() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.md"], cwd=ROOT, check=True, capture_output=True
    ).stdout.decode("utf-8")
    return [ROOT / p for p in out.split("\0") if p]


def iter_links(text: str):
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        # Drop inline code spans so `[x](y)` examples are not treated as links.
        stripped = re.sub(r"`[^`]*`", "", line)
        for match in LINK.finditer(stripped):
            yield lineno, match.group(1)


def broken_links() -> list[tuple[str, int, str]]:
    broken: list[tuple[str, int, str]] = []
    for path in tracked_markdown():
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, target in iter_links(text):
            if target.startswith(SKIP_PREFIXES) or "{" in target:
                continue
            clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if not clean:
                continue
            base = ROOT if clean.startswith("/") else path.parent
            resolved = (base / clean.lstrip("/")).resolve()
            if not resolved.exists():
                broken.append((path.relative_to(ROOT).as_posix(), lineno, target))
    return broken


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--baseline", type=Path, help="file of known 'source -> target' pairs")
    parser.add_argument("--write-baseline", type=Path, help="write current broken links and exit 0")
    args = parser.parse_args()

    found = broken_links()
    keys = sorted({f"{src} -> {tgt}" for src, _, tgt in found})
    if args.write_baseline:
        args.write_baseline.write_text("\n".join(keys) + ("\n" if keys else ""), encoding="utf-8")
        print(f"wrote {len(keys)} known broken links to {args.write_baseline}")
        return 0

    known: set[str] = set()
    if args.baseline and args.baseline.exists():
        known = {
            line.strip()
            for line in args.baseline.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        }
    new = [(s, n, t) for s, n, t in found if f"{s} -> {t}" not in known]
    stale = sorted(known - set(keys))
    for src, lineno, tgt in new:
        print(f"BROKEN {src}:{lineno}: {tgt}")
    print(
        f"checked {len(tracked_markdown())} markdown files: "
        f"{len(found)} broken links ({len(found) - len(new)} known, {len(new)} new)"
    )
    if stale:
        print(f"{len(stale)} baseline entries no longer broken; remove them:")
        for entry in stale:
            print(f"  {entry}")
    return 1 if new or stale else 0


if __name__ == "__main__":
    sys.exit(main())
