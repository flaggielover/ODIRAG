"""Independent, unfiltered /chat cases. Re-index each corpus before making a request."""

from __future__ import annotations

import uuid

import pytest

from app.models import Document, Source

A = "晨光企业补贴办法"
B = "星河企业补贴办法"
C = "远山企业补贴办法"
D = "长风企业补贴办法"
EFFECT = "《晨光企业补贴办法》何时开始施行？"
AMOUNTS = [(A, "每家企业最高补贴金额为30万元。"), (B, "每家企业最高补贴金额为80万元。")]


# Each tuple of required fragments belongs to the corresponding source, in order.
# None means a full refusal is required. Empty tuples mark distractors.
X = "新能源汽车充电设施建设奖励办法"
Y = "农业现代化冷链仓储扶持规定"
CASES = {
    "bare_scope": (
        [(A, "符合下列条件的企业可以申请：本地注册，且具备法人资格。")],
        "支持对象是什么？",
        [("本地注册", "具备法人资格")],
    ),
    "other_policy": (
        [(A, f"《{B}》每家最高补贴金额为80万元。"), AMOUNTS[1]],
        f"《{A}》和《{B}》的最高补贴金额分别是多少？",
        None,
    ),
    "truncated_scope": (
        [(A, "本办法适用于当地企业。" + "企业申报资料应存档。" * 25 + "金融机构除外。")],
        f"{A}的适用范围是什么？",
        None,
    ),
    "labeled_day": ([(A, "施行日期为2026年3月1日。")], EFFECT, [("2026年3月1日",)]),
    "paired_events": (
        [(A, "本办法自2026年3月1日起施行，项目自2025年2月1日起实施。")],
        EFFECT,
        [("2026年3月1日",)],
    ),
    "two_conditions": ([(A, "本办法自2026年1月1日起施行，须经批准后方可生效。")], EFFECT, None),
    "separate": (
        [(X, "单个项目最高补贴30万元。"), (Y, "每家最高补贴80万元。")],
        f"{X}和{Y}的最高补贴金额分别是多少？",
        [("30万元",), ("80万元",)],
    ),
    "different_rates": (
        [(X, "补贴比例为35%。"), (Y, "支持比例为25%。")],
        f"《{X}》与《{Y}》的补贴比例分别是多少？",
        [("35%",), ("25%",)],
    ),
    "entities": (
        [(A, "小微企业补贴比例为30%。"), (B, "科研机构补贴比例为45%。")],
        "小微企业和科研机构的补贴比例分别是多少？",
        [("30%",), ("45%",)],
    ),
    "missing_entity": (
        [(A, "小微企业补贴比例为30%。"), (B, "科研机构暂未确定。大型企业补贴比例为45%。")],
        "小微企业和科研机构的补贴比例分别是多少？",
        None,
    ),
    "single_join": (
        [("科技与创新奖励政策", "最高补贴金额为30万元。")],
        "科技与创新奖励政策的最高补贴金额是多少？",
        [("30万元",)],
    ),
    "alt_condition": (
        [(A, "在本市注册且具有独立法人资格的机构可申报补贴，分支机构除外。")],
        f"{A}支持对象是什么？",
        [("在本市注册", "独立法人资格", "分支机构除外")],
    ),
    "mixed_missing_implicit": (AMOUNTS[:1], f"《{A}》与{B}的最高补贴金额是多少？", None),
    "different_units": (
        [(A, "最高补贴比例为50%。培训费用为30万元。"), AMOUNTS[1]],
        f"《{A}》和《{B}》最高补贴金额分别是多少？",
        None,
    ),
    "amount_plain": (AMOUNTS, f"{A}和{B}的最高补贴金额分别是多少？", [("30万元",), ("80万元",)]),
    "amount_named": (
        AMOUNTS,
        f"《{A}》《{B}》最高补贴金额分别是多少？",
        [("30万元",), ("80万元",)],
    ),
    "mixed": (AMOUNTS, f"《{A}》与{B}的最高补贴金额分别是多少？", [("30万元",), ("80万元",)]),
    "single": (AMOUNTS, f"《{B}》的最高补贴金额是多少？", [(), ("80万元",)]),
    "four": (
        [*AMOUNTS, (C, "企业补贴上限为50万元。"), (D, "企业补贴金额不超过60万元。")],
        f"对比《{A}》、《{B}》、《{C}》、《{D}》的最高补贴金额。",
        [("30万元",), ("80万元",), ("50万元",), ("60万元",)],
    ),
    "missing_document": (AMOUNTS[:1], f"《{A}》与{B}的最高补贴金额分别是多少？", None),
    "missing_value": (
        [*AMOUNTS[:1], (B, "最高补贴金额另行公布。")],
        f"《{A}》与《{B}》的最高补贴金额分别是多少？",
        None,
    ),
    "same_title": (
        [(A, "企业最高补贴金额30万元。"), (A, "企业最高补贴金额80万元。")],
        f"《{A}》最高补贴金额是多少？",
        None,
    ),
    "ratio": (
        [(A, "企业补贴比例为30%。"), (B, "企业补贴比例为45%。")],
        f"{A}、{B}的补贴比例分别是多少？",
        [("30%",), ("45%",)],
    ),
    "ratio_missing": (
        [(A, "企业补贴比例为30%。"), (B, "企业补贴金额为45万元。")],
        f"《{A}》和《{B}》补贴比例分别是多少？",
        None,
    ),
    "dates": (
        [(A, "本办法自2026年2月1日起施行。"), (B, "本办法自2026年3月1日起施行。")],
        f"《{A}》和《{B}》分别何时施行？",
        [("2月1日",), ("3月1日",)],
    ),
    "dates_missing": (
        [(A, "本办法自2026年2月1日起施行。"), (B, "申报截止日期为2026年3月1日。")],
        f"《{A}》和《{B}》分别何时施行？",
        None,
    ),
    "cap": (
        [("软件企业补助政策", "软件企业补助每家不超过200万元。")],
        "软件企业补助最高多少万元？",
        [("200万元",)],
    ),
    "conditions": (
        [(A, "符合下列条件的企业可以申请补贴：在本市注册，且具有独立法人资格。失信企业不得申请。")],
        f"{A}的支持对象是什么？",
        [("在本市注册", "独立法人资格", "失信企业不得申请")],
    ),
    "recipient": (
        [("软件企业扶持办法", "支持在本省登记注册的软件企业。")],
        "软件企业的支持对象是什么？",
        [("在本省登记注册",)],
    ),
    "excluded_only": ([(A, "失信企业不得申请本项补贴。")], f"{A}的支持对象是什么？", None),
    "exception": (
        [(A, "本办法适用于本地企业，但金融机构除外。")],
        f"《{A}》的适用范围是什么？",
        [("本地企业", "金融机构除外")],
    ),
}

