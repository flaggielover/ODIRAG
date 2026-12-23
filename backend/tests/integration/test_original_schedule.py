"""NEW-18. Confirming an original date is scoped to one affirmative statement."""

import asyncio
from dataclasses import asdict

import pytest

from app.llm import AnswerResult
from tests.integration.test_answer_requirements import EFFECT, A, B, replay
from tests.integration.test_chat_notice_regressions import INTRO, NEW, OLD, TITLE
from tests.integration.test_notice_event_scope import _check, _corpus
from tests.unit.test_chat_grounding import _service

KEEP = f"《{A}》仍按原定日期施行。"
CHANGE = f"《{A}》延期至{NEW}施行。"
CASES = [
    (KEEP, False),
    (KEEP[:-1] + "？", True),
    (KEEP[:-1] + "?", True),
    (KEEP + "施行日期另行通知。", True),
    (f"现对《{B}》作如下调整。" + KEEP + "该办法暂缓施行。", True),
    (f"若经批准，{KEEP}", True),
    (f"若经批准。{KEEP}", True),
    (INTRO + "该办法仍按原定日期施行。", False),
    (KEEP + CHANGE, True),
    (CHANGE + KEEP, True),
    (KEEP + "该办法暂缓施行。", True),
    (f"《{A}》不再按原定日期施行。", True),
    (f"《{A}》并非仍按原定日期施行。", True),
    (f"《{A}》经批准后仍按原定日期施行。", True),
    (f"《{A}》仍按原定日期施行的决定暂缓执行。", True),
    (f"《{A}》原定自{OLD}起施行，现延期。", True),
    (KEEP + f"{B}延期至{NEW}施行。", True),
]


@pytest.mark.parametrize("body,block", CASES)
async def test_original_schedule(app, client, auth_headers, body, block):
    result, trace, _, _ = await replay(
        app,
        client,
        auth_headers,
        "schedule",
        cases={"schedule": (_corpus(body, False), EFFECT, None)},
    )
    assert {A, TITLE} <= {h["title"] for h in trace["final_context_json"]}
    _check(result, block)


async def test_reaffirmation_is_not_a_date_or_a_global_override():
    async def answer(corpus):
        service = await _service(
            AnswerResult(answer=f"本办法自{OLD}起施行。", cited_chunk_ids=["0"]),
            documents=[
                (str(i), text, title, f"https://example.gov/{i}")
                for i, (title, text) in enumerate(corpus)
            ],
        )
        return asdict(await service.answer(EFFECT))

    original = _corpus(KEEP, False)
    ok, conflict, missing = await asyncio.gather(
        answer(original),
        answer([*original, ("延期通知", CHANGE)]),
        answer([(A, "本办法适用于本地企业。"), (TITLE, KEEP)]),
    )
    _check(ok, False)
    _check(conflict, True)
    assert missing["refusal"] and not missing["citations"] and OLD not in missing["answer"]


@pytest.mark.parametrize("title", [TITLE + "（征求意见稿）", TITLE + "（草案）", TITLE + "？"])
async def test_draft_or_question_is_not_an_affirmation(app, client, auth_headers, title):
    corpus = [(A, f"本办法自{OLD}起施行。"), (title, KEEP)]
    result, trace, _, _ = await replay(
        app, client, auth_headers, "draft", cases={"draft": (corpus, EFFECT, None)}
    )
    assert {A, title} <= {h["title"] for h in trace["final_context_json"]}
    _check(result, True)
