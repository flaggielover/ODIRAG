"""Offline experiment for Phase 5 policy intelligence (v2, PR #9 round 2).

Inputs are pinned (``KNOWN_INPUTS``); an unknown file is refused unless
``--allow-unpinned`` is given, and is then marked unpinned in the output:

* ``--corpus`` real public-government excerpts, 91 documents: either the
  candidate corpus 1.0.0 ``documents.jsonl`` (text + metadata) or the 1.1.0
  external ``texts.jsonl`` joined with ``--corpus-metadata`` (titles, kinds,
  regions; every text is checked against ``content_sha256``);
* ``--items`` Phase 2 *candidate* questions (1.0.0 or 1.1.0). Their expected
  answers were written by an AI assistant and have NOT been verified by
  independent human annotators: every number below that uses them is a
  development result against candidate labels, not a validated test score;
* ``--regression-set`` the synthetic dev regression set of PR #9 round 2;
* ``--v1-results`` (optional) the frozen v1 result file, to list what changed. It holds
  corpus quotes and was withdrawn from HEAD; it is unchanged at commit e903cbe:
  ``git show e903cbe:docs/research/phase5/results/policy_intelligence_v1.json > FILE``.

What is measured

1. coverage of facts and relations on the real corpus;
2. integrity: evidence spans are exact substrings, derived facts cite premises,
   repeal relations quote a repeal verb;
3. metadata agreement: lead-issuer admin level vs the corpus' region field;
4. probes on candidate items. v2 changed four probe expectations; each row
   says whether it changed and why, and whether the v2 output still agrees
   with the candidate answer;
5. baselines ("first date in the text"; "newer version or based-on means
   repealed"), paired on agreement with the candidate answer;
6. subject linking (one fixed rule, no tuning);
7. identity groups (titles shared by several policies) and conflicts;
8. the synthetic dev regression set;
9. per-document field changes against the v1 result file.

The output holds no corpus prose: evidence carries offsets, ``quote_sha256``
and ``quote_chars``; free-text values (scope, rules, conditions, repealed
parts) are replaced by their sha256. A subject that fell back to the opening text of an
untitled document is prose, not an identifier, and is published as ``withheld:sha256:<hex>``
(data governance round 4). Titles, document numbers and issuing bodies stay: they identify the
documents the results are about. (The v1 result file holds quotes; it is kept unchanged as a
frozen result and flagged in the research report.)

Usage (repository root)::

    # candidate 1.0.0 (inputs recovered from Phase 2 commit 1e341cc)
    PYTHONPATH=backend python scripts/eval/policy_intelligence_offline.py \
        --corpus candidate_corpus_1.0.0_documents.jsonl --items candidate_items_1.0.0.jsonl \
        --regression-set data/evaluation/v2/policy_intelligence/regression_dev_v1.jsonl \
        --v1-results policy_intelligence_v1.json \
        --out docs/research/phase5/results/policy_intelligence_v2_inputs-1.0.0.json
    # candidate 1.1.0 (external corpus text + metadata on the Phase 2 branch)
    PYTHONPATH=backend python scripts/eval/policy_intelligence_offline.py \
        --corpus data/external/benchmark_v2/candidate_corpus_v1/texts.jsonl \
        --corpus-metadata data/evaluation/v2/candidate_corpus_v1/documents.metadata.jsonl \
        --items data/external/benchmark_v2/candidate_v1_1/items.jsonl --regression-set ... --out ...
    # (the full 1.1.0 items, built locally; the tracked Phase 2 file withholds the answer
    # points and is refused here because its sha256 is not pinned)
    # governance-only pass over an existing result file (nothing is recomputed)
    PYTHONPATH=backend python scripts/eval/policy_intelligence_offline.py \
        --corpus candidate_corpus_1.0.0_documents.jsonl --items unused --regression-set unused \
        --withhold-existing docs/research/phase5/results/policy_intelligence_v2_inputs-1.1.0.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.policy_intelligence import (
    FactStatus,
    PolicyFactExtractor,
    PolicyKnowledgeBase,
    PolicyRecord,
    RelationKind,
    TemporalStatus,
    detect_conflicts,
    identity_groups,
    parse_as_of,
)
from app.policy_intelligence.identity import same_document_number
from app.policy_intelligence.regression import check_case

REPO = Path(__file__).resolve().parents[2]
REFERENCE_DATE = date(2026, 12, 11)  # "现在" in candidate questions; recorded in the output
_DATE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日|(\d{4})-(\d{1,2})-(\d{1,2})")
KNOWN_INPUTS = {
    "8f6abd75a38f6aa3644295286c80081bf0d0605f4ba42c84aa1adcc774775344": (
        "corpus",
        "candidate corpus 1.0.0 documents.jsonl (text and metadata; Phase 2 commit 1e341cc)",
    ),
    "f363045bb4ac1bd08f859a06e744b069382c10fe33cac27b5cc50e3fa5ee0c08": (
        "corpus",
        "candidate corpus 1.1.0 external texts.jsonl (text only)",
    ),
    "d5a16aa1349657371112b17f070ded8e73d85334e06f9509c5308e162be9101f": (
        "corpus_metadata",
        "candidate corpus 1.1.0 documents.metadata.jsonl (no text)",
    ),
    "cce39fd529ea8acf87015ad9b00148fdb5addcc30937dc8cb7486fe10d8584ae": (
        "items",
        "candidate items 1.0.0",
    ),
    "ff9f44540d6e7f36049972d41917837196d9a1a8e0847ba4ab126051a991854f": (
        "items",
        "candidate items 1.1.0 (quote_sha256 spans)",
    ),
    "48e07aa6e873ff23c50bde454b77bd21438a76760da7beeb19e2bf2369e96edb": (
        "regression_set",
        "synthetic policy-intelligence dev regression set v1 (PR #9 round 2)",
    ),
    "4d295453319624b813ce7c45beab24b601f9ca3ec6788ae58de0f1a03a679297": (
        "v1_results",
        "frozen Phase 5 v1 result file (round 1, commit e903cbe)",
    ),
}
FREE_TEXT_FIELDS = {"scope", "scope_exclusions", "effective_rule", "precedence_rule"}
FREE_TEXT_KEYS = {"parts", "condition", "rule", "raw"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{number}: invalid JSON: {exc.msg}") from None
    return rows


def check_input(path: Path, role: str, allow_unpinned: bool) -> dict[str, Any]:
    digest = sha256(path)
    known = KNOWN_INPUTS.get(digest)
    if known is not None and known[0] != role:
        raise SystemExit(f"{path} is a pinned {known[0]} file, not {role}")
    if known is None and not allow_unpinned:
        raise SystemExit(f"{path}: sha256 {digest} is not a pinned {role} input")
    return {
        "file": path.name,
        "sha256": digest,
        "pinned": known is not None,
        "description": known[1] if known else "unpinned",
    }


def load_documents(corpus: Path, metadata: Path | None) -> list[dict[str, Any]]:
    rows = load_jsonl(corpus)
    if metadata is None:
        if rows and "document_kind" not in rows[0]:
            raise SystemExit("a text-only corpus needs --corpus-metadata")
        return rows
    meta = {row["document_id"]: row for row in load_jsonl(metadata)}
    missing = [row["document_id"] for row in rows if row["document_id"] not in meta]
    if missing:
        shown = ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else "")
        raise SystemExit(f"{metadata}: {len(missing)} documents have no metadata: {shown}")
    documents = []
    for row in rows:
        info = meta[row["document_id"]]
        if text_sha(row["text"]) != info["content_sha256"]:
            raise SystemExit(f"text of {row['document_id']} does not match content_sha256")
        documents.append({**info, "text": row["text"]})
    return documents


def redact(value: Any) -> Any:
    """Drop corpus text from an output structure; offsets and hashes stay."""

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key == "quote" and isinstance(item, str):
                out["quote_sha256"] = text_sha(item)
                out["quote_chars"] = len(item)
            elif key in FREE_TEXT_KEYS and isinstance(item, (str, dict)):
                out[f"{key}_sha256"] = text_sha(json.dumps(item, ensure_ascii=False))
            else:
                out[key] = redact(item)
        if out.get("field") in FREE_TEXT_FIELDS and "value" in out:
            out["value_sha256"] = text_sha(json.dumps(out.pop("value"), ensure_ascii=False))
        return out
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


# When a document has no title, the extractor names its subject by the opening characters of
# the text (``PolicyFactExtractor._subject``). That is corpus prose, not an identifier, so it
# is published as a hash wherever it appears (data governance round 4).
SUBJECT_FALLBACK_CHARS = 30
WITHHELD_PREFIX = "withheld:sha256:"


def text_prefixes(documents: list[dict[str, Any]]) -> set[str]:
    return {doc["text"][:SUBJECT_FALLBACK_CHARS] for doc in documents if doc.get("text")}


def withhold_text_prefixes(value: Any, prefixes: set[str]) -> tuple[Any, int]:
    """Replace every string (value or key) equal to a document's opening text by its sha256."""

    count = 0

    def walk(item: Any) -> Any:
        nonlocal count
        if isinstance(item, str):
            if item in prefixes:
                count += 1
                return WITHHELD_PREFIX + text_sha(item)
            return item
        if isinstance(item, dict):
            return {walk(key): walk(entry) for key, entry in item.items()}
        if isinstance(item, list):
            return [walk(entry) for entry in item]
        return item

    return walk(value), count