for name, line, expected in [
    ("absolute", "本办法自2026年1月1日起施行。", "2026年1月1日"),
    ("execute", "自2026年1月1日起执行。", "2026年1月1日"),
    ("implement", "自2026年1月1日起实行。", "2026年1月1日"),
    ("chinese", "本办法自二〇二六年一月一日起施行。", "二〇二六年一月一日"),
    ("issue", "本办法自印发之日起施行。", "自印发之日起施行"),
    ("publication", "本办法自公布或发布之日起施行。", "自公布或发布之日起施行"),
    ("delay", "本办法自印发之日起30日后施行。", "自印发之日起30日后施行"),
    (
        "interval",
        "施行期限为2026年1月1日起至2027年12月31日止。",
        "2026年1月1日起至2027年12月31日止",
    ),
    ("paused", "本办法原定自2026年1月1日起施行，现暂缓施行。", None),
    ("negative", "本办法并非自2026年1月1日起施行。", None),
    ("postponed", "本办法自2026年1月1日起施行，后决定延期施行。", None),
    ("former", "旧办法自2026年1月1日起施行。", None),
    ("repealed", "本办法自2026年1月1日起施行，目前已废止。", None),
    ("activity", "宣传活动自2026年1月1日起实施。", None),
    ("project", "技改项目自2026年1月1日起实施。", None),
    ("filing", "申报事项自2026年1月1日起执行。", None),
    ("conditional", "经批准后，本办法自2026年1月1日起施行。", None),
    ("unknown", "本办法施行日期待定，2026年1月1日启动申报。", None),
    ("invalid", "本办法自2026年2月30日起施行。", None),
    ("conflicting", "本办法自2026年1月1日起施行。本办法自2026年2月1日起施行。", None),
    ("two_events", "项目自2025年1月1日起实施。本办法自2026年3月1日起施行。", "2026年3月1日"),
]:
    CASES[name] = ([(A, line)], EFFECT, [(expected,)] if expected else None)


