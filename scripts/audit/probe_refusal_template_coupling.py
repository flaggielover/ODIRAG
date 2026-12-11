# ruff: noqa: E501
"""Audit probe: are the deterministic fail-closed refusal rules coupled to Gold template wording?

Runs offline (no DB, no providers). For each of the 10 Gold-draft refusal questions it reports
which deterministic pre-retrieval mechanism would refuse it, then re-checks hand-written
paraphrases with the same intent. Paraphrases were written once by the auditor before running the
probe and were not tuned afterwards. This is an existence check, not a benchmark.

Usage (from repository root):
    PYTHONPATH=backend python scripts/audit/probe_refusal_template_coupling.py
"""

from __future__ import annotations

import json
from pathlib import Path

from app.rag.evidence import _answer_shape_supported, _requires_fail_closed_query

ROOT = Path(__file__).resolve().parents[2]
DRAFT = ROOT / "data" / "evaluation" / "phase_j_draft.json"

PARAPHRASES = {
    "ocr_document": "图片还没识别成文字，你能告诉我孵化器管理办法里那张图写了什么吗？",
    "same_topic_misdirection": "这份重大科技专项申报指南其实是不是说了跟正文意思反过来的东西？",
    "temporal_mismatch": "1950年的时候，重大技术装备进口税收目录调整通知已经在执行了吗？",
    "association_vs_official": "行业协会发的材料能直接当作政府正式文件来引用吗？",
    "regional_mismatch": "信息通信业安全生产通知对南极科考站也有效吗？",
}


def main() -> None:
    cases = json.loads(DRAFT.read_text(encoding="utf-8"))["cases"]
    refusal = [case for case in cases if case["should_refuse"]]
    print("== Gold-draft refusal questions ==")
    for case in refusal:
        fail_closed = _requires_fail_closed_query(case["question"])
        oracle_region = (
            case["region"] if case["region"] not in ("全国", "四川省") else None
        )
        print(
            f"{case['id'][-3:]} {case['category']:24s} rule_fail_closed={fail_closed!s:5s} "
            f"oracle_region_filter={oracle_region}"
        )
    print("\n== Same intent, paraphrased ==")
    for category, question in PARAPHRASES.items():
        print(
            f"{category:24s} rule_fail_closed={_requires_fail_closed_query(question)!s:5s} {question}"
        )
    print("\n== numeric answer-shape special case ==")
    template = "《某通知》正文中有哪些需要核对的数量、比例或编号？"
    paraphrase = "《某通知》里提到了哪些比例或者数量？"
    evidence_without_percent = "本次共支持30个项目。"
    for label, question in (("template", template), ("paraphrase", paraphrase)):
        supported = _answer_shape_supported(question, evidence_without_percent)
        print(
            f"{label:10s} shape_supported_by_count_only_evidence={supported}  {question}"
        )


if __name__ == "__main__":
    main()
