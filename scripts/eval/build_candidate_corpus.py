"""Build the Benchmark V2 candidate corpus from excerpts already in the repository.

Source: ``data/evaluation/phase_j_draft.json`` (read-only; sha256 pinned). Its
answerable items quote the first indexed chunk of real public government
documents, with the document id and source URL. Those quotes are the only
government-document text available offline: the public sites themselves are not
reachable from the research environment (docs/research/phase2/BENCHMARK_V2_RESEARCH.md
section 1, blocker R2-B1). Every registered document is therefore an
``excerpt``; any label decided on it is excerpt-scoped.

Multi-document items quote two documents as ``Evidence A: ... Evidence B: ...``;
those are split and attributed in ``expected_documents`` order, and kept only
when the same document's text does not conflict with a single-document quote.

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/build_candidate_corpus.py \
      --out data/evaluation/v2/candidate_corpus_v1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.benchmark.corpus import (
    ContentScope,
    CorpusManifest,
    SourceDocument,
    corpus_counts,
    corpus_version,
    documents_to_jsonl,
    register_document,
    sha256_text,
)

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "data/evaluation/phase_j_draft.json"
SOURCE_SHA256 = "4cd1a2f853a2b021778ed4591fc16973c3f3dd52e82fdfa1f26cb50121af5969"
_EVIDENCE_SPLIT = re.compile(r"\s*Evidence [A-Z]:\s*")
_REFERS_TO_OTHER = re.compile(r"与另一份官方文件")


def outer_title(question: str) -> str | None:
    """The outermost 《…》 title in a question (titles nest: 《关于印发《X》的通知》)."""

    start = question.find("《")
    if start < 0:
        return None
    depth = 0
    for index in range(start, len(question)):
        char = question[index]
        if char == "《":
            depth += 1
        elif char == "》":
            depth -= 1
            if depth == 0:
                return question[start + 1 : index]
    return None


def _segments(text: str) -> list[str]:
    return [part.strip() for part in _EVIDENCE_SPLIT.split(text) if part.strip()]


def collect(
    cases: list[dict[str, Any]],
) -> tuple[list[SourceDocument], list[dict[str, Any]]]:
    single: dict[str, dict[str, Any]] = {}
    multi: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        if case.get("should_refuse") or not case.get("expected_documents"):
            continue
        documents = case["expected_documents"]
        sources = case.get("expected_sources") or []
        if len(documents) == 1:
            single[documents[0]] = {
                "text": case["expected_answer"].strip(),
                "title": outer_title(case["question"]),
                "url": sources[0] if sources else None,
                "published_on": case.get("temporal_constraint"),
                "region": case.get("region"),
                "case": case["id"],
            }
            continue
        segments = _segments(case["expected_answer"])
        if len(segments) != len(documents):
            continue
        for position, (document_id, segment) in enumerate(zip(documents, segments, strict=True)):
            title = outer_title(case["question"]) if position == 0 else None
            if position == 0 and _REFERS_TO_OTHER.search(case["question"]) is None:
                title = None
            multi[document_id].append(
                {
                    "text": segment,
                    "title": title,
                    "url": sources[position] if position < len(sources) else None,
                    "published_on": None,
                    "region": case.get("region"),
                    "case": case["id"],
                }
            )
    registered: list[SourceDocument] = []
    conflicts: list[dict[str, Any]] = []
    for document_id in sorted(set(single) | set(multi)):
        chosen = single.get(document_id)
        others = multi.get(document_id, [])
        if chosen is None:
            # Use the longest multi-document quote; the others must be prefixes of it.
            chosen = max(others, key=lambda entry: len(entry["text"]))
        for other in others:
            if not chosen["text"].startswith(other["text"]) and not other["text"].startswith(
                chosen["text"]
            ):
                conflicts.append(
                    {
                        "document_id": document_id,
                        "cases": [chosen["case"], other["case"]],
                    }
                )
        title = chosen["title"] or next((o["title"] for o in others if o["title"]), None)
        url = chosen["url"] or next((o["url"] for o in others if o["url"]), None)
        registered.append(
            register_document(
                document_id=document_id,
                text=chosen["text"],
                content_scope=ContentScope.EXCERPT,
                retrieved_from=f"data/evaluation/phase_j_draft.json#{chosen['case']}",
                title=title,
                source_url=url,
                published_on=chosen["published_on"],
                region=chosen["region"],
                notes=(
                    "First indexed chunk of the document as quoted by the legacy draft; the "
                    "published_on date is the legacy item's temporal_constraint and has not "
                    "been checked against the source page."
                    if chosen["published_on"]
                    else "First indexed chunk as quoted by a legacy multi-document item."
                ),
            )
        )
    return registered, conflicts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", default="1.0.0")
    args = parser.parse_args(argv)
    raw = SOURCE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise SystemExit(f"{SOURCE} changed; the legacy draft is read-only")
    cases = json.loads(raw.decode("utf-8"))["cases"]
    documents, conflicts = collect(cases)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rendered = documents_to_jsonl(documents)
    (out / "documents.jsonl").write_text(rendered, encoding="utf-8")
    manifest = CorpusManifest(
        corpus_id="odirag-candidate-corpus",
        version=args.version,
        corpus_version=corpus_version(documents),
        documents_file="documents.jsonl",
        documents_sha256=sha256_text(rendered),
        document_count=len(documents),
        counts=corpus_counts(documents),
        created_at=datetime.now(UTC).replace(microsecond=0),
        description=(
            "Excerpts of public government documents quoted by the legacy Phase J draft "
            f"(sha256 {SOURCE_SHA256[:12]}...). Excerpt scope only."
        ),
        limitations=[
            "Every document is an excerpt (the first indexed chunk), not the full text.",
            "Source pages were not re-fetched: the government sites are not reachable from "
            "the research environment. URLs and dates come from the legacy draft.",
            "License status is an automatic candidate assessment and needs legal review.",
            f"{len(conflicts)} document(s) had conflicting quotes across legacy items.",
        ],
    )
    (out / "manifest.json").write_text(
        json.dumps(
            manifest.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "documents": len(documents),
                "conflicts": conflicts,
                "corpus_version": manifest.corpus_version,
                "counts": manifest.counts,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
