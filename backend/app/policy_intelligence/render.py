"""Chinese explanations of assessments, with a citation for every premise."""

from __future__ import annotations

from datetime import date

from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact
from app.policy_intelligence.temporal import Comparison, StatusAssessment, TemporalStatus

_STATUS_TEXT = {
    TemporalStatus.NOT_YET_EFFECTIVE: "尚未施行",
    TemporalStatus.WITHIN_STATED_VALIDITY: "处于文件载明的有效期内",
    TemporalStatus.EFFECTIVE_NO_END_STATED: "已开始施行（文件未载明终止日期）",
    TemporalStatus.EXPIRED_PER_VALIDITY: "已超过文件载明的有效期",
    TemporalStatus.REPEALED_PER_STATEMENT: "已被明示废止",
    TemporalStatus.UNKNOWN: "无法判断",
}


def cite(evidence: tuple[Evidence, ...]) -> str:
    if not evidence:
        return "（无原文依据）"
    return "".join(f"[{item.document_id}:{item.start}-{item.end}]" for item in evidence)


def _value(value: object) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


def render_fact(fact: PolicyFact | None, label: str) -> str:
    if fact is None:
        return f"{label}：文件未载明"
    suffix = "（推算，非原文表述）" if fact.status is FactStatus.DERIVED else ""
    return f"{label}：{_value(fact.value)}{suffix}{cite(fact.evidence)}"


def render_status(assessment: StatusAssessment) -> str:
    head = (
        f"截至{assessment.as_of.isoformat()}，《{assessment.subject}》"
        f"{_STATUS_TEXT[assessment.status]}"
    )
    if assessment.basis is FactStatus.DERIVED:
        head += "（结论依赖推算）"
    lines = [head + cite(assessment.evidence) + "。"]
    lines.extend(f"说明：{note}。" for note in assessment.notes)
    return "\n".join(lines)


def render_comparison(comparison: Comparison, label: str) -> str:
    lines = [render_fact(row.fact, f"《{row.subject}》{label}") for row in comparison.rows]
    if comparison.order is not None and len(comparison.order) > 1:
        lines.append("先后顺序：" + " → ".join(f"《{subject}》" for subject in comparison.order))
    else:
        lines.append("因存在未载明的值，不给出先后顺序")
    lines.extend(f"说明：{note}" for note in comparison.notes)
    return "\n".join(lines)
