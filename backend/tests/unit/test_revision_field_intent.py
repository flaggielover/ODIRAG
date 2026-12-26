"""Classify requested values separately from publication scope and beneficiary."""

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_TITLE = "云岚市渔船更新补助办法"
_OWNER = f"《{_TITLE}》"
_FACT = RetrievalHit(
    "o",
    "o",
    "每艘渔船补助标准为3600元。申请截止日期为2024年3月31日。申请补助的渔船船龄应当满十年。",
    _TITLE,
    "",
    1.0,
)
_UPDATES = {
    "money": "每艘渔船补助标准调整为4800元。",
    "deadline": "申请截止日期延长至2024年8月31日。",
    "age": "申请补助的渔船船龄调整为满五年。",
    "other": "船员年龄调整为满十八年。",
    "denied": "每艘渔船补助标准调整为4800元的消息不实。",
    "denied_age": "船龄调整为满五年，系误传。",
    "same": "船龄调整为满十年。",
    "foreign": "渔船船龄调整为满五年。",
}


@pytest.mark.parametrize("which", _UPDATES)
@pytest.mark.parametrize(
    "text,field",
    [
        ("每艘渔船能补多少", "money"),
        ("每艘渔船可以领取多少资金", "money"),
        ("每家企业最高补助多少", "money"),
        ("每家企业补助上限是多少", "money"),
        ("补贴封顶金额是多少", "money"),
        ("最晚什么时候申请", "deadline"),
        ("申请到什么时候为止", "deadline"),
        ("申报最迟到哪天", "deadline"),
        ("什么时候开始申请", None),
        ("受理申请需要多少天", None),
        ("申请补助的渔船船龄应当满多少年", "age"),
        ("渔船船龄有什么要求", "age"),
        ("渔船更新能补多少年", None),
        ("向谁提出申请", None),
        ("补助比例是多少", None),
        ("补助资金什么时候发放", None),
        ("领取资金要交哪些材料", None),
        ("每户补贴最高能领多少年", None),
        ("领取补助的年龄上限是几岁", None),
        ("申请补助后最晚何时发放", None),
        ("每艘渔船可领多少补贴", "money"),
        ("每艘渔船可领补助上限", "money"),
    ],
)
def test_only_a_change_to_the_requested_dimension_vetoes(text, field, which):
    title = _OWNER if which != "foreign" else "《河屿市渔船更新补助办法》"
    update = RetrievalHit("n", "n", title + _UPDATES[which], "调整通知", "", 1.0)
    fact = _FACT
    if "每家" in text:
        from dataclasses import replace

        fact = replace(
            fact, content=fact.content.replace("每艘渔船补助标准", "每家企业最高补助上限")
        )
        update = replace(
            update, content=update.content.replace("每艘渔船补助标准", "每家企业最高补助上限")
        )
    for prefix in (_OWNER, "2021年以后发布的" + _OWNER + "，限2024年以前发布的文件有哪些，"):
        assert revised_fact(prefix + text + "？", [fact], [fact, update]) is (which == field)


@pytest.mark.parametrize(
    "changed,expected",
    [
        ("车龄调整为满八年。", False),
        ("拟将船龄调整为满八年。", False),
        ("船龄不调整。", False),
        ("船龄调整为满10年。", False),
        ("船龄调整为不超过十年。", True),
        ("船龄限制取消。", True),
        ("船龄调整为满八年。", True),
    ],
)
def test_eligibility_years_bind_to_subject_and_comparison(changed, expected):
    notice = RetrievalHit("n", "n", _OWNER + changed, "调整通知", "", 1.0)
    assert revised_fact(_OWNER + "船龄有什么要求？", [_FACT], [_FACT, notice]) is expected


@pytest.mark.parametrize(
    "change,veto",
    [
        ("申请受理部门调整为县农业局。", True),
        ("申请受理部门调整为县交通局。", False),
        ("申请受理部门拟调整为县农业局。", False),
        ("申请受理部门调整为县农业局，系误传。", False),
        ("申请截止日期延长至2024年5月1日。", False),
        ("审批部门调整为县农业局。", False),
        ("申请受理时间调整为每周三。", False),
    ],
)
def test_a_change_of_authority_is_separate_from_a_change_of_deadline(change, veto):
    from dataclasses import replace

    source = replace(_FACT, content="申请由县交通局受理。申请截止日期为2024年3月31日。")
    update = replace(
        _FACT, chunk_id="n", document_id="n", title="调整通知", content=_OWNER + change, metadata={}
    )
    for q in ("申请由哪个部门受理", "向谁提出申请"):
        assert revised_fact(_OWNER + q + "？", [source], [source, update]) is veto
