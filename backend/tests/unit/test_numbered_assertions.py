"""Public controls for exact-number evidence. The citation unit is the entire hit."""

import pytest

from app.rag.revision_conflict import provision_evidence, revised_fact
from app.retrieval.models import RetrievalHit

_NUMBER = "云人社〔2021〕36号"
_TITLE = "云岚市创业场租补贴办法"
_COST = "每户创业场租补贴标准是多少"
_END = "申请什么时候截止"


def _source(text):
    return RetrievalHit("c", "a", text, _TITLE, "", 1.0, metadata={"document_number": _NUMBER})


@pytest.mark.parametrize(
    "field,body,eligible",
    [
        (_END, "申请截止日期为3月31日。", True),
        (_END, "申请截止日期维持3月31日不变。", True),
        (_END, "申请截止日期为2024年2月29日。", True),
        (_END, "申请截止日期为2月30日。", False),
        (_END, "申请截止日期为2023年2月29日。", False),
        (_END, "申请截止日期拟维持3月31日不变。", False),
        (_END, "申请截止日期维持3月31日不变，该消息不实。", False),
        (_END, "设备购置补贴申请截止日期为2024年3月31日。", False),
        (_END, "创业场租补贴申请截止日期为2024年3月31日。", True),
        (_END, "第一批申请截止日期为3月31日。第二批申请截止日期为2024年6月30日。", False),
        (_END, "申请截止日期为3月31日。每户创业场租补贴3600元。", True),
        (_COST, "每户创业场租补贴标准保持3600元不变。", True),
        (_COST, "每户创业场租补贴标准仍为3600元不变。", True),
        (_COST, "每户创业场租补贴标准拟保持3600元不变。", False),
        (_COST, "创业场租补贴标准为3600元/户。", True),
        (_COST, "创业场租补贴标准为3600元／户。", True),
        (_COST, "创业场租补贴标准为3600元/人。", False),
        (_COST, "创业场租补贴标准为3600元。", False),
        (_COST, "每户创业场租补贴标准为3600元/人。", False),
        (_COST, "每户创业设备补贴标准为3600元。", False),
        (_COST, "每户设备购置补贴标准为3600元。", False),
        (_COST, "每户创业场租补贴标准为3600元或4800元。", False),
        (_COST, "每户创业场租补贴标准为3600元。每人设备购置补贴4800元。", False),
        (_COST, "每户创业场租补贴标准为3600元（0.36万元）。", True),
        (_COST, "每户创业场租补贴标准为3600元。申请截止日期为3月31日。", True),
    ],
)
def test_numbered_source_needs_one_matching_fact(field, body, eligible):
    hit = _source(body)
    for frame in ("", "文件中规定的"):
        assert bool(provision_evidence(_NUMBER + frame + field, (hit,))) is eligible


@pytest.mark.parametrize(
    "field,body,update",
    [
        (_END, "申请截止日期为3月31日。", "申请截止日期延长至9月1日。"),
        (_END, "申请截止日期维持3月31日不变。", "申请截止日期延长至2024年9月1日。"),
        (_COST, "每户创业场租补贴标准保持3600元不变。", "每户创业场租补贴标准调整至4800元。"),
        (_COST, "创业场租补贴标准为3600元/户。", "每户创业场租补贴标准调整至4800元。"),
    ],
)
def test_newly_recognized_original_is_still_subject_to_revision(field, body, update):
    hit = _source(body)
    notice = RetrievalHit("n", "b", f"《{_TITLE}》{update}", "调整通知", "", 1.0)
    assert revised_fact(_NUMBER + field, [hit], [hit, notice])


@pytest.mark.parametrize(
    "field,body,eligible",
    [
        (_COST, "每户创业场租补贴标准为3600元。设备购置补贴申请截止日期为3月31日。", True),
        (_COST, "每户创业补贴标准为3600元。", False),
        (_COST, "按户创业场租补贴标准为3600元。", True),
        (_COST, "按人创业场租补贴标准为3600元。", False),
        (_END, "申请截止日期为3月31日。每户设备购置补贴标准为3600元。", True),
        (_END, "申请截止日期为每年3月31日。", True),
        (_END, "申请截止日期未维持3月31日不变。", False),
        (_COST, "每户创业场租补贴标准未保持3600元不变。", False),
        (_END, "申请截止日期为0000年3月31日。", False),
    ],
)
def test_binding_is_local_and_preserves_typed_precision(field, body, eligible):
    assert bool(provision_evidence(_NUMBER + field, (_source(body),))) is eligible


