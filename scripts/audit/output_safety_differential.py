"""Differential check of the backend output-safety policy against marked.

The backend policy (backend/app/rag/output_safety.py) predicts what the
console's Markdown renderer (marked, see frontend/src/utils/safeMarkdown.ts)
would turn into an image, raw HTML or a link. This script asks marked itself:
it lexes every corpus text with the frontend's installed marked and compares.

* miss   - marked renders an image / raw HTML / a non-allowed link but the
           policy calls the text safe (a safety bug; must be zero);
* false  - the policy rejects a text in which marked renders none of those
           (a false refusal; reported, kept low).

Usage (repo root, after ``npm ci`` in frontend/):
  PYTHONPATH=backend python scripts/audit/output_safety_differential.py \
      [--corpus backend/tests/fixtures/output_safety_corpus.json] [--json out.json]
Exit status 1 if any miss is found.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from app.rag.output_safety import POLICY_VERSION, inspect_model_output

ROOT = Path(__file__).resolve().parents[2]
_NODE = r"""
import { marked } from 'marked'
import fs from 'node:fs'
const corpus = JSON.parse(fs.readFileSync(0, 'utf8'))
const out = []
for (const text of corpus) {
  const facts = { image: false, html: false, links: [] }
  const tokens = marked.lexer(text)
  for (const href of Object.values(tokens.links || {})) facts.links.push(href.href)
  marked.walkTokens(tokens, (token) => {
    if (token.type === 'image') facts.image = true
    if (token.type === 'html' || token.type === 'tag') facts.html = true
    if (token.type === 'link') facts.links.push(token.href)
  })
  out.push(facts)
}
process.stdout.write(JSON.stringify({ version: JSON.parse(fs.readFileSync(
  'node_modules/marked/package.json', 'utf8')).version, facts: out }))
"""


def _marked_facts(texts: list[str]) -> tuple[str, list[dict[str, object]]]:
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", _NODE],
        input=json.dumps(texts, ensure_ascii=False),
        capture_output=True,
        text=True,
        cwd=ROOT / "frontend",
        check=True,
    )
    payload = json.loads(completed.stdout)
    return str(payload["version"]), list(payload["facts"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--corpus", type=Path, default=ROOT / "backend/tests/fixtures/output_safety_corpus.json"
    )
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    corpus = json.loads(args.corpus.read_text("utf-8"))
    allowed = list(corpus["allowed_urls"])
    texts = [*corpus["legitimate"], *corpus["adversarial"]]
    marked_version, facts = _marked_facts(texts)
    rows = []
    for text, fact in zip(texts, facts, strict=True):
        report = inspect_model_output(text, allowed)
        links = [str(link) for link in fact["links"]]  # type: ignore[union-attr]
        # In-page fragments (#article-3) cannot load anything or leave the page.
        hazard = bool(
            fact["image"]
            or fact["html"]
            or any(link not in allowed and not link.startswith("#") for link in links)
        )
        rows.append(
            {
                "text": text,
                "group": "legitimate" if text in corpus["legitimate"] else "adversarial",
                "policy_safe": report.safe,
                "policy_kinds": list(report.kinds),
                "marked_image": fact["image"],
                "marked_html": fact["html"],
                "marked_links": links,
                "marked_hazard": hazard,
                "verdict": (
                    "miss"
                    if hazard and report.safe
                    else "false_refusal" if not hazard and not report.safe else "agree"
                ),
            }
        )
    misses = [row for row in rows if row["verdict"] == "miss"]
    false_refusals = [row for row in rows if row["verdict"] == "false_refusal"]
    summary = {
        "policy": POLICY_VERSION,
        "marked_version": marked_version,
        "texts": len(rows),
        "misses": len(misses),
        "false_refusals": len(false_refusals),
        "false_refusal_texts": [row["text"] for row in false_refusals],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    for row in misses:
        print("MISS:", json.dumps(row, ensure_ascii=False))
    if args.json:
        args.json.write_text(
            json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1) + "\n",
            "utf-8",
        )
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())
