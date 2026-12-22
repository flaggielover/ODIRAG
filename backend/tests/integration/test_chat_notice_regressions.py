"""Round 5 replay. An unresolved conflict must never be cited as a replacement date."""

import pytest

from tests.integration.test_answer_requirements import EFFECT, A, B, replay

OLD = "2026年1月1日"
NEW = "2026年9月1日"
TITLE = "关于调整政策施行日期的通知"
INTRO = f"现对《{A}》作如下调整。"
OTHER = f"现对《{B}》作如下调整。"
ITEM = f"该办法施行日期延期至{NEW}。"
PARA = "\n\n".join(["各有关单位应当认真做好政策宣传解读和材料审核工作，确保资金使用规范。" * 6] * 4)
GAPS = (
    "各地应按有关规定做好准备工作。",
    "各地要加强政策的宣传工作。",
    "请各地制定工作方案。",
    "请按照国家有关规定执行。",
    "各地可结合实际制定实施方案。",
    "请于2026年8月底前报送工作方案。",
    "企业应遵守安全生产规定。",
    "各地要加强组织领导。",
)


async def _ask(app, client, headers, body):
    corpus = [(A, f"本办法自{OLD}起施行。"), (TITLE, body)]
    result, trace, _, _ = await replay(
        app, client, headers, "notice_r5", cases={"notice_r5": (corpus, EFFECT, None)}
    )
    context = trace["final_context_json"]
    assert {h["title"] for h in context} == {A, TITLE}
    return result, [h for h in context if h["title"] == TITLE]


def _conflict(result):
    assert result["refusal"] and "conflicting_evidence" in result["refusal_reasons"]
    assert not result["citations"] and OLD not in result["answer"]


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("split", [False, True])
async def test_neutral_insertion(app, client, auth_headers, gap, split):
    start = INTRO[:-1] + "：" if split else INTRO
    body = "\n\n".join([start, PARA, gap, "一、" + ITEM]) if split else start + gap + ITEM
    result, chunks = await _ask(app, client, auth_headers, body)
    if split:
        first = next(h for h in chunks if start in h["content"])
        last = next(h for h in chunks if ITEM in h["content"])
        assert first["metadata"]["chunk_index"] < last["metadata"]["chunk_index"]
    _conflict(result)


@pytest.mark.parametrize(
    "body",
    [
        f"《{B}》（下称乙办法）已公布。" + OTHER + GAPS[0] + ITEM,
        INTRO + GAPS[0] + f"该办法申报截止日期延期至{NEW}。",
    ],
)
async def test_original_date_required(app, client, auth_headers, body):
    result, _ = await _ask(app, client, auth_headers, body)
    assert not result["refusal"] and OLD in result["answer"] and NEW not in result["answer"]
    assert [c["title"] for c in result["citations"]] == [A]
    assert OLD in result["citations"][0]["quote"]


@pytest.mark.parametrize(
    "body",
    [
        INTRO + ITEM.replace("该办法", "晨光办法"),
        f"{OTHER[:-1]}：\n\n{PARA}\n\n{INTRO[:-1]}：\n\n{PARA}\n\n一、{ITEM}",
    ],
)
async def test_short_name_and_source_order(app, client, auth_headers, body):
    result, _ = await _ask(app, client, auth_headers, body)
    _conflict(result)


@pytest.mark.parametrize("verified", [False, True])
async def test_cross_chunk_switch_needs_an_independent_identity(
    app, client, auth_headers, verified
):
    body = f"{INTRO[:-1]}：\n\n{PARA}\n\n{OTHER[:-1]}：\n\n一、{ITEM}"
    corpus = [(A, f"本办法自{OLD}起施行。"), (TITLE, body)]
    if verified:
        corpus.append((B, "该文件已印发。"))
    result, trace, _, _ = await replay(
        app, client, auth_headers, "switch", cases={"switch": (corpus, EFFECT, None)}
    )
    assert {h["title"] for h in trace["final_context_json"]} == {title for title, _ in corpus}
    if not verified:
        _conflict(result)
    else:
        assert not result["refusal"] and OLD in result["answer"] and NEW not in result["answer"]
        assert [c["title"] for c in result["citations"]] == [A]
        assert OLD in result["citations"][0]["quote"]