async def replay(app, client, headers, name, *, cases=CASES):
    corpus, query, _expected = cases[name]
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="round2",
            name="教育局",
            domain="example.gov",
            homepage_url="https://example.gov",
        )
        docs = [
            Document(
                document_id=str(uuid.uuid4()),
                title=title,
                source=source,
                content=content,
                source_url=f"https://example.gov/{i}",
                final_status="approved",
                version=i + 1,
            )
            for i, (title, content) in enumerate(corpus)
        ]
        session.add_all(docs)
        await session.commit()
    passages = {}
    for doc in docs:
        path = f"/api/documents/{doc.id}"
        (await client.post(path + "/reindex", headers=headers)).raise_for_status()
        for chunk in (await client.get(path + "/chunks", headers=headers)).json():
            passages[chunk["chunk_id"]] = (doc.document_id, chunk["content"])
    response = await client.post("/api/chat", headers=headers, json={"query": query})
    response.raise_for_status()
    result = response.json()
    trace = (await client.get("/api/chat/traces/" + result["trace_id"], headers=headers)).json()
    assert trace["user_query"] == query
    assert trace["vector_results_json"]
    # Natural eligibility clauses need not contain any lexical query tokens.
    if name != "bare_scope":
        assert trace["bm25_results_json"]
    return result, trace, docs, passages


_DELAY = (f"关于{A}延期施行的通知", f"经研究，《{A}》延期至2026年9月1日施行。")
_DIRECT = (A, "本办法自2026年3月1日起施行。")
_REVISION = ("修订决定", f"《{A}》的施行日期变更为2026年5月1日。")
_OTHER = (f"关于{B}的通知", f"《{B}》暂缓施行。")
ROUND3 = {
    "binding": (
        [_DIRECT, _OTHER, (B, "本办法自2027年1月1日起施行。")],
        EFFECT,
        [("2026年3月1日",), (), ()],
    ),
    "notice": ([_DIRECT, _DELAY, _OTHER], EFFECT, None),
    "superseded": ([_REVISION, _DIRECT, _DELAY], EFFECT, None),
    "unrelated": (
        [
            (
                A,
                (
                    "材料不全不予受理。本办法由市科技局解释，"
                    "自2026年3月1日起施行，原《旧办法》同时废止。"
                ),
            ),
            _OTHER,
            (B, "已公布。"),
        ],
        EFFECT,
        [("2026年3月1日",), (), ()],
    ),
    "scope_tail": (
        [(A, "本办法适用于本市中小企业。" + "请妥善保管证明材料。" * 30 + "不含房地产开发企业。")],
        f"《{A}》的适用范围是什么？",
        None,
    ),
    "two_entities": (
        [(A, "小微企业补贴比例为30%。科研机构补贴比例为45%。"), (B, "科研机构补贴比例为90%。")],
        f"《{A}》中小微企业和科研机构的补贴比例分别是多少？",
        [("30%", "45%"), ()],
    ),
}


