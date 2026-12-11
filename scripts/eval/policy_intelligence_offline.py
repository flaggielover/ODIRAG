"""Offline experiment for Phase 5 policy intelligence.

Inputs (both from the Phase 2 branch, ``data/evaluation/v2/``):

* ``--corpus``  real public-government excerpts (JSONL, 91 documents);
* ``--items``   Phase 2 *candidate* questions. Their expected answers were
  written by an AI assistant and have NOT been verified by independent human
  annotators: every number below that uses them is a development result
  against candidate labels, not a validated test score.

What is measured

1. coverage: which facts and relations the extractor states / derives on the
   real corpus;
2. integrity: every evidence span is an exact substring at its offsets, every
   derived fact cites its premises, every repeal relation quotes a repeal verb;
3. metadata agreement: lead-issuer admin level vs the corpus' region field;
4. probes: structured checks derived from the temporal / comparison /
   conflict / issuer candidate items (stated value, status and evidence);
5. baselines: "first date in the text" for dates and "a newer version or a
   based-on document means repeal" for repeal questions;
6. subject linking: does the question link to the source policy?

Run from the repository root::

    PYTHONPATH=backend python scripts/eval/policy_intelligence_offline.py \
        --corpus data/evaluation/v2/candidate_corpus_v1/documents.jsonl \
        --items data/evaluation/v2/candidate_v1/items.jsonl \
        --out docs/research/phase5/results/policy_intelligence_v1.json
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
    parse_as_of,
)

REFERENCE_DATE = date(2026, 12, 11)  # "现在" in candidate questions; recorded in the output
_DATE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日|(\d{4})-(\d{1,2})-(\d{1,2})")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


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
    return min(1.0, 2 * tail)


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
        return ok and cited and bool(fact.evidence), f"{name}={fact.value!r} ({fact.status.value})"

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
                ok = number is None or item.target_number == number
                return ok, f"{item.kind.value} 《{item.target_title}》 {item.target_number}"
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
        return result.status in expected, f"{result.status.value} as of {when} ({result.basis})"

    return check


def all_of(*checks):  # type: ignore[no-untyped-def]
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
            fact_is(EPROC, "effective_on", date(2025, 7, 10)), fact_is(EPROC, "validity_years", 5)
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
        "川财采〔2017〕62号 repealed from 2023-10-07 per statement",
        all_of(
            status_is("川财采〔2017〕62号", date(2023, 10, 7), {S.REPEALED_PER_STATEMENT}),
            fact_is(EXPERTS, "effective_on", date(2023, 10, 7)),
        ),
        baseline_supersession("评审专家管理实施办法", expected_repealed=True),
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
        absent(ERC, "validity_years", "expires_on"),
    ),
    Probe(
        "cand-v1-student-aid-expiry",
        "extraction",
        "expiry 2027-10-09 marked derived (effective + 3 years - 1 day)",
        all_of(
            fact_is(AID, "effective_on", date(2024, 10, 10)),
            fact_is(AID, "validity_years", 3),
            fact_is(AID, "expires_on", date(2027, 10, 9), FactStatus.DERIVED),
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
            relation(FIRE, RelationKind.LEGAL_BASIS, "住房城乡建设部令第58号", "消防设计审查验收"),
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
        "issued 2023-08-10 by 工业和信息化部, 财政部",
        all_of(
            fact_is(ELECTRONICS, "issued_on", date(2023, 8, 10)),
            issuers_include(ELECTRONICS, ["工业和信息化部", "财政部"], exact=True),
        ),
        baseline_first_date(ELECTRONICS, date(2023, 8, 10)),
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
        "issued 2022-12-26 by 四川省市场监督管理局",
        all_of(
            fact_is(GHG, "issued_on", date(2022, 12, 26)),
            issuers_include(GHG, ["四川省市场监督管理局"], exact=True),
        ),
        baseline_first_date(GHG, date(2022, 12, 26)),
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
        absent(MEETING, "validity_years", "expires_on"),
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
        for item in record.relations:
            spans += 1
            bad_spans += texts[item.evidence.document_id][
                item.evidence.start : item.evidence.end
            ] != (item.evidence.quote)
            if item.kind is RelationKind.REPEALS and not re.search(
                r"废止|失效|停止执行", item.evidence.quote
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
    rows = Counter()
    for record in records:
        level = record.value("admin_level")
        region = docs[record.document_id].get("region")
        if level is None:
            rows["no_level_extracted"] += 1
        elif expected.get(region) == level:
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
            {"item_id": item["item_id"], "top": top_subject, "score": round(score, 3), "hit": hit}
        )
    hits = sum(row["hit"] for row in per_item)
    return {
        "items": len(per_item),
        "top1_hits": hits,
        "top1_accuracy": round(hits / len(per_item), 4) if per_item else None,
        "ci95": wilson(hits, len(per_item)),
        "per_item": per_item,
    }


def git_version() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--items", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    docs_list = load_jsonl(args.corpus)
    docs = {doc["document_id"]: doc for doc in docs_list}
    texts = {doc_id: doc["text"] for doc_id, doc in docs.items()}
    items_list = load_jsonl(args.items)
    items = {item["item_id"]: item for item in items_list}

    extractor = PolicyFactExtractor()
    started = time.perf_counter()
    records = [
        extractor.extract(
            doc["document_id"],
            doc["text"],
            title=doc.get("title") or "",
            kind=doc.get("document_kind"),
        )
        for doc in docs_list
    ]
    extraction_ms = (time.perf_counter() - started) * 1000
    kb = PolicyKnowledgeBase(records)
    ctx = Context(kb, {record.document_id: record for record in records}, texts, items)

    probe_rows = []
    for probe in PROBES:
        assert probe.item_id in items, probe.item_id
        ok, detail = probe.check(ctx)
        base = None if probe.baseline is None else bool(probe.baseline(ctx))
        probe_rows.append(
            {
                "item_id": probe.item_id,
                "capability": probe.capability,
                "question": items[probe.item_id]["question"],
                "candidate_answer_points": items[probe.item_id]["expected_answer_points"],
                "probe": probe.description,
                "pass": ok,
                "detail": detail,
                "baseline_pass": base,
            }
        )
    by_capability: dict[str, dict[str, Any]] = {}
    for row in probe_rows:
        entry = by_capability.setdefault(row["capability"], {"n": 0, "pass": 0})
        entry["n"] += 1
        entry["pass"] += row["pass"]
    for entry in by_capability.values():
        entry["ci95"] = wilson(entry["pass"], entry["n"])
    paired = [row for row in probe_rows if row["baseline_pass"] is not None]
    b = sum(1 for row in paired if row["pass"] and not row["baseline_pass"])
    c = sum(1 for row in paired if row["baseline_pass"] and not row["pass"])
    passed = sum(row["pass"] for row in probe_rows)

    policy_items = [
        item
        for item in items_list
        if item["item_id"] in {probe.item_id for probe in PROBES}
        or item["question_type"] in {"temporal", "comparison"}
    ]
    conflicts = detect_conflicts(records)
    result = {
        "experiment": "policy_intelligence_offline",
        "code_version": git_version(),
        "extractor": extractor.name,
        "reference_date_for_now": REFERENCE_DATE.isoformat(),
        "inputs": {
            "corpus": {"file": args.corpus.name, "sha256": sha256(args.corpus), "docs": len(docs)},
            "items": {"file": args.items.name, "sha256": sha256(args.items), "items": len(items)},
        },
        "label_status": (
            "candidate labels authored by an AI assistant; not independently human-verified; "
            "development results only"
        ),
        "extraction_ms_total": round(extraction_ms, 1),
        "coverage": coverage(records),
        "integrity": integrity(records, texts),
        "region_agreement": region_agreement(records, docs),
        "conflicts_in_corpus": [conflict.as_dict() for conflict in conflicts],
        "probes": {
            "n": len(probe_rows),
            "pass": passed,
            "pass_rate": round(passed / len(probe_rows), 4),
            "ci95": wilson(passed, len(probe_rows)),
            "by_capability": by_capability,
            "paired_with_baseline": {
                "n": len(paired),
                "system_pass": sum(row["pass"] for row in paired),
                "baseline_pass": sum(bool(row["baseline_pass"]) for row in paired),
                "system_only": b,
                "baseline_only": c,
                "mcnemar_exact_p": round(mcnemar_exact(b, c), 6),
            },
            "rows": probe_rows,
        },
        "subject_linking": linking(kb, policy_items, records),
        "records": [record.as_dict() for record in records],
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    summary = {key: result[key] for key in ("coverage", "integrity", "region_agreement")}
    summary["probes"] = {k: v for k, v in result["probes"].items() if k != "rows"}
    summary["linking"] = {k: v for k, v in result["subject_linking"].items() if k != "per_item"}
    summary["conflicts"] = len(conflicts)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for row in probe_rows:
        print(
            ("PASS" if row["pass"] else "FAIL"), row["baseline_pass"], row["item_id"], row["detail"]
        )


if __name__ == "__main__":
    main()