def test_article_resolution_precedes_conflicting_rates():
    first = _source("第三条 每户创业场租补贴标准为3600元。")
    second = _source("第五条 每户创业场租补贴标准为4800元。")
    pool = (first, second)
    assert not provision_evidence(_NUMBER + _COST, pool)
    for frame in ("第三条，", "第三条规定的"):
        assert provision_evidence("依据" + _NUMBER + frame + _COST, pool) == (first,)


@pytest.mark.parametrize(
    "field,body,eligible",
    [
        (_COST, "每户每年创业场租补贴标准为3600元。", True),
        (_COST, "本办法规定每户创业场租补贴标准为3600元。", True),
        (_COST, "每户创业场租补贴标准原为3600元。", False),
        (_COST, "每户创业场租补贴标准不为3600元。", False),
        (_END, "申请截止日期不是3月31日。", False),
        (_END, "申请截止日期为202年3月31日。", False),
        (_END, "申请截止日期为2024年3月31日。培训时间为2024年4月10日。", True),
        (_END, "本办法自2024年1月1日起施行。申请截止日期为2024年3月31日。", True),
        (_END, "申请截止日期为3月31日，培训时间为2024年4月10日。", True),
        (_END, "金人社〔2021〕36号申请截止日期为3月31日。", False),
        (_COST, "金人社〔2021〕36号每户创业场租补贴标准为3600元。", False),
        (_END, "申请截止日期为2024年3月31日或4月10日。", False),
    ],
)
def test_bound_fact_is_current_and_has_one_owner_and_event(field, body, eligible):
    from app.rag.evidence import EvidenceSufficiencyGate

    q = _NUMBER + field
    hit = _source(body)
    assert bool(provision_evidence(q, (hit,))) is eligible
    assert EvidenceSufficiencyGate().assess(q, [hit]).sufficient is eligible


@pytest.mark.parametrize(
    "year,day,eligible",
    [
        ("", "3月31日", True),
        ("2024年", "3月31日", False),
        ("2024年", "2023年3月31日", False),
        ("2024年", "2024年3月31日", True),
    ],
)
@pytest.mark.parametrize("unrelated", ["培训时间", "培训截止日期"])
def test_calendar_year_must_belong_to_the_requested_event(year, day, eligible, unrelated):
    from app.rag.evidence import EvidenceSufficiencyGate

    q = _NUMBER + year + _END
    hit = _source(f"申请截止日期为{day}，{unrelated}为2024年4月10日。")
    assert bool(provision_evidence(q, (hit,))) is eligible
    assert EvidenceSufficiencyGate().assess(q, [hit]).sufficient is eligible


@pytest.mark.parametrize("link", ["", "文件中规定的", "中规定的", "要求的"])
@pytest.mark.parametrize(
    "field,body,eligible",
    [
        (_END, "申请截止日期为2024年3月31日。", True),
        (_END, "申请截止日期为3月31日。", False),
        (_END, "申请截止日期为2023年3月31日。", False),
        (_COST, "2024年每户创业场租补贴标准为3600元。", True),
        (_COST, "2024年创业场租补贴标准为3600元/户。", True),
        (_COST, "2024年创业设备补贴标准为3600元/户。", False),
        (_COST, "2024年每户创业设备补贴标准为3600元。", False),
        (_COST, "2023年每户创业场租补贴标准为3600元。", False),
        (_COST, "每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。", False),
        (_COST, "2023年每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。", False),
    ],
)
def test_numbered_field_preserves_annual_scope(link, field, body, eligible):
    from app.rag.evidence import EvidenceSufficiencyGate

    question = _NUMBER + link + "2024年" + field
    source = _source(body)
    other = RetrievalHit(
        "f", "b", "金人社〔2021〕36号每户创业场租补贴标准调整至9600元。", "调整通知", "", 1.0
    )
    hits = [source, other]
    assert list(provision_evidence(question, hits)) == ([source] if eligible else [])
    assert EvidenceSufficiencyGate().assess(question, hits).sufficient is eligible


@pytest.mark.parametrize(
    "prefix,conflict",
    [
        ("2024年度", True),
        ("2025年度", False),
        ("2025年3月1日", True),
        ("2025年起", True),
        ("", True),
    ],
)
@pytest.mark.parametrize("link", ["", "文件中规定的"])
def test_other_fiscal_period_is_not_a_change_to_the_requested_rate(prefix, conflict, link):
    fact = _source("2024年度每户创业场租补贴标准为3600元。")
    change = _NUMBER + prefix + "每户创业场租补贴标准调整为9600元。"
    notice = RetrievalHit("n", "b", change, "调整通知", "", 1.0)
    assert revised_fact(_NUMBER + link + "2024年度" + _COST, [fact], [fact, notice]) is conflict
    assert revised_fact(_NUMBER + _COST, [fact], [fact, notice])
