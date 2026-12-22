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
    TemporalStatus.REPEAL_UNRESOLVED: (
        "存在废止表述，但无法确认是否已废止（转述、附条件或未载明日期）"
    ),
    TemporalStatus.UNKNOWN: "无法判断",
}


def cite(evidence: tuple[Evidence, ...]) -> str:
    if not evidence:
        return "（无原文依据）"
    return "".join(f"[{item.document_id}:{item.start}-{item.end}]" for item in evidence)


_MODALITY_TEXT = {
    "proposed": "（拟议或草案表述，尚未确定）",
    "conditional": "（附条件：{condition}）",
}


def _value(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict) and "nominal_end" in value:
        start, end = _value(value["from"]), _value(value["nominal_end"])
        return f"{start}起{value['years']}年{value['months']}个月，名义末日{end}"
    if isinstance(value, dict) and set(value) == {"years", "months"}:
        return f"{value['years']}年{value['months']}个月"
    return str(value)


def render_fact(fact: PolicyFact | None, label: str) -> str:
    if fact is None:
        return f"{label}：文件未载明"
    suffix = "（推算，非原文表述）" if fact.status is FactStatus.DERIVED else ""
    modality = fact.attributes.get("modality")
    if isinstance(modality, str) and modality in _MODALITY_TEXT:
        suffix += _MODALITY_TEXT[modality].format(condition=fact.attributes.get("condition"))
    if "convention" in fact.attributes:
        suffix += "（期间计算规则原文未载明）"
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


def _no_value(fact: PolicyFact) -> str:
    if fact.field.endswith("_imprecise"):
        return f"写作“{'、'.join(fact.value['texts'])}”，无法确定到日"
    return "陈述互相冲突，未选取"


def render_comparison(comparison: Comparison, label: str) -> str:
    lines = [
        (
            f"《{row.subject}》{label}：{_no_value(row.conflict)}{cite(row.conflict.evidence)}"
            if row.conflict is not None
            else render_fact(row.fact, f"《{row.subject}》{label}")
        )
        for row in comparison.rows
    ]
    if comparison.order is not None and len(comparison.order) > 1:
        lines.append("先后顺序：" + " → ".join(f"《{subject}》" for subject in comparison.order))
    else:
        lines.append("因存在未载明的值，不给出先后顺序")
    lines.extend(f"说明：{note}" for note in comparison.notes)
    return "\n".join(lines)
