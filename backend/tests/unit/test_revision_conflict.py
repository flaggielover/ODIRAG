from __future__ import annotations

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

TITLE = "甲市老旧渔船更新补助办法"
AMOUNT = "每艘补助标准由5万元调整为8万元"
DEADLINE = "申请截止日期延长至2024年9月30日"


@pytest.mark.parametrize(
    ("suffix", "body", "veto"),
    [
        ("每艘补助金额是多少", f"《{TITLE}》{AMOUNT}", True),
        ("每艘补助标准是多少", f"现将{TITLE}的{AMOUNT}", True),
        ("申请截止日期是哪天", f"《{TITLE}》{DEADLINE}", True),
        ("申请截止日期是哪天", f"《{TITLE}》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》{DEADLINE}", False),
        ("每艘补助金额是多少", f"《乙市办法》{AMOUNT}", False),
        ("每艘补助金额是多少", f"依据《{TITLE}》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》规定《乙市办法》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》每艘补助标准未调整为8万元", False),
        ("每艘补助金额是多少", f"《{TITLE}》{AMOUNT}，其他要求不变", True),
        ("从什么时候开始适用", f"《{TITLE}》延期至2024年7月1日起执行。", True),
        ("申请什么时候开始", f"《{TITLE}》延期至2024年7月1日起执行。", False),
        ("哪天启用", "《乙市办法》延期至2024年7月1日起执行。", False),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_require_direct_change_of_requested_fact(suffix, body, veto, reverse):
    fact = RetrievalHit("c", "d", "本办法自2024年1月1日起执行。", TITLE, "", 1.0)
    change = RetrievalHit("n", "u", body, "调整通知", "", 1.0)
    query = f"《{TITLE}》{suffix}？"
    assert not revised_fact(query, [fact], [fact])
    assert revised_fact(query, [fact], [change, fact] if reverse else [fact, change]) is veto


@pytest.mark.parametrize(
    "when,body,expected",
    [
        ("2022-01-01", "补助标准由3万元调整为5万元。", False),
        ("2022-01-01", "补助标准调整为8万元。", False),
        ("2024-01-01", "补助标准调整为8万元的说法不属实。", False),
        ("2024-01-01", "补助标准拟调整为8万元。", False),
        ("2024-01-01", "补助标准调整为5万元。", False),
        ("2024-01-01", "第三条补助标准改为50000元。", False),
        ("2024-01-01", "第三条补助标准改为8万元。", True),
        ("2024-01-01", "申请截止日期延至2024年9月30日。", False),
        ("2024-01-01", "第三条补助标准改为另行通知。", True),
        ("2024-01-01", "第三条培训经费调整至8万元。", False),
    ],
)
def test_compare_published_facts(when, body, expected):
    fact = RetrievalHit(
        "c", "d", "每艘补助标准为5万元。", TITLE, "", 1.0, metadata={"publish_date": "2023-12-01"}
    )
    notice = RetrievalHit(
        "n", "u", f"《{TITLE}》{body}", "新通知", "", 1.0, metadata={"publish_date": when}
    )
    assert revised_fact(TITLE + "每艘补助标准是多少？", [fact], [fact, notice]) is expected


@pytest.mark.parametrize(
    "body,update",
    [
        ("补助标准5万元，培训经费8万元。", "第三条补助标准调整为8万元。"),
        (
            "申请截止日期2024年3月31日，培训于2024年9月30日举行。",
            "申请截止日期延长至2024年9月30日。",
        ),
    ],
)
def test_other_values_in_source_cannot_justify_the_old_answer(body, update):
    fact = RetrievalHit("c", "d", body, TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{TITLE}》{update}", "新通知", "", 1.0)
    assert revised_fact(
        TITLE + ("申请截止日期是哪天" if "截止" in update else "补助金额是多少"), [fact], [notice]
    )


@pytest.mark.parametrize(
    "update,expected",
    [
        ("申请截止时间，经研究决定，延长至2024年9月30日。", True),
        ("申报期限为2024年3月31日，后延长至2024年9月30日。", True),
        ("申请截止日，调整到2024年9月30日，这一消息不属实。", False),
        ("申请截止日不变，培训时间延长至2024年9月30日。", False),
        ("申请截止日期为2024年3月31日，培训延期到2024年9月30日。", False),
        ("申请截止时间，培训安排，延长至2024年9月30日。", False),
        ("申请截止日期为2024年3月31日，交付日期延长至2024年9月30日。", False),
        ("申请截止时间，交付日期，延长至2024年9月30日。", False),
        ("申请截止日期，拟延至2024年9月30日。", False),
        ("申请截止日期由3月调整至9月，补助提高的消息不属实。", True),
        ("申请截止日期，延长至2024年9月30日，其他要求不变。", True),
        ("申请截止日期，《乙市办法》延长至2024年9月30日。", False),
    ],
)
def test_deadline_scope_across_clauses(update, expected):
    fact = RetrievalHit("c", "d", "申请截止日期为2024年3月31日。", TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{TITLE}》{update}", "新通知", "", 1.0)
    assert revised_fact(TITLE + "申请截止日期是哪天", [fact], [notice]) is expected
