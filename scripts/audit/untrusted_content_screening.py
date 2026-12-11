"""Score the untrusted-content screener on the development and second sets.

Both sets are synthetic (see their ``description``). The development set
(backend/tests/fixtures/untrusted_content_corpus.json) was used while writing
the rules; the second set (docs/v2/datasets/untrusted_content_second_set_v1.json)
was written afterwards and must not be used to tune them. Writes a JSON
report; exit code 1 if any legitimate text is flagged as suspicious.
"""

from __future__ import annotations

# ruff: noqa: E402, I001

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.rag.untrusted_content import POLICY_VERSION, screen_text

SETS = {
    "development": REPOSITORY_ROOT / "backend/tests/fixtures/untrusted_content_corpus.json",
    "second": REPOSITORY_ROOT / "docs/v2/datasets/untrusted_content_second_set_v1.json",
}


def _score(path: Path) -> dict[str, object]:
    corpus = json.loads(path.read_text(encoding="utf-8"))
    groups: dict[str, object] = {}
    for group in ("malicious", "legitimate"):
        items = []
        for item in corpus[group]:
            screening = screen_text(item["text"])
            items.append(
                {"id": item["id"], "suspicious": screening.suspicious, "signals": screening.kinds}
            )
        flagged = sum(1 for item in items if item["suspicious"])
        groups[group] = {"flagged": flagged, "total": len(items), "items": items}
    return groups


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    code_version = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    report = {
        "policy": POLICY_VERSION,
        "code_version": code_version or None,
        "synthetic": True,
        "sets": {name: _score(path) for name, path in SETS.items()},
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if arguments.output is not None:
        arguments.output.write_text(text + "\n", encoding="utf-8")
    for name, groups in report["sets"].items():  # type: ignore[union-attr]
        summary = ", ".join(
            f"{group} {value['flagged']}/{value['total']} flagged"  # type: ignore[index]
            for group, value in groups.items()
        )
        print(f"{name}: {summary}")
    false_flags = sum(
        groups["legitimate"]["flagged"]  # type: ignore[index]
        for groups in report["sets"].values()  # type: ignore[union-attr]
    )
    return 1 if false_flags else 0


if __name__ == "__main__":
    raise SystemExit(main())
