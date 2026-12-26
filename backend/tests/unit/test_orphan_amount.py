"""Named amount questions require affirmative evidence from the requested subject."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import provision_evidence
from app.retrieval.models import RetrievalHit

CITY = "河滨市"
LOCAL = "渔民转业就业补助办法"
TITLE = CITY + LOCAL
SHORT = f"《{LOCAL}》"
FULL = f"《{TITLE}》"
PEER = "《失业人员就业帮扶办法》"
CHANGE = "每户渔民转业就业补助标准由2400元调整为3500元"
RATE = "每户渔民转业就业补助标准为3500元"
DENY = "的消息不属实"
DATE = "实施日期推迟至2026年5月2日"
ASK = "每户渔民转业就业补助标准是多少"
NOTE = RetrievalHit("n", "n", "", "情况说明", "", 1.0, metadata={"city": CITY, "source_id": 1})
FACT = replace(NOTE, document_id="a", chunk_id="a", title=TITLE, content=RATE + "。")
GATE = EvidenceSufficiencyGate()


@pytest.mark.parametrize("prefix", [FULL, "2024年以前发布的" + FULL, SHORT])
@pytest.mark.parametrize(
    "body",
    [
        FULL + DATE,
        "经审议决定，" + SHORT + CHANGE + DENY,
        SHORT + CHANGE + DENY + "。" + FULL + DATE,
        FULL + DATE + DENY + "；" + FULL + CHANGE + DENY,
        FULL + DATE + "。本办法" + CHANGE + DENY,
        SHORT + CHANGE + "；以上说法不属实",
        SHORT + DATE + "。拟将" + SHORT + CHANGE,
        SHORT + DATE + "。本规定" + CHANGE,
        SHORT + DATE + "。" + PEER + CHANGE,
        PEER + RATE,
        FULL + DATE + "。" + PEER + DATE + "。本办法" + RATE,
        PEER + CHANGE + "；" + FULL + CHANGE + DENY,
        SHORT + "（2023年修订版）" + CHANGE,
        FULL + CHANGE.replace("每户", "每人"),
        FULL + CHANGE.replace("渔民转业就业", "家政培训"),
        SHORT + CHANGE + "的消息尚无定论",
        SHORT + CHANGE + "的说法并非不属实",
        SHORT + CHANGE + "的建议未获批准",
        FULL + CHANGE + "。" + PEER + RATE,
    ],
)
def test_orphan_notice_requires_supported_amount(prefix, body):
    note = replace(NOTE, content=body + "。")
    decision = GATE.assess(prefix + ASK, [note])
    assert not decision.sufficient and not decision.supported_chunk_ids


@pytest.mark.parametrize("prefix", [FULL, "2025年之前发布的" + FULL, SHORT])
@pytest.mark.parametrize(
    "body",
    [
        FULL + CHANGE,
        SHORT + RATE,
        SHORT + CHANGE + "的消息属实",
        "经审议决定，" + SHORT + CHANGE,
        SHORT + DATE + DENY + "；" + SHORT + CHANGE,
        SHORT + RATE + "。本办法" + DATE + DENY,
        PEER + DATE + "；" + FULL + CHANGE,
        SHORT + DATE + DENY + "。本办法" + CHANGE,
        SHORT + CHANGE + DENY + "。实际" + RATE.replace("3500", "3900"),
    ],
)
def test_authorized_positive_notice_is_preserved(prefix, body):
    note = replace(NOTE, content=body + "。")
    result = GATE.assess(prefix + ASK, [note])
    assert result.sufficient and result.supported_chunk_ids == ("n",)


@pytest.mark.parametrize(
    "title,text",
    [
        ("外埠市" + LOCAL, RATE),
        ("情况说明", SHORT + RATE),
        ("情况说明", FULL + CHANGE),
        (TITLE, RATE),
    ],
)
def test_inconsistent_city_never_borrows_the_target_label(title, text):
    doc = replace(
        NOTE, title=title, content=text + "。", metadata={"city": "外埠市", "source_id": 1}
    )
    assert not GATE.assess(FULL + ASK, [doc]).sufficient


@pytest.mark.parametrize("title", [TITLE, "外埠市" + LOCAL])
@pytest.mark.parametrize("reverse", [False, True])
def test_no_new_owner_selected_among_competing_copies(title, reverse):
    peer = replace(
        NOTE, title=title, content=RATE.replace("3500", "8000") + "。", metadata={"city": title[:3]}
    )
    docs = [peer, FACT] if reverse else [FACT, peer]
    assert not GATE.assess(SHORT + ASK, docs).sufficient


@pytest.mark.parametrize("form", ["有哪些", "调整前每户补助标准是多少", "本办法适用于哪些企业"])
def test_noncurrent_or_nonamount_queries_are_unchanged(form):
    hit = replace(NOTE, content=FULL + CHANGE + "。")
    assert tuple(provision_evidence(FULL + form, [hit])) == (hit,)


@pytest.mark.parametrize(
    "heading", ["关于印发" + FULL + "的通知", CITY + "人民政府关于印发" + SHORT + "的通知"]
)
def test_issuing_wrapper_preserves_independently_stated_amount(heading):
    decision = GATE.assess(FULL + ASK, [replace(FACT, title=heading)])
    assert decision.sufficient and decision.supported_chunk_ids == ("a",)


@pytest.mark.parametrize(
    "amount",
    [
        SHORT + RATE + "。该说法不属实",
        SHORT + RATE + "。这一消息系谣言",
        SHORT + RATE + "，" + CHANGE.replace("每户", "每亩"),
        SHORT + RATE + "。" + SHORT + RATE.replace("3500", "3900"),
        SHORT + RATE + "，" + RATE.replace("3500", "3900"),
        SHORT + RATE.replace("3500", "35 00"),
        FULL + "（试行）" + RATE,
        SHORT + DATE + "。本规定" + RATE,
        SHORT + DATE + "；" + PEER + RATE,
    ],
)
def test_multiple_incompatible_amounts_or_final_verdict_cannot_ride_on_a_valid_sentence(amount):
    assert not GATE.assess(FULL + ASK, [replace(NOTE, content=amount + "。")]).sufficient


@pytest.mark.parametrize("change", [FULL + RATE, FULL + CHANGE])
def test_extra_chunks_cannot_hide_independently_named_competing_sources(change):
    original = replace(FACT, content=RATE.replace("3500", "4100") + "。")
    notice = replace(NOTE, content=change + "。")
    for pool in ([original, notice], [notice, original]):
        assert not provision_evidence(FULL + ASK, pool)
