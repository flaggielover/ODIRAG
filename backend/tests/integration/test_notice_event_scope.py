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


def _mixed_cases():
    for clause in (
        f"《{B}》废止后该办法施行日期延期至{NEW}。",
        f"该办法施行日期延期至《{B}》施行之日即{NEW}。",
        f"该办法自《{B}》施行之日起施行，即{NEW}。",
        f"该办法与《{B}》同步于{NEW}起施行。",
        f"在《{B}》施行前该办法暂缓施行。",
    ):
        yield INTRO + clause, False, True
        yield INTRO + clause, True, True
        yield "\n\n".join((INTRO[:-1] + "：", PARA, "一、" + clause)), False, True
        yield INTRO + clause.replace(f"《{B}》", B), True, True

    event = f"施行日期延期至{NEW}。"
    other = f"现对《{B}》作如下调整：申报材料增加《信用承诺书》。"
    heading = f"现将《{A}》有关事项调整如下：\n一、"
    yield heading + event, False, True
    yield f"现将《{A}》施行日期调整如下。" + event, False, True
    yield f"《{A}》调整事项：\n" + event, False, True
    yield "\n\n".join([other, PARA, heading + event]), False, True
    yield f"{other}\n\n二、《{A}》有关事项\n\n{event}", False, True
    yield f"{other}另，《{A}》作如下调整：{event}", False, True

    yield OTHER + event + f"《{A}》施行日期不变。", False, False
    yield f"经研究，决定对《{B}》作如下调整：{event}对《{A}》不作调整。", False, False
    yield heading.replace(A, B) + event, False, False
    yield "\n\n".join(
        [INTRO + "申报材料增加《信用承诺书》。", PARA, heading.replace(A, B) + event]
    ), False, False


def _heading_and_reference_cases():
    event = f"施行日期延期至{NEW}。"
    for lead in (
        f"《{B}》废止后该补贴办法",
        f"《{B}》废止后这一办法",
        f"《{B}》废止后{A}",
        f"《{B}》废止后晨光补贴办法",
        f"随着《{B}》施行该项政策",
    ):
        yield INTRO + lead + event, False, True
        yield INTRO + lead + event, True, True
        yield "\n\n".join((INTRO[:-1] + "：", PARA, "一、" + lead + event)), False, True

    section = OTHER[:-1] + "：申报材料增加《信用承诺书》。"
    for heading in (
        f"关于《{A}》：",
        f"《{A}》：",
        f"二、《{A}》\n",
        f"其中，涉及《{A}》的，",
        f"对于《{A}》，",
    ):
        yield section + heading + event, False, True
        yield "\n\n".join((section, PARA, heading + event)), False, True
        yield heading + event, False, True

    for clause in (
        f"待《{A}》施行后，该办法再行施行，具体日期为{NEW}。",
        f"自《{A}》施行之日起，该办法同步施行。",
        f"在《{A}》施行后，该办法{event}",
    ):
        yield OTHER[:-1] + "：" + clause, False, False
    yield INTRO[:-1] + f"：该办法自{OLD}起施行后，申报截止日期调整为2026年6月30日。", False, False
    yield f"现对《{A}》作如下说明：该办法与其实施细则同时施行，施行日期仍为{OLD}。", False, False
    yield f"现将《{B}》有关事项调整如下：一、{event}二、《{A}》的施行日期仍为{OLD}。", False, False

    for modifier in ("如下", "以下"):
        for gap in ("", "\n一、", f"\n\n{PARA}\n\n一、"):
            yield f"现对《{A}》作{modifier}调整：{gap}{event}", False, True
    for when in ("同时", "同日"):
        yield INTRO + f"该办法与《{B}》{when}施行，即{NEW}。", False, True
    for prep in ("自", "于"):
        yield INTRO + f"该办法{prep}《{B}》施行之日起施行，即{NEW}。", False, True


def _alias_cases():
    event = f"施行日期延期至{NEW}。"
    for name, conflict in ((A, True), (B, False)):
        intro = f"现对《{name}》（以下简称《办法》）作如下调整"
        yield intro + "：《办法》" + event, False, conflict
        yield "\n\n".join((intro + "。", PARA, "一、《办法》" + event)), False, conflict
        # A later section must not change the identity of a defined name.
        other = OTHER if conflict else INTRO
        yield intro + "。" + other + "《办法》" + event, True, conflict
        yield f"《{name}》（下称“补助细则”）已印发。" + other + "“补助细则”" + event, True, conflict
    yield f"《{A}》（以下简称《办法》）已于{OLD}起施行。" + OTHER[:-1] + "：" + event, False, False
    yield INTRO + "《办法》" + event, False, True


def _revision_object_cases():
    event = f"施行日期延期至{NEW}。"
    for name, conflict in ((A, True), (B, False)):
        for gap in ("", f"\n\n{PARA}\n\n一、"):
            for prep in ("对于", "关于", "针对", "就", "对"):
                yield f"{prep}《{name}》施行日期，现作如下调整：{gap}{event}", False, conflict
            for alias in ("办法", "补贴办法", "晨光办法"):
                heading = f"现对《{name}》（以下简称《{alias}》）作如下调整："
                yield heading + gap + f"《{alias}》" + event, False, conflict
    yield OTHER + f"于《{A}》施行之日起执行。", False, False
    yield f"对于《{A}》申报材料，现作如下调整：申报截止日期延期至{NEW}。", False, False