@pytest.mark.parametrize("name", [*CASES, *ROUND3])
async def test_complete_answer_contract(app, client, auth_headers, name):
    cases = CASES if name in CASES else ROUND3
    result, trace, docs, passages = await replay(app, client, auth_headers, name, cases=cases)
    if name in {"notice", "superseded"}:
        assert "conflicting_evidence" in result["refusal_reasons"]
        assert len(trace["final_context_json"]) == len(docs)
    expected = cases[name][2]
    if expected is None:
        assert result["refusal"] and result["refusal_reasons"] and not result["citations"]
        return
    assert not result["refusal"], result["refusal_reasons"]
    assert set(c["document_id"] for c in result["citations"]) == {
        d.document_id for d, fields in zip(docs, expected, strict=True) if fields
    }
    for doc, fields in zip(docs, expected, strict=True):
        for fact in fields:
            assert fact in result["answer"]
            assert any(
                c["document_id"] == doc.document_id and fact in c["quote"]
                for c in result["citations"]
            )
    for citation in result["citations"]:
        doc_id, text = passages[citation["chunk_id"]]
        assert doc_id == citation["document_id"]
        assert citation["quote"] in " ".join(text.split())
    if name in {"paired_events", "two_events"}:
        assert "2025年" not in result["answer"]


@pytest.mark.parametrize(
    ("text", "block"),
    [
        (f"《{A}》施行日期延期至2026年9月1日。", True),
        (f"现对《{A}》作如下调整，该办法施行日期延期至2026年9月1日。", True),
        (f"现对《{A}》作如下调整。该办法施行日期延期至2026年9月1日。", True),
        (f"现对《{A}》作如下调整；该办法施行日期延期至2026年9月1日。", True),
        (f"现对《{A}》作如下调整：\n一、该办法施行日期延期至2026年9月1日。", True),
        (f"现对《{B}》作如下调整。该办法施行日期延期至2026年9月1日。", False),
        (f"继续执行《{A}》。现对《{B}》作如下调整。该办法施行日期延期至2026年9月1日。", False),
        (f"现对《{A}》作如下调整。该办法申报截止日期延期至2026年9月1日。", False),
    ],
    ids=["inline", "comma", "period", "semicolon", "numbered", "foreign", "switch", "filing"],
)
async def test_boundary_notice(app, client, auth_headers, text, block):
    day = "2026年1月1日"
    notice = "关于调整政策施行日期的通知"
    corpus = [(A, f"本办法自{day}起施行。"), (notice, text)]
    if B in text:
        corpus.append((B, "已公布。"))
    result, trace, _, _ = await replay(
        app, client, auth_headers, "boundary", cases={"boundary": (corpus, EFFECT, None)}
    )
    assert {hit["title"] for hit in trace["final_context_json"]} == {t for t, _ in corpus}
    if block:
        assert result["refusal"] and not result["citations"]
        assert "conflicting_evidence" in result["refusal_reasons"]
    else:
        assert not result["refusal"] and day in result["answer"]
        assert [c["title"] for c in result["citations"]] == [A]
        assert day in result["citations"][0]["quote"]


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("owner", [A, B])
async def test_notice_with_intervening_text(app, client, auth_headers, split, owner):
    intro = f"现对《{owner}》作如下调整："
    neutral = "各有关单位应当认真做好政策宣传解读和材料审核工作，确保资金使用规范。"
    gap = "\n\n".join([neutral * 6] * 4) if split else "经研究决定，各地要加强组织领导。"
    change = "一、该办法施行日期延期至2026年9月1日。"
    title = "关于调整政策施行日期的通知"
    corpus = [(A, "本办法自2026年1月1日起施行。"), (title, "\n\n".join([intro, gap, change]))]
    if owner == B:
        corpus.append((B, "已公布。"))
    result, trace, _, _ = await replay(
        app, client, auth_headers, "gap", cases={"gap": (corpus, EFFECT, None)}
    )
    chunks = [h for h in trace["final_context_json"] if h["title"] == title]
    if split:
        first = next(h for h in chunks if intro in h["content"])
        last = next(h for h in chunks if change in h["content"])
        assert first["metadata"]["chunk_index"] < last["metadata"]["chunk_index"]
    if owner == A:
        assert result["refusal"] and not result["citations"]
        assert "conflicting_evidence" in result["refusal_reasons"]
        assert "无法" in result["answer"] and "2026年1月1日" not in result["answer"]
    else:
        assert not result["refusal"] and "2026年1月1日" in result["answer"]
        assert [c["title"] for c in result["citations"]] == [A]