def withhold_existing(path: Path, documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Governance-only pass over a frozen result file: no measurement is recomputed."""

    raw = path.read_bytes()
    result = json.loads(raw)
    if json.dumps(result, ensure_ascii=False, indent=1) + "\n" != raw.decode("utf-8"):
        raise SystemExit(f"{path}: not in this script's output format; refusing to rewrite")
    redacted, count = withhold_text_prefixes(result, text_prefixes(documents))
    note: dict[str, Any] = {
        "withheld_text_prefix_values": count,
        "original_sha256": hashlib.sha256(raw).hexdigest(),
        "note": (
            "subjects that fell back to the opening text of an untitled document are published "
            "as withheld:sha256:<hex>; nothing else changed and nothing was recomputed"
        ),
    }
    redacted["data_governance"] = note
    path.write_text(json.dumps(redacted, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return note


def wilson(successes: int, total: int, z: float = 1.959964) -> list[float] | None:
    if total == 0:
        return None
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [round(centre - half, 4), round(centre + half, 4)]


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for discordant counts b and c."""

    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return float(min(1.0, 2 * tail))


# ---------------------------------------------------------------- probes
@dataclass
class Context:
    kb: PolicyKnowledgeBase
    by_doc: dict[str, PolicyRecord]
    texts: dict[str, str]
    items: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Probe:
    item_id: str
    capability: str
    description: str
    check: Callable[[Context], tuple[bool, str]]
    baseline: Callable[[Context], bool] | None = None
    changed: str | None = None  # why the v2 expectation differs from v1
    diverges_from_candidate: bool = False  # v2 output deliberately differs from the answer


def fact_is(doc: str, name: str, value: Any, status: FactStatus = FactStatus.STATED):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        fact = ctx.by_doc[doc].get(name)
        if fact is None:
            return False, f"{name} not extracted"
        ok = fact.value == value and fact.status is status
        cited = all(
            ctx.texts[item.document_id][item.start : item.end] == item.quote
            for item in fact.evidence
        )
        return (
            ok and cited and bool(fact.evidence),
            f"{name}={fact.value!r} ({fact.status.value})",
        )

    return check


def window_end_is(doc: str, expected: date):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        fact = ctx.by_doc[doc].get("validity_window")
        if fact is None:
            return False, "validity_window not derived"
        ok = fact.value["nominal_end"] == expected and fact.status is FactStatus.DERIVED
        return (
            ok and len(fact.evidence) == 2,
            f"nominal_end={fact.value['nominal_end']} (derived)",
        )

    return check


def note_contains(title: str, as_of: date, fragment: str):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        notes = ctx.kb.status_as_of(title, as_of).notes
        return any(fragment in note for note in notes), f"note with {fragment!r}"

    return check


def absent(doc: str, *names: str):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        present = [name for name in names if ctx.by_doc[doc].get(name) is not None]
        return not present, f"present: {present}" if present else "abstains: not stated"

    return check


def issuers_include(doc: str, expected: list[str], exact: bool = False):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        found = ctx.by_doc[doc].value("issuers") or []
        ok = found == expected if exact else all(name in found for name in expected)
        return ok, f"issuers={found}"

    return check


def relation(doc: str, kind: RelationKind, number: str | None, title_part: str):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        for item in ctx.by_doc[doc].relations:
            if item.kind is kind and title_part in item.target_title:
                ok = number is None or same_document_number(item.target_number, number)
                return (
                    ok,
                    f"{item.kind.value} 《{item.target_title}》 {item.target_number}",
                )
        return False, f"no {kind.value} relation"

    return check


def status_is(title: str, as_of: date | str, expected: set[TemporalStatus]):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        when = as_of
        if isinstance(as_of, str):  # parse the as-of point from the question itself
            parsed = parse_as_of(ctx.items[as_of]["question"], reference=REFERENCE_DATE)
            if parsed.exact is None:
                return False, "as-of date not parsed"
            when = parsed.exact
        assert isinstance(when, date)
        result = ctx.kb.status_as_of(title, when)
        return (
            result.status in expected,
            f"{result.status.value} as of {when} ({result.basis})",
        )

    return check


Check = Callable[["Context"], tuple[bool, str]]


def all_of(*checks: Check) -> Check:
    def check(ctx: Context) -> tuple[bool, str]:
        results = [item(ctx) for item in checks]
        return all(ok for ok, _ in results), "; ".join(detail for _, detail in results)

    return check


def order_is(field_name: str, titles: list[str], expected: tuple[str, ...]):  # type: ignore[no-untyped-def]
    def check(ctx: Context) -> tuple[bool, str]:
        comparison = ctx.kb.compare(titles, field_name)
        return comparison.order == expected, f"order={comparison.order}"

    return check


def first_date(text: str) -> date | None:
    match = _DATE.search(text)
    if match is None:
        return None
    parts = [int(x) for x in match.groups() if x is not None]
    return date(*parts)


def baseline_first_date(doc: str, expected: date):  # type: ignore[no-untyped-def]
    return lambda ctx: first_date(ctx.texts[doc]) == expected


def baseline_supersession(target_title: str, expected_repealed: bool):  # type: ignore[no-untyped-def]
    """Naive rule: a policy is repealed if any document revises it or is based on it."""

    def check(ctx: Context) -> bool:
        repealed = any(
            relation.kind in {RelationKind.REPEALS, RelationKind.BASED_ON, RelationKind.REVISES}
            and target_title in relation.target_title
            for record in ctx.kb.records
            for relation in record.relations
        )
        return repealed == expected_repealed

    return check


EPROC = "0cc6fb0a-c769-489e-9e2d-9e5e5e9eabf1"
EXPERTS = "5f56afe5-6787-4187-8f68-2449ab2e40bf"
ERC = "cdc49131-28dd-4d8a-8f94-5da779214af8"
AID = "59d5f8ac-55c8-44dc-a2f6-99865ccaa505"
RND = "6f778a09-84c4-46ac-82e2-dc86dc339a31"
SEWAGE = "90a2284c-6488-4e36-b9a0-d9dce547b8ad"
QUALITY = "c85858a2-6220-4cce-8a7e-05ef8e13b781"
FIRE = "e9c76125-2804-4813-9aec-976f34d3bb50"
FRAMEWORK = "fcd5a962-38de-4f14-8c80-03659fcc9470"
ELECTRONICS = "d8c613df-bba8-4fb7-953e-8fc8cb77a086"
CLIMATE = "fdbcfca3-0fe4-4313-859d-2cac2b7150f4"
GHG = "c4efff0f-60e7-471e-8b12-4ca1614f6c66"
STORAGE = "6b5c0bf5-90dd-443b-b9b0-896140d4abfe"
EQUIPMENT = "7a680b70-e5e4-4587-ac0d-d2a0c738a280"
FOOTPRINT = "f31f6ad7-c477-4573-8fec-6690f9ccb91a"
CHENGYU = "46882241-e839-4381-8bc5-66f41c1781ad"
DATA_CENTER = "491dbccd-e1ab-4f1a-a5df-0b259164e284"
CAPITAL = "3faf866d-dcd0-46ad-bb82-1615b1f2c012"
CREDIT = "deb225a5-1ddc-4978-9ddf-283c792d160e"
MEETING = "7d0fe8e0-8ff4-454e-b6e7-6c6d64fe4d94"

S = TemporalStatus
PROBES = [
    Probe(
        "cand-v1-eproc-start",
        "extraction",
        "effective 2025-07-10 and validity 5 years",
        all_of(
            fact_is(EPROC, "effective_on", date(2025, 7, 10)),
            fact_is(EPROC, "validity_years", 5),
        ),
        baseline_first_date(EPROC, date(2025, 7, 10)),
    ),
    Probe(
        "cand-v1-eproc-basis",
        "relation",
        "based_on the 暂行办法 川财规〔2021〕8号",
        relation(EPROC, RelationKind.BASED_ON, "川财规〔2021〕8号", "暂行办法"),
    ),
    Probe(
        "cand-v1-eproc-repeal-unstated",
        "temporal_status",
        "暂行办法 must NOT be reported repealed (no repeal statement)",
        status_is(
            "四川省政府采购项目电子化采购管理暂行办法",
            REFERENCE_DATE,
            {S.UNKNOWN, S.EFFECTIVE_NO_END_STATED, S.WITHIN_STATED_VALIDITY},
        ),
        baseline_supersession("电子化采购管理暂行办法", expected_repealed=False),
    ),
    Probe(
        "cand-v1-experts-repeal",
        "temporal_status",
        "川财采〔2017〕62号: repeal reported by an interpretation page -> repeal_unresolved",
        all_of(
            status_is("川财采〔2017〕62号", date(2023, 10, 7), {S.REPEAL_UNRESOLVED}),
            note_contains("川财采〔2017〕62号", date(2023, 10, 7), "转述"),
            fact_is(EXPERTS, "effective_on", date(2023, 10, 7)),
        ),
        baseline_supersession("评审专家管理实施办法", expected_repealed=True),
        changed=(
            "P9-02: v1 expected repealed_per_statement. The source is an interpretation page "
            "that reports the repeal; the repealing act itself is not in the corpus, so v2 "
            "returns repeal_unresolved with the evidence"
        ),
        diverges_from_candidate=True,
    ),
    Probe(
        "cand-v1-erc-start",
        "extraction",
        "effective 2024-11-11",
        fact_is(ERC, "effective_on", date(2024, 11, 11)),
        baseline_first_date(ERC, date(2024, 11, 11)),
    ),
    Probe(
        "cand-v1-erc-asof",
        "temporal_status",
        "as of 2024-11-01 (parsed from the question): not yet effective",
        status_is("四川省工程研究中心管理办法", "cand-v1-erc-asof", {S.NOT_YET_EFFECTIVE}),
    ),
    Probe(
        "cand-v1-erc-validity-unanswerable",
        "abstention",
        "validity not stated -> no validity / expiry fact",
        absent(ERC, "validity_years", "validity_period", "validity_window", "expires_on"),
    ),
    Probe(
        "cand-v1-student-aid-expiry",
        "extraction",
        "derived validity window, nominal end 2027-10-09; no exact expires_on",
        all_of(
            fact_is(AID, "effective_on", date(2024, 10, 10)),
            fact_is(AID, "validity_years", 3),
            window_end_is(AID, date(2027, 10, 9)),
            absent(AID, "expires_on"),
        ),
        changed=(
            "P9-01: v1 expected a derived exact expires_on 2027-10-09; v2 derives a validity "
            "window with a nominal end and an unverified counting convention (the candidate "
            "answer itself says 2027年10月前后, 推算)"
        ),
    ),
    Probe(
        "cand-v1-rnd-vs-aid-compare",
        "comparison",
        "研发平台 (2024-09-30) before 学生资助 (2024-10-10); both 3 years",
        all_of(
            order_is(
                "effective_on",
                [
                    "中央和省级财政学生资助资金管理办法",
                    "省级财政规上工业企业研发平台建设专项资金管理办法",
                ],
                (
                    "省级财政规上工业企业研发平台建设专项资金管理办法",
                    "中央和省级财政学生资助资金管理办法",
                ),
            ),
            fact_is(RND, "validity_years", 3),
            fact_is(AID, "validity_years", 3),
        ),
    ),
    Probe(
        "cand-v1-construction-compare",
        "comparison",
        "污水处理设施 (2025-03-01) before 工程质量监督 (2025-05-01)",
        order_is(
            "effective_on",
            [
                "四川省房屋建筑和市政基础设施工程质量监督管理办法",
                "四川省城市生活污水处理设施运营管理办法",
            ],
            (
                "四川省城市生活污水处理设施运营管理办法",
                "四川省房屋建筑和市政基础设施工程质量监督管理办法",
            ),
        ),
    ),
    Probe(
        "cand-v1-fire-start",
        "relation",
        "effective 2025-06-15; legal basis 住房城乡建设部令第58号",
        all_of(
            fact_is(FIRE, "effective_on", date(2025, 6, 15)),
            relation(
                FIRE,
                RelationKind.LEGAL_BASIS,
                "住房城乡建设部令第58号",
                "消防设计审查验收",
            ),
        ),
        baseline_first_date(FIRE, date(2025, 6, 15)),
    ),
    Probe(
        "cand-v1-framework-start",
        "extraction",
        "effective 2025-02-01",
        fact_is(FRAMEWORK, "effective_on", date(2025, 2, 1)),
        baseline_first_date(FRAMEWORK, date(2025, 2, 1)),
    ),
    Probe(
        "cand-v1-electronics-date",
        "extraction",
        "signed (成文) 2023-08-10 by 工业和信息化部, 财政部; no 印发 date stated",
        all_of(
            fact_is(ELECTRONICS, "signed_on", date(2023, 8, 10)),
            absent(ELECTRONICS, "issued_on"),
            issuers_include(ELECTRONICS, ["工业和信息化部", "财政部"], exact=True),
        ),
        baseline_first_date(ELECTRONICS, date(2023, 8, 10)),
        changed=(
            "P9-01: v1 stored the signature date as issued_on; v2 stores it as signed_on "
            "(the candidate question asks for the 成文日期)"
        ),
    ),
    Probe(
        "cand-v1-climate-date-conflict",
        "extraction",
        "issued 2023-04-19; 2023-04-21 is the page date, kept apart",
        all_of(
            fact_is(CLIMATE, "issued_on", date(2023, 4, 19)),
            fact_is(CLIMATE, "page_published", date(2023, 4, 21)),
        ),
        baseline_first_date(CLIMATE, date(2023, 4, 19)),
    ),
    Probe(
        "cand-v1-ghg-publisher",
        "extraction",
        "released (公告发布) 2022-12-26 by 四川省市场监督管理局",
        all_of(
            fact_is(GHG, "released_on", date(2022, 12, 26)),
            issuers_include(GHG, ["四川省市场监督管理局"], exact=True),
        ),
        baseline_first_date(GHG, date(2022, 12, 26)),
        changed="P9-01: v1 stored 公告发布 as issued_on; v2 keeps 发布 apart (released_on)",
    ),
    Probe(
        "cand-v1-ghg-start",
        "extraction",
        "DB51/T 2987-2022 effective 2023-02-01",
        all_of(
            fact_is(GHG, "document_number", "DB51/T 2987-2022"),
            fact_is(GHG, "effective_on", date(2023, 2, 1)),
        ),
        baseline_first_date(GHG, date(2023, 2, 1)),
    ),
    Probe(
        "cand-v1-storage-issuers",
        "extraction",
        "issuers 国家发展改革委, 国家能源局",
        issuers_include(STORAGE, ["国家发展改革委", "国家能源局"], exact=True),
    ),
    Probe(
        "cand-v1-equipment-issuers",
        "extraction",
        "seven issuing bodies",
        issuers_include(
            EQUIPMENT,
            [
                "工业和信息化部",
                "国家发展改革委",
                "财政部",
                "中国人民银行",
                "税务总局",
                "市场监管总局",
            ],
        ),
    ),
    Probe(
        "cand-v1-carbon-footprint",
        "extraction",
        "issued 2025-06-05 by 生态环境厅, 省发展改革委, 经济和信息化厅 (and others)",
        all_of(
            fact_is(FOOTPRINT, "issued_on", date(2025, 6, 5)),
            issuers_include(FOOTPRINT, ["生态环境厅", "省发展改革委", "经济和信息化厅"]),
        ),
        baseline_first_date(FOOTPRINT, date(2025, 6, 5)),
    ),
    Probe(
        "cand-v1-chengyu-market",
        "extraction",
        "渝府办发〔2023〕15号, 2023-02-02, 重庆市政府办公厅 + 四川省政府办公厅",
        all_of(
            fact_is(CHENGYU, "document_number", "渝府办发〔2023〕15号"),
            fact_is(CHENGYU, "issued_on", date(2023, 2, 2)),
            issuers_include(CHENGYU, ["重庆市政府办公厅", "四川省政府办公厅"], exact=True),
        ),
        baseline_first_date(CHENGYU, date(2023, 2, 2)),
    ),
    Probe(
        "cand-v1-data-center-unit",
        "extraction",
        "issuer 省发展改革委（省数据局）",
        issuers_include(DATA_CENTER, ["省发展改革委（省数据局）"], exact=True),
    ),
    Probe(
        "cand-v1-state-capital-start",
        "extraction",
        "revised version, effective 2024-10-01",
        all_of(
            fact_is(CAPITAL, "effective_on", date(2024, 10, 1)),
            fact_is(CAPITAL, "revised_version", True),
        ),
        baseline_first_date(CAPITAL, date(2024, 10, 1)),
    ),
    Probe(
        "cand-v1-credit-measures-start",
        "extraction",
        "effective 2025-07-25",
        fact_is(CREDIT, "effective_on", date(2025, 7, 25)),
        baseline_first_date(CREDIT, date(2025, 7, 25)),
    ),
    Probe(
        "cand-v1-meeting-validity-unanswerable",
        "abstention",
        "validity not stated -> no validity / expiry fact",
        absent(
            MEETING,
            "validity_years",
            "validity_period",
            "validity_window",
            "expires_on",
        ),
    ),
]


# ------------------------------------------------------------- analyses
def coverage(records: list[PolicyRecord]) -> dict[str, Any]:
    fields: Counter[str] = Counter()
    relations: Counter[str] = Counter()
    for record in records:
        for name, fact in record.facts.items():
            fields[f"{name}:{fact.status.value}"] += 1
        for item in record.relations:
            relations[item.kind.value] += 1
    return {
        "documents": len(records),
        "facts": dict(sorted(fields.items())),
        "relations": dict(sorted(relations.items())),
        "documents_with_effective_on": sum(1 for r in records if r.get("effective_on")),
        "documents_with_issuers": sum(1 for r in records if r.get("issuers")),
        "documents_without_any_fact": sum(1 for r in records if not r.facts and not r.relations),
    }


def integrity(records: list[PolicyRecord], texts: dict[str, str]) -> dict[str, Any]:
    spans = bad_spans = stated_without_evidence = derived_without_premise = 0
    repeal_without_verb = 0
    for record in records:
        for fact in record.facts.values():
            if fact.status is FactStatus.STATED and not fact.evidence and fact.rule != "query":
                stated_without_evidence += 1
            if fact.status is FactStatus.DERIVED and not fact.evidence:
                derived_without_premise += 1
            for item in fact.evidence:
                spans += 1
                bad_spans += texts[item.document_id][item.start : item.end] != item.quote
        for relation in record.relations:
            for item in (relation.evidence, *relation.transition):
                spans += 1
                bad_spans += texts[item.document_id][item.start : item.end] != item.quote
            if relation.kind is RelationKind.REPEALS and not re.search(
                r"废止|失效|停止执行", relation.evidence.quote
            ):
                repeal_without_verb += 1
    return {
        "evidence_spans": spans,
        "evidence_spans_not_matching_text": bad_spans,
        "stated_facts_without_evidence": stated_without_evidence,
        "derived_facts_without_premises": derived_without_premise,
        "repeal_relations_without_repeal_verb": repeal_without_verb,
    }


def region_agreement(
    records: list[PolicyRecord], docs: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    expected = {"全国": "national", "四川省": "provincial"}
    rows: Counter[str] = Counter()
    for record in records:
        level = record.value("admin_level")
        region = docs[record.document_id].get("region")
        if level is None:
            rows["no_level_extracted"] += 1
        elif expected.get(str(region)) == level:
            rows["agree"] += 1
        else:
            rows[f"disagree:{region}->{level}"] += 1
    extracted = sum(v for k, v in rows.items() if k != "no_level_extracted")
    return {
        "counts": dict(sorted(rows.items())),
        "agreement_rate": round(rows["agree"] / extracted, 4) if extracted else None,
        "agreement_ci95": wilson(rows["agree"], extracted),
        "note": "region is corpus metadata of the publishing site, not an independent label",
    }


def linking(
    kb: PolicyKnowledgeBase, items: list[dict[str, Any]], records: list[PolicyRecord]
) -> dict[str, Any]:
    subject_docs: dict[str, set[str]] = {}
    for record in records:
        subject_docs.setdefault(record.subject, set()).add(record.document_id)
    per_item = []
    for item in items:
        sources = set(item.get("source_document_ids") or [])
        ranked = kb.link(item["question"], top=3)
        top_subject, score = ranked[0]
        hit = bool(subject_docs.get(top_subject, set()) & sources)
        relation_target = top_subject not in subject_docs
        if relation_target:  # a policy known only from a relation in a source document
            hit = any(
                record.document_id in sources
                and any(rel.target_title == top_subject for rel in record.relations)
                for record in records
            )
        per_item.append(
            {
                "item_id": item["item_id"],
                "top": top_subject,
                "score": round(score, 3),
                "hit": hit,
            }
        )
    hits = sum(row["hit"] for row in per_item)
    return {
        "items": len(per_item),
        "top1_hits": hits,
        "top1_accuracy": round(hits / len(per_item), 4) if per_item else None,
        "ci95": wilson(hits, len(per_item)),
        "per_item": per_item,
    }


def identity_report(records: list[PolicyRecord]) -> list[dict[str, Any]]:
    return identity_groups(records)


def regression(path: Path) -> dict[str, Any]:
    rows = [row for case in load_jsonl(path) for row in check_case(case)]
    by_case: dict[str, bool] = {}
    by_finding: dict[str, list[int]] = {}
    for row in rows:
        by_case[row["case_id"]] = by_case.get(row["case_id"], True) and row["pass"]
        tally = by_finding.setdefault(row["finding"], [0, 0])
        tally[0] += row["pass"]
        tally[1] += 1
    return {
        "label_status": (
            "synthetic_regression_only: written after the fixes to encode the v2 design; "
            "a pass here is by construction and says nothing about generalisation"
        ),
        "expectations": len(rows),
        "expectations_pass": sum(row["pass"] for row in rows),
        "cases": len(by_case),
        "cases_pass": sum(by_case.values()),
        "by_finding": {key: {"pass": a, "n": n} for key, (a, n) in sorted(by_finding.items())},
        "failures": [row for row in rows if not row["pass"]],
    }


def _flat(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def changes_vs_v1(records: list[PolicyRecord], v1_path: Path) -> dict[str, Any]:
    """Per field: documents whose value was added, removed or changed since v1."""

    old = {row["document_id"]: row for row in json.loads(v1_path.read_text())["records"]}
    tally: Counter[str] = Counter()
    rows = []
    for record in records:
        previous = old.get(record.document_id)
        if previous is None:
            # A document v1 never saw: every field and relation counts as added.
            tally["documents:added"] += 1
            previous = {"facts": {}, "relations": []}
        before = {name: fact["value"] for name, fact in previous["facts"].items()}
        after = {name: fact.as_dict()["value"] for name, fact in record.facts.items()}
        for name in sorted(set(before) | set(after)):
            if name not in after:
                change = "removed"
            elif name not in before:
                change = "added"
            elif _flat(before[name]) != _flat(after[name]):
                change = "changed"
            else:
                continue
            tally[f"{name}:{change}"] += 1
            if name not in FREE_TEXT_FIELDS:
                rows.append(
                    {
                        "document_id": record.document_id,
                        "field": name,
                        "change": change,
                        "v1": before.get(name),
                        "v2": after.get(name),
                    }
                )
        old_relations = [
            (item["kind"], item["target_title"], item["target_number"])
            for item in previous["relations"]
        ]
        new_relations = [
            (item.kind.value, item.target_title, item.target_number) for item in record.relations
        ]
        if old_relations != new_relations:
            tally["relations:changed"] += 1
        for item in record.relations:
            if item.kind is RelationKind.REPEALS:
                tally[f"repeal:{item.modality.value}:{item.scope.value}"] += 1
    return {"counts": dict(sorted(tally.items())), "rows": rows}


def lineage() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=REPO, capture_output=True, text=True, check=False
        ).stdout.strip()

    return {
        "commit": git("rev-parse", "HEAD") or None,
        "dirty": bool(git("status", "--porcelain", "--", "backend/app", "scripts/eval")),
    }


class InputError(Exception):
    """A required input is missing; reported as a stable code, never as a traceback."""

    def __init__(self, code: str, detail: list[str]) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def missing_probe_items(items: dict[str, dict[str, Any]]) -> list[str]:
    return sorted({probe.item_id for probe in PROBES} - set(items))


def preflight(paths: dict[str, Path | None]) -> list[str]:
    """Every required input exists, is readable and holds at least one row."""

    problems = []
    for role, path in paths.items():
        if path is None:
            continue
        if not path.is_file():
            problems.append(f"{role}: not a readable file")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            problems.append(f"{role}: unreadable ({type(exc).__name__})")
            continue
        if not text.strip():
            problems.append(f"{role}: empty")
    return problems


def run_probes(ctx: Context) -> dict[str, Any]:
    missing = missing_probe_items(ctx.items)
    if missing:
        raise InputError("missing_probe_items", missing)
    rows: list[dict[str, Any]] = []
    for probe in PROBES:
        try:
            ok, detail = probe.check(ctx)
        except KeyError:
            # A probe reads an item or a document that the inputs do not hold.
            raise InputError("probe_input_missing", [probe.item_id]) from None
        agrees = ok and not probe.diverges_from_candidate
        base = None if probe.baseline is None else bool(probe.baseline(ctx))
        rows.append(
            {
                "item_id": probe.item_id,
                "capability": probe.capability,
                "probe": probe.description,
                "expectation_changed_in_v2": probe.changed,
                "pass": ok,
                "agrees_with_candidate_answer": agrees,
                "detail": detail,
                "baseline_agrees_with_candidate_answer": base,
            }
        )
    by_capability: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = by_capability.setdefault(row["capability"], {"n": 0, "pass": 0})
        entry["n"] += 1
        entry["pass"] += row["pass"]
    for entry in by_capability.values():
        entry["ci95"] = wilson(entry["pass"], entry["n"])
    unchanged = [row for row in rows if row["expectation_changed_in_v2"] is None]
    paired = [row for row in rows if row["baseline_agrees_with_candidate_answer"] is not None]
    b = sum(
        1
        for row in paired
        if row["agrees_with_candidate_answer"] and not row["baseline_agrees_with_candidate_answer"]
    )
    c = sum(
        1
        for row in paired
        if row["baseline_agrees_with_candidate_answer"] and not row["agrees_with_candidate_answer"]
    )
    passed = sum(row["pass"] for row in rows)
    agree = sum(row["agrees_with_candidate_answer"] for row in rows)
    return {
        "n": len(rows),
        "pass": passed,
        "pass_rate": round(passed / len(rows), 4),
        "ci95": wilson(passed, len(rows)),
        "unchanged_expectations": {
            "n": len(unchanged),
            "pass": sum(row["pass"] for row in unchanged),
        },
        "changed_expectations": [
            {"item_id": row["item_id"], "why": probe.changed, "pass": row["pass"]}
            for row, probe in zip(rows, PROBES, strict=True)
            if probe.changed is not None
        ],
        "agrees_with_candidate_answer": {"n": len(rows), "agree": agree},
        "by_capability": by_capability,
        "paired_with_baseline_on_candidate_agreement": {
            "n": len(paired),
            "system_agree": sum(row["agrees_with_candidate_answer"] for row in paired),
            "baseline_agree": sum(
                bool(row["baseline_agrees_with_candidate_answer"]) for row in paired
            ),
            "system_only": b,
            "baseline_only": c,
            "mcnemar_exact_p": round(mcnemar_exact(b, c), 6),
        },
        "rows": rows,
    }


def print_summary(result: dict[str, Any], probes: dict[str, Any], conflicts: int) -> None:
    summary = {key: result[key] for key in ("coverage", "integrity", "region_agreement")}
    summary["probes"] = {k: v for k, v in probes.items() if k != "rows"}
    summary["linking"] = {k: v for k, v in result["subject_linking"].items() if k != "per_item"}
    summary["regression_set"] = {
        k: v for k, v in result["regression_set"].items() if k != "failures"
    }
    summary["identity_groups"] = len(result["identity_groups"])
    summary["conflicts"] = conflicts
    if result["changes_vs_v1"] is not None:
        summary["changes_vs_v1"] = result["changes_vs_v1"]["counts"]
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    for row in probes["rows"]:
        print(
            "PASS" if row["pass"] else "FAIL",
            "changed" if row["expectation_changed_in_v2"] else "-",
            row["item_id"],
            row["detail"],
        )


def extract_all(
    extractor: PolicyFactExtractor, docs_list: list[dict[str, Any]]
) -> tuple[list[PolicyRecord], list[dict[str, str]]]:
    """Extract every document; a failure is recorded per document, never skipped silently.

    Only the exception type and the document id are reported: an exception message can
    quote document text, so it never reaches stdout or a result file.
    """

    records: list[PolicyRecord] = []
    errors: list[dict[str, str]] = []
    for doc in docs_list:
        try:
            records.append(
                extractor.extract(
                    doc["document_id"],
                    doc["text"],
                    title=doc.get("title") or "",
                    kind=doc.get("document_kind"),
                )
            )
        except Exception as exc:  # reported per document; the run fails below
            errors.append(
                {
                    "document_id": str(doc.get("document_id")),
                    "code": "extraction_failed",
                    "error": type(exc).__name__,
                }
            )
    return records, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--corpus-metadata", type=Path)
    parser.add_argument("--items", type=Path, required=True)
    parser.add_argument("--regression-set", type=Path, required=True)
    parser.add_argument("--v1-results", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--allow-unpinned", action="store_true")
    parser.add_argument(
        "--withhold-existing",
        type=Path,
        help="only withhold text-prefix subjects in this existing result file, then stop",
    )
    parser.add_argument(
        "--fail-on-probe-failure",
        action="store_true",
        help="exit 1 when any probe fails (for CI); by default a failed probe is only reported",
    )
    args = parser.parse_args(argv)
    problems = preflight(
        {
            "corpus": args.corpus,
            "corpus_metadata": args.corpus_metadata,
            "items": None if args.withhold_existing else args.items,
            "regression_set": None if args.withhold_existing else args.regression_set,
            "v1_results": args.v1_results,
            "withhold_existing": args.withhold_existing,
        }
    )
    if problems:
        print(json.dumps({"error": "input_unavailable", "problems": problems}, indent=1))
        return 1
    if args.withhold_existing:
        check_input(args.corpus, "corpus", args.allow_unpinned)
        documents = load_documents(args.corpus, args.corpus_metadata)
        print(json.dumps(withhold_existing(args.withhold_existing, documents)))
        return 0

    inputs = {
        "corpus": check_input(args.corpus, "corpus", args.allow_unpinned),
        "items": check_input(args.items, "items", args.allow_unpinned),
        "regression_set": check_input(args.regression_set, "regression_set", args.allow_unpinned),
    }
    if args.corpus_metadata:
        inputs["corpus_metadata"] = check_input(
            args.corpus_metadata, "corpus_metadata", args.allow_unpinned
        )
    if args.v1_results:
        inputs["v1_results"] = check_input(args.v1_results, "v1_results", args.allow_unpinned)
    docs_list = load_documents(args.corpus, args.corpus_metadata)
    docs = {doc["document_id"]: doc for doc in docs_list}
    texts = {doc_id: doc["text"] for doc_id, doc in docs.items()}
    items_list = load_jsonl(args.items)
    items = {item["item_id"]: item for item in items_list}
    missing = missing_probe_items(items)
    if missing:
        print(json.dumps({"error": "missing_probe_items", "item_ids": missing}, indent=1))
        return 1

    extractor = PolicyFactExtractor()
    started = time.perf_counter()
    records, extraction_errors = extract_all(extractor, docs_list)
    extraction_ms = (time.perf_counter() - started) * 1000
    if extraction_errors:
        # A partial result must not replace a published one: report every failing
        # document and stop before any metric is computed or --out is written.
        report = {"extraction_errors": extraction_errors, "documents": len(docs_list)}
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 1
    kb = PolicyKnowledgeBase(records)
    ctx = Context(kb, {record.document_id: record for record in records}, texts, items)
    try:
        probes = run_probes(ctx)
    except InputError as exc:
        print(json.dumps({"error": exc.code, "item_ids": exc.detail}, indent=1))
        return 1

    policy_items = [
        item
        for item in items_list
        if item["item_id"] in {probe.item_id for probe in PROBES}
        or item["question_type"] in {"temporal", "comparison"}
    ]
    conflicts = detect_conflicts(records)
    result = {
        "experiment": "policy_intelligence_offline_v2",
        "lineage": lineage(),
        "extractor": extractor.name,
        "reference_date_for_now": REFERENCE_DATE.isoformat(),
        "inputs": inputs,
        "documents": len(docs),
        "items": len(items),
        "label_status": (
            "candidate labels authored by an AI assistant; not independently human-verified; "
            "development results only. Probes are in-sample checks written against these "
            "items: not entailment, not generalisation, not gold."
        ),
        "redistribution": "no corpus text: quotes and free-text values are sha256 only",
        "external_model_calls": 0,
        "extraction_ms_total": round(extraction_ms, 1),
        "coverage": coverage(records),
        "integrity": integrity(records, texts),
        "region_agreement": region_agreement(records, docs),
        "identity_groups": identity_report(records),
        "conflicts_in_corpus": redact([conflict.as_dict() for conflict in conflicts]),
        "probes": probes,
        "subject_linking": linking(kb, policy_items, records),
        "regression_set": regression(args.regression_set),
        "changes_vs_v1": (
            None if args.v1_results is None else changes_vs_v1(records, args.v1_results)
        ),
        "records": redact([record.as_dict() for record in records]),
    }
    result, withheld = withhold_text_prefixes(result, text_prefixes(docs_list))
    result["data_governance"] = {"withheld_text_prefix_values": withheld}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print_summary(result, probes, len(conflicts))
    failed = any(not row["pass"] for row in probes["rows"])
    return 1 if args.fail_on_probe_failure and failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
