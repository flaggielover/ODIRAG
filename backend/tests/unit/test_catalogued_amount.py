"""A matching heading is not proof that a particular amount was affirmed."""

from dataclasses import replace

import pytest

from .test_orphan_amount import ASK, CHANGE, DATE, DENY, FACT, FULL, GATE, PEER, RATE, SHORT, TITLE


@pytest.mark.parametrize("heading", [TITLE, "关于印发" + FULL + "的通知"])
@pytest.mark.parametrize(
    "body",
    [
        "经研究决定，" + FULL + CHANGE + DENY,
        "经核实，" + SHORT + CHANGE + DENY,
        CHANGE + DENY,
        CHANGE + "的消息尚无定论",
        PEER + RATE,
        FULL + DATE + "。" + PEER + RATE,
        RATE.replace("每户", "每人"),
        RATE.replace("渔民转业就业", "农村培训"),
        RATE + "。" + RATE.replace("3500", "3750"),
        RATE + "。" + PEER + RATE.replace("3500", "3200"),
        DATE,
    ],
)
def test_a_named_original_must_still_support_the_requested_fact(heading, body):
    hit = replace(FACT, title=heading, content=body + "。")
    result = GATE.assess(FULL + ASK, [hit])
    assert not result.sufficient and not result.supported_chunk_ids


@pytest.mark.parametrize("heading", [TITLE, "关于印发" + FULL + "的通知"])
@pytest.mark.parametrize(
    "body",
    [
        RATE,
        CHANGE,
        RATE + "。" + DATE,
        DATE + "。" + RATE,
        FULL + CHANGE,
        "经研究决定，" + SHORT + CHANGE,
        "第三条 " + RATE,
        RATE + "，限首次申请者",
        "申请截止日期为2026年2月3日。" + RATE,
        "第三条 " + RATE + "。第六条 本办法自2024年5月6日起施行",
    ],
)
def test_heading_can_own_an_unquoted_rate_but_not_a_peer(heading, body):
    result = GATE.assess(FULL + ASK, [replace(FACT, title=heading, content=body + "。")])
    assert result.sufficient and result.supported_chunk_ids == ("a",)


@pytest.mark.parametrize("heading", [TITLE, "关于印发" + FULL + "的通知"])
@pytest.mark.parametrize(
    "actual,expected",
    [
        (RATE, True),
        (RATE.replace("3500", "2900"), True),
        (RATE.replace("渔民转业就业", "农村培训"), False),
        (RATE.replace("每户", "每人"), False),
        (RATE + DENY, False),
        (PEER + RATE, False),
    ],
)
def test_an_original_can_clarify_its_own_rate_after_denial(heading, actual, expected):
    text = CHANGE + DENY + "。实际" + actual + "。"
    result = GATE.assess(FULL + ASK, [replace(FACT, title=heading, content=text)])
    assert result.sufficient is expected
    assert result.supported_chunk_ids == (("a",) if expected else ())
