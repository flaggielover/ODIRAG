"""Run the same notice with indexed evidence and with a fixed original-date answer."""

from dataclasses import asdict

import pytest

from app.llm import AnswerResult
from tests.integration.test_answer_requirements import EFFECT, A, B, replay
from tests.integration.test_chat_notice_regressions import INTRO, ITEM, NEW, OLD, OTHER, PARA, TITLE
from tests.unit.test_chat_grounding import _service

BACKGROUND = (
    f"为与《{B}》自{NEW}起施行相衔接，",
    f"鉴于《{B}》已于2025年12月31日废止，",
    f"因《{B}》暂停执行，",
    f"《{B}》自2025年施行以来成效明显，为做好衔接，",
    f"在废止《{B}》的同时，",
    f"考虑到《{B}》有效期届满，",
)


def _cases():
    for clause in BACKGROUND:
        yield INTRO + clause + ITEM, False, True
        yield INTRO + clause + ITEM, True, True
        yield "\n\n".join([INTRO[:-1] + "：", PARA, clause, "一、" + ITEM]), False, True
    yield INTRO + f"鉴于《{B}》已废止，该办法原定施行日期停止执行，另行通知。", False, True
    yield (
        INTRO + f"一、对《{B}》作如下调整：施行日期延期至2026年10月1日。"
        f"二、对晨光补贴办法作如下调整：施行日期延期至{NEW}。",
        False,
        True,
    )
    # A genuine section change must still allow the original citation.
    yield OTHER + f"与《{A}》不同，" + ITEM, False, False
    yield OTHER + f"请参照《{A}》做好材料准备。" + ITEM, False, False
    yield f"现对{B}作如下调整：施行日期延期至{NEW}。", True, False
    yield INTRO + "该办法申报材料增加《信用承诺书》。" + OTHER + ITEM, True, False


CASES = list(_cases())
matrix = pytest.mark.parametrize(
    "body,with_b,conflict",
    CASES,
    ids=[f"case-{i}" for i in range(len(CASES))],
)


def _corpus(body, with_b):
    corpus = [(A, f"本办法自{OLD}起施行。"), (TITLE, body)]
    if with_b:
        corpus.append((B, "本办法自2026年3月1日起施行。"))
    return corpus


@matrix
async def test_indexed_notice(app, client, auth_headers, body, with_b, conflict):
    corpus = _corpus(body, with_b)
    result, trace, _, _ = await replay(
        app, client, auth_headers, "event", cases={"event": (corpus, EFFECT, None)}
    )
    assert {A, TITLE} <= {h["title"] for h in trace["final_context_json"]}
    if PARA in body:
        chunks = [h for h in trace["final_context_json"] if h["title"] == TITLE]
        start = next(h for h in chunks if INTRO[:-1] in h["content"])
        end = next(h for h in chunks if ITEM in h["content"])
        assert start["metadata"]["chunk_index"] < end["metadata"]["chunk_index"]
    _check(result, conflict)


@matrix
@pytest.mark.parametrize("mode", ["fixed", "extract"])
async def test_service_notice(body, with_b, conflict, mode):
    corpus = _corpus(body, with_b)
    service = await _service(
        AnswerResult(answer=corpus[0][1], cited_chunk_ids=["0"]),
        documents=[
            (str(i), text, title, f"https://example.gov/{i}")
            for i, (title, text) in enumerate(corpus)
        ],
    )
    if mode == "extract":
        service.orchestrator = None
    _check(asdict(await service.answer(EFFECT)), conflict)


def _check(result, conflict):
    if conflict:
        assert result["refusal"] and "conflicting_evidence" in result["refusal_reasons"]
        assert not result["citations"] and OLD not in result["answer"]
    else:
        assert not result["refusal"] and OLD in result["answer"] and NEW not in result["answer"]
        assert [c["title"] for c in result["citations"]] == [A]
        assert OLD in result["citations"][0]["quote"]
