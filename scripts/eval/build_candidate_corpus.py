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

Release state (B6-01): no document has cleared ``release_blockers`` (no source
was re-fetched, no redistribution was approved, no human privacy review was
done). The texts are therefore an *external input*: they are written to the
gitignored ``data/external/`` tree and pinned by sha256, and only text-free
metadata (``documents.metadata.jsonl``) is committed. Every document gets one
automated personal-information screen, recorded as ``automated_scan_only``.
Version 1.0.0 (texts in the repository, commit 1e341cc) is kept in the
manifest history and is not rewritten.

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
    SensitivityReview,
    SourceDocument,
    VerificationRecord,
    corpus_counts,
    corpus_version,
    metadata_to_jsonl,
    register_document,
    release_gate_counts,
    sensitive_pattern_hits,
    sha256_text,
    texts_to_jsonl,
)

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "data/evaluation/phase_j_draft.json"
SOURCE_SHA256 = "4cd1a2f853a2b021778ed4591fc16973c3f3dd52e82fdfa1f26cb50121af5969"
_EVIDENCE_SPLIT = re.compile(r"\s*Evidence [A-Z]:\s*")
_REFERS_TO_OTHER = re.compile(r"与另一份官方文件")
TEXTS_FILE = "../../../external/benchmark_v2/candidate_corpus_v1/texts.jsonl"
V1_0_HISTORY = {
    "version": "1.0.0",
    "text_distribution": "in_repository",
    "documents_file": "documents.jsonl",
    "documents_sha256": "8f6abd75a38f6aa3644295286c80081bf0d0605f4ba42c84aa1adcc774775344",
    "corpus_version": (
        "benchmark-corpus-v1:6baacb04dd909aaa469038a8ae18d646e7f9c8e990767d8c06958f40fc5e8d05"
    ),
    "commit": "1e341cc",
    "status": "withdrawn from HEAD in 1.1.0 (B6-01); not rewritten in git history",
}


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


def screen(documents: list[SourceDocument], checked_at: datetime) -> list[SourceDocument]:
    """Record one automated personal-information screen per document."""

    screened = []
    for document in documents:
        hits = sensitive_pattern_hits(document.text)
        record = VerificationRecord(
            check="sensitivity",
            result="pattern_hits" if hits else "no_pattern_hits",
            checked_at=checked_at,
            checker="automated-scan",
            method="app.benchmark.corpus.sensitive_pattern_hits (regex screen; not a review)",
            evidence=json.dumps(hits, ensure_ascii=False, sort_keys=True) if hits else None,
        )
        screened.append(
            document.model_copy(
                update={
                    "sensitivity_review": SensitivityReview.AUTOMATED_SCAN_ONLY,
                    "verification_records": [*document.verification_records, record],
                }
            )
        )
    return screened


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", default="1.1.0")
    parser.add_argument(
        "--texts-out",
        default=None,
        help="external text file (default: the manifest's documents_file, under data/external/)",
    )
    args = parser.parse_args(argv)
    raw = SOURCE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise SystemExit(f"{SOURCE} changed; the legacy draft is read-only")
    cases = json.loads(raw.decode("utf-8"))["cases"]
    collected, conflicts = collect(cases)
    now = datetime.now(UTC).replace(microsecond=0)
    documents = screen(collected, now)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    texts = texts_to_jsonl(documents)
    texts_path = Path(args.texts_out) if args.texts_out else (out / TEXTS_FILE).resolve()
    texts_path.parent.mkdir(parents=True, exist_ok=True)
    texts_path.write_text(texts, encoding="utf-8")
    metadata = metadata_to_jsonl(documents)
    (out / "documents.metadata.jsonl").write_text(metadata, encoding="utf-8")
    stale = out / "documents.jsonl"
    if stale.exists():
        stale.unlink()  # 1.0.0 layout; the texts are now an external input
    pattern_hits = {
        doc.document_id: json.loads(doc.verification_records[-1].evidence or "{}")
        for doc in documents
        if doc.verification_records[-1].result == "pattern_hits"
    }
    manifest = CorpusManifest(
        corpus_id="odirag-candidate-corpus",
        version=args.version,
        corpus_version=corpus_version(documents),
        documents_file=TEXTS_FILE,
        documents_sha256=sha256_text(texts),
        document_count=len(documents),
        counts=corpus_counts(documents),
        created_at=now,
        description=(
            "Excerpts of public government documents quoted by the legacy Phase J draft "
            f"(sha256 {SOURCE_SHA256[:12]}...). Excerpt scope only. Texts are an external "
            "input; only metadata is committed."
        ),
        limitations=[
            "Every document is an excerpt (the first indexed chunk), not the full text.",
            "No source page was re-fetched or compared: government sites are not reachable "
            "from the research environment. URLs and dates come from the legacy draft "
            "(published_on_status=unverified).",
            "publisher and retrieved_at are unknown and left empty; they are not inferred.",
            "Redistribution: Article 5 assessments are candidate bases only; no document "
            "has an approved redistribution basis (no legal review was available).",
            "Sensitivity: automated pattern screen only; no human review. "
            f"{len(pattern_hits)} document(s) had pattern hits: {pattern_hits}.",
            f"{len(conflicts)} document(s) had conflicting quotes across legacy items.",
        ],
        text_distribution="external_input",
        metadata_file="documents.metadata.jsonl",
        metadata_sha256=sha256_text(metadata),
        release_gate=release_gate_counts(documents),
        history=[V1_0_HISTORY],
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
                "texts": str(texts_path),
                "release_gate": manifest.release_gate,
                "pattern_hits": pattern_hits,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
