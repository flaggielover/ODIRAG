"""NEW-17. Monetary words in a policy name do not request a monetary figure."""

import asyncio

import pytest

from app.llm import AnswerResult
from tests.integration.test_answer_requirements import replay
from tests.unit.test_chat_grounding import _service

TITLE = "晨光企业补助资金管理办法"
DAY = "2026年3月1日"
LINE = f"本办法自{DAY}起施行。"
QUERY = f"《{TITLE}》何时开始施行？"
OTHER = "远山补助资金管理办法"
SECOND = "2027年4月1日"
CASES = {
    "quoted": ([(TITLE, LINE)], QUERY, [DAY]),
    "bare": ([(TITLE, LINE)], f"{TITLE}何时施行？", [DAY]),
    "label": ([(TITLE, f"施行日期为{DAY}。")], f"《{TITLE}》的施行日期是什么？", [DAY]),
    "relative": ([(TITLE, "本办法自印发之日起施行。")], QUERY, ["自印发之日起施行"]),
    "two": (
        [(TITLE, LINE), (OTHER, f"本办法自{SECOND}起施行。")],
        f"《{TITLE}》和《{OTHER}》分别何时施行？",
        [DAY, SECOND],
    ),
    "wrong_date": ([(TITLE, f"申报截止日期为{DAY}。")], QUERY, []),
    "foreign": ([(OTHER, LINE)], QUERY, []),
    "money": ([(TITLE, LINE)], f"《{TITLE}》规定的补助资金是多少？", []),
    "mixed": ([(TITLE, LINE)], f"《{TITLE}》何时施行，补助资金金额是多少？", []),
    "implicit": ([(TITLE, LINE)], f"《{TITLE}》何时施行，补助资金是多少？", []),
    "delay": ([(TITLE, LINE), ("延期通知", f"《{TITLE}》延期至{SECOND}施行。")], QUERY, []),
}


@pytest.mark.parametrize("name", CASES)
async def test_title_and_requested_field(app, client, auth_headers, name):
    result, _, docs, _ = await replay(app, client, auth_headers, name, cases=CASES)
    expected = CASES[name][2]
    assert result["refusal"] is (not expected), result["refusal_reasons"]
    assert len(result["citations"]) == len(expected)
    for doc, when in zip(docs, expected, strict=False):
        assert when in result["answer"]
        assert any(
            c["document_id"] == doc.document_id and when in c["quote"] for c in result["citations"]
        )


async def test_title_does_not_authorize_an_invented_date():
    async def run(day):
        service = await _service(
            AnswerResult(answer=LINE.replace(DAY, day), cited_chunk_ids=["0"]),
            documents=[("0", LINE, TITLE, "https://example.gov/0")],
        )
        return await service.answer(QUERY)

    good, bad = await asyncio.gather(run(DAY), run(SECOND))
    assert not good.refusal and good.answer_support_validated and DAY in good.citations[0].quote
    assert bad.refusal and not bad.citations and SECOND not in bad.answer
