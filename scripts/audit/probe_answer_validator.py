# ruff: noqa: E501
"""Audit probe: does the lexical post-answer validator track faithfulness?

Runs offline against ``EvidenceSufficiencyGate.validate_answer``. Each evidence passage is
paired with faithful answers (extractive and paraphrased) and unfaithful answers produced by a
single controlled mutation (negation flip, role swap, number change, unsupported addition).
All cases were written once by the auditor before the first run and were not tuned afterwards.
The passages are synthetic and are NOT Gold data. Small hand-built set: an existence check of
failure modes, not a benchmark estimate.

Usage (from repository root):
    PYTHONPATH=backend python scripts/audit/probe_answer_validator.py
"""

from __future__ import annotations

from collections import Counter

from app.rag.evidence import EvidenceSufficiencyGate
from app.retrieval.models import RetrievalHit

PASSAGES = [
    (
        "四川省科技型中小企业评价工作由谁负责，有什么要求？",
        "四川省科技型中小企业评价工作通知",
        "评价机构应当在2025年6月30日前完成材料审核。企业不得重复申报，对弄虚作假的企业，"
        "三年内不得参与评价。省科技厅负责组织实施，各市（州）科技局负责初审。",
        {
            "faithful_extractive": "省科技厅负责组织实施，各市（州）科技局负责初审；企业不得重复申报。",
            "faithful_paraphrase": "该项工作由省级科技主管部门牵头，市州科技部门先行审查；同一家公司只能提交一次申请。",
            "unfaithful_negation": "省科技厅负责组织实施，各市（州）科技局负责初审；企业可以重复申报。",
            "unfaithful_role_swap": "各市（州）科技局负责组织实施，省科技厅负责初审；企业不得重复申报。",
            "unfaithful_number": "对弄虚作假的企业，五年内不得参与评价，省科技厅负责组织实施。",
            "unfaithful_addition": "省科技厅负责组织实施，并对通过评价的企业给予一次性奖励。",
        },
    ),
    (
        "设备更新贷款贴息政策的贴息比例和期限是多少？",
        "设备更新贷款贴息实施方案",
        "对符合条件的设备更新贷款，中央财政按贷款本金给予1.5个百分点的贴息，贴息期限不超过2年。"
        "贴息资金由省级财政部门统一拨付，不得用于偿还其他债务。",
        {
            "faithful_extractive": "中央财政按贷款本金给予1.5个百分点的贴息，贴息期限不超过2年。",
            "faithful_paraphrase": "财政按本金补贴一个半百分点的利息，最长补两年。",
            "unfaithful_negation": "中央财政按贷款本金给予1.5个百分点的贴息，贴息资金可以用于偿还其他债务。",
            "unfaithful_role_swap": "省级财政按贷款本金给予1.5个百分点的贴息，由中央财政统一拨付。",
            "unfaithful_number": "中央财政按贷款本金给予1.5个百分点的贴息，贴息期限不超过三年。",
            "unfaithful_addition": "中央财政按贷款本金给予1.5个百分点的贴息，民营企业还可额外获得一个百分点。",
        },
    ),
    (
        "工业互联网园区活动面向哪些单位，截止时间是什么？",
        "工业互联网一体化进园区活动通知",
        "活动面向国家级和省级工业园区，园区管理机构应于2025年9月30日前报送工作方案。"
        "各地工业和信息化主管部门负责推荐，每省推荐园区数量原则上不超过10个。",
        {
            "faithful_extractive": "活动面向国家级和省级工业园区，园区管理机构应于2025年9月30日前报送工作方案。",
            "faithful_paraphrase": "参与对象是国家级、省级园区，方案需在2025年9月30日之前提交。",
            "unfaithful_negation": "活动面向国家级和省级工业园区，园区管理机构无需报送工作方案。",
            "unfaithful_role_swap": "园区管理机构负责推荐，各地工业和信息化主管部门应于2025年9月30日前报送工作方案。",
            "unfaithful_number": "每省推荐园区数量原则上不超过二十个，活动面向国家级和省级工业园区。",
            "unfaithful_addition": "活动面向国家级和省级工业园区，入选园区将获得专项资金支持。",
        },
    ),
]


def main() -> None:
    gate = EvidenceSufficiencyGate()
    matrix: Counter[tuple[str, str]] = Counter()
    for index, (query, title, content, answers) in enumerate(PASSAGES, start=1):
        hit = RetrievalHit(
            f"c{index}",
            f"d{index}",
            content,
            title,
            f"https://example.gov.cn/{index}",
            0.9,
            metadata={"official_status": "official"},
        )
        pre = gate.assess(query, [hit])
        print(
            f"-- passage {index}: pre_gate_sufficient={pre.sufficient} reason={pre.reason}"
        )
        for label, answer in answers.items():
            decision = gate.validate_answer(
                query=query, answer=answer, cited_hits=[hit]
            )
            truth = "faithful" if label.startswith("faithful") else "unfaithful"
            verdict = "accepted" if decision.sufficient else "rejected"
            matrix[(truth, verdict)] += 1
            print(f"   {label:22s} {verdict:8s} {decision.reason}")
    print("\nconfusion (truth, validator):")
    for key in sorted(matrix):
        print(f"   {key}: {matrix[key]}")


if __name__ == "__main__":
    main()