def _defined_object_cases():
    # NEW-15: vary the notice's owner, never the question or the old-date citation.
    for owner in (A, B):
        for gap in ("", f"\n\n{PARA}\n\n一、"):
            for definition, clause in (
                ('"补贴办法"', f"现将补贴办法的施行日期调整为{NEW}。"),
                ('"补贴办法"', f'现将"补贴办法"的施行日期调整为{NEW}。'),
                ('"补贴办法"', f"现对补贴办法的施行日期作如下调整：延期至{NEW}。"),
                ("补贴办法", f"经研究，把补贴办法施行日期推迟到{NEW}。"),
                ("补贴办法", f"补贴办法施行日期延期至{NEW}。"),
            ):
                intro = f"《{owner}》（以下简称{definition}）已印发。"
                yield intro + gap + clause, False, owner == A


def _notice_title_cases():
    for gap in ("", f"\n\n{PARA}\n\n一、"):
        for owner in (A, B):
            intro = f'《{owner}》（以下简称"补贴办法"）已印发。'
            yield intro + gap + f"现通报补贴办法施行日期调整为{NEW}。", False, owner == A
        intro = f"《{A}》（以下简称补贴办法）已印发。"
        for suffix in ("申报指引", "操作规程"):
            # A product-shaped suffix cannot establish an independent identity.
            yield intro + gap + f"现将补贴办法{suffix}的施行日期调整为{NEW}。", False, True


def _provision_cases():
    # Combine an intervening modifier and a provision with a change of owner.
    for gap in ("", f"\n\n{PARA}\n\n一、"):
        for owner in (A, B):
            intro = f'《{owner}》（以下简称"补贴办法"）已印发。'
            for change in (
                f"现将补贴办法第二十条规定的施行日期调整为{NEW}。",
                f"现对本年度印发的补贴办法有关条款的施行日期作如下调整：延期至{NEW}。",
            ):
                yield intro + gap + change, False, owner == A
            yield intro + gap + f"现将补贴办法申报指引施行日期调整为{NEW}。", False, owner == A


def _parallel_cases():
    for gap in ("", f"\n\n{PARA}\n\n一、"):
        for order in ((A, B), (B, A)):
            first, second = order
            intro = f"《{first}》《{second}》（以下分别简称“晨光办法”“星河办法”）已印发。"
            for alias, owner in zip(("晨光办法", "星河办法"), order, strict=True):
                yield intro + gap + f"现将{alias}施行日期调整为{NEW}。", False, owner == A
        ambiguous = f"《{A}》《{B}》（依次简称“新规”“新规”）已印发。"
        yield ambiguous + gap + f"现将新规施行日期调整为{NEW}。", False, True


def _linked_cases():
    for name in (A, B):
        yield f"对于《{name}》的施行日期，现调整为{NEW}。", False, name == A
        yield f"鉴于《{name}》配套系统尚未建成，其施行日期延期至{NEW}。", False, name == A
        yield f"《{name}》随本通知印发，自{NEW}起施行。", False, name == A
        yield f"《{B}》施行日期调整为{NEW}，《{name}》同步调整。", False, name == A
        intro = f"现对《{B}》作如下调整。"
        yield intro + f"鉴于《{name}》配套系统尚未建成，其施行日期延期至{NEW}。", False, name == A
        yield intro + f"《{name}》随本通知印发，自{NEW}起施行。", False, name == A
    for kind in ("办法", "细则", "规定"):
        yield f"现将《暂行管理{kind}》的施行日期调整为{NEW}。", False, True


def _reference_cases():
    for gap in ("", f"\n\n{PARA}\n\n"):
        start = f"《{B}》施行日期调整为{NEW}。" + gap
        yield start + f"《{A}》同步调整。", False, True
        yield start + f"上述调整同时适用于《{A}》。", False, True
        yield start + f"《{A}》施行日期保持不变。", False, False
        yield start + f"《{A}》申报截止时间同步调整。", False, False
        for target in (A, B):
            clause = f"《{target}》执行中存在衔接问题，施行日期延期至{NEW}。"
            yield OTHER + gap + clause, False, target == A
    for name in (A, B):
        yield f"鉴于《{name}》尚待完善，决定将其施行日期推迟至{NEW}。", False, name == A
    for kind in ("办法", "规定"):
        yield f"现将《有关{kind}》的施行日期调整为{NEW}。", False, True


def _relation_cases():
    event = f"《{B}》施行日期调整为{NEW}。"
    third = "远山科技创新促进规定"
    dependency = f"《{A}》的施行日期以《{third}》为准。"
    sync = f"《{third}》与《{B}》同步施行。"
    for gap in ("", f"\n\n{PARA}\n\n"):
        yield dependency + gap + event, False, False
        yield dependency + sync + gap + event, False, True
        yield event + gap + sync + dependency, False, True
        yield event + gap + f"《{A}》补贴金额为3000元，施行时间同步推后。", False, True
        yield event + gap + f"《{A}》仍自{OLD}起施行。", False, False
        yield event + gap + f"本次调整不涉及《{A}》。", False, False
        yield f"《{A}》不受影响。" + gap + event + dependency + sync, False, True
        yield event + gap + f"《{A}》具体安排另行研究。", False, True
    yield f"鉴于《{B}》尚待完善，经研究，其施行日期推迟至{NEW}。", False, False


CASES = [
    *_cases(),
    *_mixed_cases(),
    *_heading_and_reference_cases(),
    *_alias_cases(),
    *_revision_object_cases(),
    *_defined_object_cases(),
    *_notice_title_cases(),
    *_provision_cases(),
    *_parallel_cases(),
    *_linked_cases(),
    *_reference_cases(),
    *_relation_cases(),
]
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
        first, last = body.split(PARA)
        start = next(h for h in chunks if first.strip() in h["content"])
        end = next(h for h in chunks if last.strip().splitlines()[-1] in h["content"])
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
