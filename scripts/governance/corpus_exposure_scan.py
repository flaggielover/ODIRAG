"""Find where registered corpus text appears in a git repository, without printing it.

The repository is public, and the redistribution basis of the government excerpts used by the
benchmarks has not been reviewed (docs/governance/DATA_GOVERNANCE.md). This tool answers "which
files, in which refs or historical blobs, carry how much of that text" so the owner can decide
what to withdraw. It reports positions, lengths and hashes only; it never writes corpus text.

Method. Every reference text (and title) is normalised (whitespace, ASCII quotes and literal
``\\n``/``\\t`` escapes removed, so that adjacent Python string literals and wrapped lines join
up) and cut into overlapping windows of ``--k`` characters. A target file is normalised the same
way (JSON files are parsed first, so ``\\uXXXX`` escapes are decoded) and every window that
also occurs in the reference marks its characters as covered. Covered characters form runs; a
run that lies entirely inside a document title is counted separately as title text.

Limits. Only text that occurs in the supplied reference is found: the reference holds the
excerpts that were collected (the first indexed chunk of each document), not the full documents.
Text from elsewhere in the same documents, paraphrases and translations are not detected; use
``--patterns`` for a heuristic list of files that look like official text.

Git is run against the local object store only (no lazy fetch, every transport disallowed): a
blob missing from a partial or shallow clone stops the scan instead of being downloaded.

Usage (repository root)::

    python scripts/governance/corpus_exposure_scan.py \
        --reference candidate_corpus_1.0.0_documents.jsonl \
        --reference phase_j_draft.json \
        --ref origin/master --ref origin/feature-branch \
        --history --out exposure.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCAN_VERSION = "corpus-exposure-scan-v1"
DEFAULT_K = 16
MAX_BLOB_BYTES = 8 * 1024 * 1024
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".woff", ".woff2", ".ttf", ".zip",
    ".gz", ".xlsx", ".docx", ".pyc",
)  # fmt: skip
_DROP = re.compile(r"\\[nrt]|\s|[\"']")
# Official-text markers for the heuristic pattern scan (no reference needed).
_DOC_NUMBER = re.compile(r"[\u4e00-\u9fff]{1,8}〔\d{4}〕\d+号")
_GOV_URL = re.compile(r"https?://[\w.-]*gov\.cn")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)0\d{2,3}-\d{7,8}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")


@dataclass
class Reference:
    """k-character windows of the reference texts, each mapped to the documents it occurs in."""

    k: int
    windows: dict[str, set[str]] = field(default_factory=dict)
    titles: list[str] = field(default_factory=list)
    documents: set[str] = field(default_factory=set)
    sources: list[dict[str, Any]] = field(default_factory=list)

    def add(self, document: str, text: str) -> None:
        norm = normalise(text)
        self.documents.add(document)
        for i in range(len(norm) - self.k + 1):
            self.windows.setdefault(norm[i : i + self.k], set()).add(document)

    def add_title(self, title: str) -> None:
        norm = normalise(title)
        if norm:
            self.titles.append(norm)


def normalise(text: str) -> str:
    return _DROP.sub("", text)


def sha256(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _decoded(path: str, raw: bytes) -> str | None:
    """Text of a blob; JSON values are decoded and joined with a separator that breaks runs."""
    if path.endswith(BINARY_SUFFIXES) or b"\x00" in raw[:4096]:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if path.endswith(".json"):
        try:
            return "\x00".join(_strings(json.loads(text)))
        except ValueError:
            return text
    if path.endswith(".jsonl"):
        parts: list[str] = []
        for line in text.splitlines():
            try:
                parts.extend(_strings(json.loads(line)))
            except ValueError:
                parts.append(line)
        return "\x00".join(parts)
    return text


def load_reference(paths: Iterable[Path], k: int) -> Reference:
    """Reference texts from local files that are never committed.

    Accepted: JSONL rows with ``text`` (and ``title``, ``document_id``), as the candidate corpus;
    a JSON object with ``cases`` carrying ``expected_answer`` (the legacy Phase J draft).
    """
    ref = Reference(k=k)
    for path in paths:
        raw = path.read_bytes()
        rows: list[dict[str, Any]]
        if path.suffix == ".jsonl":
            rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
            for row in rows:
                doc = str(row.get("document_id") or row.get("id") or sha256(row["text"]))
                ref.add(doc, row["text"])
                if row.get("title"):
                    ref.add_title(str(row["title"]))
        else:
            data = json.loads(raw)
            rows = list(data["cases"])
            for row in rows:
                if row.get("should_refuse"):
                    continue  # refusal answers are project-written text, not excerpts
                documents = row.get("expected_documents") or [row["id"]]
                ref.add(str(documents[0]), str(row.get("expected_answer") or ""))
        ref.sources.append({"file": path.name, "sha256": sha256(raw), "rows": len(rows)})
    return ref


def runs(norm: str, ref: Reference) -> tuple[list[tuple[int, int]], set[str]]:
    """Maximal covered runs [start, end) of ``norm`` and the reference documents they touch."""
    k = ref.k
    covered = bytearray(len(norm))
    documents: set[str] = set()
    for i in range(len(norm) - k + 1):
        hit = ref.windows.get(norm[i : i + k])
        if hit:
            covered[i : i + k] = b"\x01" * k
            documents |= hit
    spans: list[tuple[int, int]] = []
    start = -1
    for i, flag in enumerate(covered):
        if flag and start < 0:
            start = i
        elif not flag and start >= 0:
            spans.append((start, i))
            start = -1
    if start >= 0:
        spans.append((start, len(norm)))
    return spans, documents


def load_names(path: Path | None) -> list[str]:
    """Personal names to look for (a local file, one per line, never committed)."""
    if path is None:
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def measure(
    path: str, raw: bytes, ref: Reference, names: Sequence[str] = ()
) -> dict[str, Any] | None:
    text = _decoded(path, raw)
    if text is None:
        return None
    norm = normalise(text)
    spans, documents = runs(norm, ref)
    name_hits = sum(norm.count(normalise(name)) for name in names)
    if not spans and not name_hits:
        return None
    body = [(s, e) for s, e in spans if not any(norm[s:e] in title for title in ref.titles)]
    lengths = sorted((e - s for s, e in body), reverse=True)
    return {
        "path": path,
        "chars": len(norm),
        "matched_chars": sum(lengths),
        "title_only_chars": sum(e - s for s, e in spans) - sum(lengths),
        "runs": len(lengths),
        "runs_ge_32": sum(1 for n in lengths if n >= 32),
        "runs_ge_64": sum(1 for n in lengths if n >= 64),
        "longest_run": lengths[0] if lengths else 0,
        "documents": len(documents),
        "personal_name_hits": name_hits,
        "run_sha256": sorted(sha256(norm[s:e]) for s, e in body)[:200],
    }


def patterns(path: str, raw: bytes) -> dict[str, int] | None:
    text = _decoded(path, raw)
    if text is None:
        return None
    found = {
        "doc_numbers": len(set(_DOC_NUMBER.findall(text))),
        "gov_urls": len(_GOV_URL.findall(text)),
        "phones": len(_PHONE.findall(text)),
        "emails": len(_EMAIL.findall(text)),
        "id_like": len(_ID_CARD.findall(text)),
    }
    return found if any(found.values()) else None


# The scan reads the local object store only. These are the settings of
# app.benchmark.withheld.GIT_LOCAL_ONLY_ENV / GIT_LOCAL_ONLY_CONFIG (the script runs
# without the backend on its path; a test keeps the two in step): no lazy fetch from
# a promisor remote in a partial clone, every transport disallowed, no prompt.
GIT_LOCAL_ONLY_ENV = {
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "none",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_NO_REPLACE_OBJECTS": "1",
}
GIT_LOCAL_ONLY_CONFIG = ("-c", "protocol.allow=never")


class MissingObjectError(RuntimeError):
    """A blob the scan needs is not in the local object store; nothing is fetched."""


def _git_run(args: Sequence[str], stdin: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", *GIT_LOCAL_ONLY_CONFIG, *args],
        input=stdin,
        check=True,
        capture_output=True,
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            **GIT_LOCAL_ONLY_ENV,
        },
    ).stdout


def _git(*args: str) -> bytes:
    return _git_run(args)


def tree(ref: str) -> list[tuple[str, str]]:
    """(blob id, path) of every file in ``ref``."""
    out = []
    for line in _git("ls-tree", "-r", "-z", ref).split(b"\x00"):
        if not line:
            continue
        meta, path = line.split(b"\t", 1)
        _, kind, blob = meta.split()
        if kind == b"blob":
            out.append((blob.decode(), path.decode("utf-8")))
    return out


def blobs(ids: Iterable[str]) -> Iterator[tuple[str, bytes]]:
    """Contents of blobs via one ``git cat-file --batch`` process."""
    wanted = list(dict.fromkeys(ids))
    data = _git_run(["cat-file", "--batch"], stdin="\n".join(wanted).encode() + b"\n")
    pos = 0
    for blob in wanted:
        end = data.index(b"\n", pos)
        header = data[pos:end].split()
        if header[-1:] == [b"missing"]:
            raise MissingObjectError(
                f"blob {blob} is not in the local object store (a partial or shallow clone); "
                "nothing is fetched"
            )
        size = int(header[2])
        yield blob, data[end + 1 : end + 1 + size]
        pos = end + 1 + size + 1


def history_objects() -> list[tuple[str, str]]:
    """(blob id, a path it had) for every blob reachable from any ref."""
    out: dict[str, str] = {}
    for line in _git("rev-list", "--objects", "--all").decode("utf-8").splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2:
            out.setdefault(parts[0], parts[1])
    kinds = _git("cat-file", "--batch-check", "--batch-all-objects").decode().splitlines()
    blob_ids = {line.split()[0] for line in kinds if line.split()[1] == "blob"}
    return [(blob, path) for blob, path in out.items() if blob in blob_ids]


def first_commit(blob: str) -> str:
    out = _git("log", "--all", "--reverse", "--format=%h", f"--find-object={blob}")
    lines = out.decode().split()
    return lines[0] if lines else ""


def scan(args: argparse.Namespace) -> dict[str, Any]:
    ref = load_reference(args.reference, args.k)
    names = load_names(args.names)
    report: dict[str, Any] = {
        "scan_version": SCAN_VERSION,
        "k": args.k,
        "reference": {
            "sources": ref.sources,
            "documents": len(ref.documents),
            "windows": len(ref.windows),
            "titles": len(ref.titles),
        },
        "names_checked": len(names),
        "note": "Counts, lengths and sha256 only; no corpus text or name is written.",
        "refs": {},
    }
    for name in args.ref:
        entries = tree(name)
        paths = dict(entries)
        files: list[dict[str, Any]] = []
        flagged: list[dict[str, Any]] = []
        for blob, raw in blobs(b for b, p in entries if not p.endswith(BINARY_SUFFIXES)):
            if len(raw) > MAX_BLOB_BYTES:
                continue
            row = measure(paths[blob], raw, ref, names)
            if row:
                files.append({**row, "blob": blob})
            if args.patterns:
                hit = patterns(paths[blob], raw)
                if hit:
                    flagged.append({"path": paths[blob], "blob": blob, **hit})
        files.sort(key=lambda r: (-r["matched_chars"], r["path"]))
        report["refs"][name] = {
            "commit": _git("rev-parse", name).decode().strip(),
            "files": files,
            "pattern_hits": sorted(flagged, key=lambda r: str(r["path"])),
        }
    if args.files:
        rows = []
        for path in args.files:
            row = measure(path.name, path.read_bytes(), ref, names)
            if row:
                rows.append({**row, "path": str(path)})
        report["files"] = rows
    if args.history:
        objects = history_objects()
        paths = dict(objects)
        current = {r["blob"] for v in report["refs"].values() for r in v["files"]}
        found = []
        for blob, raw in blobs(b for b, p in objects if not p.endswith(BINARY_SUFFIXES)):
            if len(raw) > MAX_BLOB_BYTES:
                continue
            row = measure(paths[blob], raw, ref, names)
            if row:
                row.pop("run_sha256")
                found.append(
                    {
                        **row,
                        "blob": blob,
                        "first_commit": first_commit(blob),
                        "in_scanned_refs": blob in current,
                    }
                )
        found.sort(key=lambda r: (-r["matched_chars"], r["path"]))
        report["history"] = found
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reference", type=Path, action="append", required=True)
    parser.add_argument("--ref", action="append", default=[])
    parser.add_argument("--k", type=int, default=DEFAULT_K)
    parser.add_argument("--names", type=Path, help="local file of personal names to look for")
    parser.add_argument("--files", type=Path, nargs="*", default=[], help="also scan these files")
    parser.add_argument("--history", action="store_true", help="also scan every reachable blob")
    parser.add_argument("--patterns", action="store_true", help="heuristic official-text scan")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = scan(args)
    except (MissingObjectError, subprocess.CalledProcessError) as error:
        # Nothing has been written yet: the report is written only after a full scan.
        detail = (
            error.stderr.decode(errors="replace").strip()
            if isinstance(error, subprocess.CalledProcessError) and error.stderr
            else str(error)
        )
        print(f"error: {detail}", file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name, data in report["refs"].items():
        total = sum(r["matched_chars"] for r in data["files"])
        print(
            f"{name}: {len(data['files'])} files, {total} matched chars",
            file=sys.stderr,
        )
    for row in report.get("files", []):
        print(
            f"{row['path']}: {row['matched_chars']} matched chars, longest {row['longest_run']}, "
            f"{row['personal_name_hits']} name hits",
            file=sys.stderr,
        )
    if "history" in report:
        print(f"history: {len(report['history'])} blobs with matches", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
