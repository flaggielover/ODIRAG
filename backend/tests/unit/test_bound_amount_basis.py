"""Affirmative field statements may have their policy named in a formal frame."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.retrieval.models import RetrievalHit

TITLE = "西河市就业培训补助办法"
NAME = f"《{TITLE}》"
ASK = NAME + "每户就业培训补助标准是多少"
LABEL = "每户就业培训补助标准"
RATE = LABEL + "为6600元"
CHANGE = LABEL + "由4200元调整为6600元"
OTHER = "《异地低保调整办法》"
GATE = EvidenceSufficiencyGate()
N = RetrievalHit("n", "n", "", "情况说明", "", 1.0, metadata={"city": "西河市", "source_id": 1})
FRAMES = [
    ("关于调整" + NAME + "的通知", ""),
    ("关于变更" + NAME + "的公告", ""),
    ("情况说明", "根据" + NAME + "有关规定，"),
    ("情况说明", "依据" + NAME + "规定，"),
]


@pytest.mark.parametrize("title,prefix", FRAMES)
@pytest.mark.parametrize("statement", [RATE, CHANGE, LABEL + "调整为5500元"])
def test_complete_authority_and_one_decision(title, prefix, statement):
    doc = replace(N, title=title, content=prefix + statement + "。")
    assert GATE.assess(ASK, [doc]).supported_chunk_ids == ("n",)


@pytest.mark.parametrize("title,prefix", FRAMES)
@pytest.mark.parametrize(
    "statement",
    [
        RATE + "的说法不属实",
        CHANGE + "的消息尚无定论",
        OTHER + RATE,
        "参照" + OTHER + "，" + RATE,
        RATE + "。以上说法不属实",
        RATE.replace("每户", "每人"),
        RATE.replace("就业培训", "危房改造"),
        "拟将" + RATE,
        "施行日期改为2025年1月1日",
        "截至2025年5月1日",
        "预算总计6000元",
        RATE + "，另行调整",
        RATE + "。" + OTHER + RATE,
    ],
)
def test_competing_subject_verdict_or_extra_facts_are_not_decisions(title, prefix, statement):
    doc = replace(N, title=title, content=prefix + statement + "。")
    assert not GATE.assess(ASK, [doc]).sufficient


@pytest.mark.parametrize(
    "head,lead",
    [
        ("关于调整" + NAME + "的通知（征求意见稿）", ""),
        ("关于调整" + OTHER + "的通知", ""),
        ("关于调整" + NAME + "及" + OTHER + "的通知", ""),
        ("情况说明", "根据" + NAME + "（试行）有关规定，"),
        ("情况说明", "依据" + OTHER + "有关规定，"),
        ("情况说明", "根据" + NAME + "等有关规定，"),
    ],
)
def test_no_implicit_authority(head, lead):
    assert not GATE.assess(ASK, [replace(N, title=head, content=lead + RATE + "。")]).sufficient


@pytest.mark.parametrize("title,prefix", FRAMES)
@pytest.mark.parametrize(
    "body",
    [
        LABEL + "由4200元为6600元",
        RATE.replace("就业培训", "危房改造"),
        RATE.replace("就业培训", "异地居民"),
        "其他政策" + RATE,
        "更新前" + RATE,
    ],
)
def test_generic_question_cannot_select_a_foreign_program(title, prefix, body):
    doc = replace(N, title=title, content=prefix + body + "。")
    assert not GATE.assess(NAME + "补助标准是多少", [doc]).sufficient
