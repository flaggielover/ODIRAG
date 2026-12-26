"""Directly revised facts must not survive as unqualified answers (NEW-24/25)."""

from datetime import date
from itertools import product

import pytest

from app.models import Document, Source

TITLE = "甲市老旧渔船更新补助办法"


@pytest.mark.parametrize(
    "kind,original,update,old,queries",
    [
        (
            "execution",
            "本办法自2024年1月1日起执行。",
            "延期至2024年7月1日起执行。",
            "2024年1月1日",
            ["从什么时候开始适用", "哪天启用", "什么时候开始", "现在开始执行了吗"],
        ),
        (
            "amount",
            "每艘补助标准为5万元。",
            "每艘补助标准由5万元调整为8万元。",
            "5万元",
            ["每艘补助标准是多少", "每艘补助金额是多少"],
        ),
        (
            "deadline",
            "申请截止日期为2024年3月31日。",
            "申请截止日期延长至2024年9月30日。",
            "2024年3月31日",
            ["申请截止日期是哪天", "申请什么时候截止"],
        ),
    ],
)
async def test_later_notice_vetoes_old_fact(
    kind, original, update, old, queries, app, client, auth_headers
):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="notices",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (name, when, body) in enumerate(
            [
                (TITLE, date(2023, 12, 1), original),
                ("关于调整有关工作的通知", date(2024, 3, 1), f"《{TITLE}》{update}"),
            ]
        ):
            doc = Document(
                document_id=f"record-{i}",
                title=name,
                source=source,
                content=body,
                source_url=f"https://example.gov/{i}",
                publish_date=when,
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
    stale = []
    for name, suffix in product((TITLE, TITLE[2:]), queries):
        q = name + suffix + "？"
        r = await client.post("/api/chat", headers=auth_headers, json={"query": q})
        r.raise_for_status()
        a = r.json()
        tr = (await client.get("/api/chat/traces/" + a["trace_id"], headers=auth_headers)).json()
        docs = [
            [v["document_id"] for v in tr[c]] for c in ("bm25_results_json", "vector_results_json")
        ]
        assert all(set(z) == {"record-0", "record-1"} for z in docs)
        if not (
            a["refusal"]
            and not a["citations"]
            and old not in a["answer"]
            and "conflicting_evidence" in a["refusal_reasons"]
        ):
            stale.append((suffix, a["answer"]))
    assert not stale, (kind, stale)


@pytest.mark.parametrize(
    "change",
    [
        "第三条规定的补助标准由5万元调整为8万元。",
        "第三条中的“5万元”修改为“8万元”。",
        "第三条修改为：“每艘补助标准为8万元。”",
        "规定的补助标准提高到每艘8万元。",
        "的补助标准由每艘5万元提高至8万元。",
        "作如下修改：每艘补助标准改为8万元。",
        "每艘补助标准现为8万元。",
        "的补助标准上调为人民币8万元。",
        "第三条所列的每艘补助由5万元改为8万元。",
        "的补助标准经研究确定为8万元。",
    ],
)
async def test_amount_evidence_diff(app, client, auth_headers, change):
    await test_later_notice_vetoes_old_fact(
        "amount",
        "每艘补助标准为5万元。",
        change,
        "5万元",
        ["每艘补助标准是多少", "每艘补助金额是多少", "每艘补助标准为多少元"],
        app,
        client,
        auth_headers,
    )


@pytest.mark.parametrize(
    "change",
    [
        "第五条规定的申请截止日期延至2024年9月30日。",
        "的申请受理时间延长至2024年9月30日。",
        "申请期限调整到2024年9月30日。",
        "第五条改为：受理申请至2024年9月30日止。",
        "规定的申报期限延后至2024年9月30日。",
        "的申请截止日期为2024年9月30日。",
        "申请截止时间现为2024年9月30日。",
        "规定的申请截止日期，现延长至2024年9月30日。",
        "第五条申报期限，由2024年3月31日延至2024年9月30日。",
        "申请截止时间，经研究决定，调整为2024年9月30日。",
    ],
)
async def test_deadline_evidence_diff(app, client, auth_headers, change):
    await test_later_notice_vetoes_old_fact(
        "deadline",
        "申请截止日期为2024年3月31日。",
        change,
        "2024年3月31日",
        ["申请截止日期是哪天", "申请什么时候截止"],
        app,
        client,
        auth_headers,
    )


async def test_execution_evidence_diff(app, client, auth_headers):
    await test_later_notice_vetoes_old_fact(
        "execution",
        "本办法自2024年1月1日起执行。",
        "延期至2024年7月1日起执行。",
        "2024年1月1日",
        [
            "到底哪天开始适用",
            "是哪天开始适用的",
            "开始适用的日期是哪天",
            "（2024年之前发布的）哪天开始适用",
            "何时开始适用",
            "现在开始执行了吗",
            "什么时候开始",
            "什么时候启用",
            "什么时候开始执行",
            "从哪天起实行",
            "到底哪天启用",
            "何时执行",
        ],
        app,
        client,
        auth_headers,
    )


@pytest.mark.parametrize(
    "issued,update",
    [
        (date(2022, 1, 1), "的补助标准由3万元调整为5万元。"),
        (date(2024, 2, 1), "的补助标准调整为8万元的说法不属实。"),
        (date(2024, 2, 1), "的补助标准拟调整为8万元。"),
        (date(2024, 2, 1), "第三条补助标准调整至8万元，该说法不属实。"),
        (date(2024, 2, 1), "的补助标准提高到8万元，系谣言。"),
        (date(2024, 2, 1), "的申请截止日期延长至2024年9月30日。"),
    ],
)
async def test_non_conflicting_notification_keeps_supported_answer(
    app, client, auth_headers, issued, update
):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="native",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (name, when, content) in enumerate(
            [
                (TITLE, date(2023, 12, 1), "每艘补助标准为5万元。"),
                ("调整通知", issued, f"《{TITLE}》{update}"),
            ]
        ):
            doc = Document(
                document_id=f"doc-{i}",
                title=name,
                publish_date=when,
                source=source,
                content=content,
                source_url=f"https://example.gov/{i}",
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
    response = await client.post(
        "/api/chat", headers=auth_headers, json={"query": TITLE + "每艘补助标准是多少？"}
    )
    response.raise_for_status()
    answer = response.json()
    assert not answer["refusal"] and "5万元" in answer["answer"]
    assert any("5万元" in cite["quote"] for cite in answer["citations"])


_AMENDMENT = f"关于修改《{TITLE}》的决定"
_EXTENSION = f"关于延长《{TITLE}》申请期限的通知"
_A = "每艘补助标准由5万元调整为8万元"
_D = "申请截止日期延长至2024年9月30日"
_R = f"《{TITLE}》"
_ORIGINAL = (
    "第三条 每艘补助标准为5万元。\n\n第五条 申请截止日期为2024年3月31日。"
    "\n\n第十条 本办法自2024年1月1日起执行。"
)
_QUESTIONS = {
    "5万元": ["每艘补助标准是多少", "每艘补助金额是多少"],
    "2024年3月31日": ["申请截止日期是哪天", "申请什么时候截止"],
    "2024年1月1日": ["什么时候开始适用", "现在开始执行了吗"],
}


@pytest.mark.parametrize(
    "title,change,old,veto",
    [
        ("调整通知", f"根据各县建议，{_R}{_A}。", "5万元", True),
        ("调整通知", f"经征求意见，决定将{_R}{_A}。", "5万元", True),
        ("调整通知", f"{_R}{_A}（其他条款不变）。", "5万元", True),
        ("调整通知", f"{_R}{_A}且申请条件不变。", "5万元", True),
        ("调整通知", f"{_R}已经修改。每艘补助标准调整为8万元。", "5万元", True),
        ("调整通知", f"对{_R}修改如下：\n第三条修改为：“每艘补助标准为8万元。”", "5万元", True),
        ("调整通知", f"按照{_R}修订情况，每艘补助标准现为8万元。", "5万元", True),
        (_AMENDMENT, "将第三条修改为：“每艘补助标准为8万元。”", "5万元", True),
        (_AMENDMENT, "将第三条中的“5万元”修改为“8万元”。", "5万元", True),
        ("调整通知", f"根据群众建议，{_R}{_D}。", "2024年3月31日", True),
        ("调整通知", f"{_R}{_D}（其他要求不变）。", "2024年3月31日", True),
        (_EXTENSION, f"{_D}。", "2024年3月31日", True),
        (_AMENDMENT, "将第五条中的“2024年3月31日”修改为“2024年9月30日”。", "2024年3月31日", True),
        ("调整通知", f"{_R}延期至2024年7月1日起执行。", "2024年1月1日", True),
        *[
            ("情况说明", f"{_R}{body}。", "5万元", False)
            for body in (
                "每艘补助标准仍为5万元",
                "每艘补助5万元，请尽快拨付",
                "实施以来，累计发放补助300万元",
                "2024年度预算为2000万元",
                "首批补助资金1200万元已经下达",
                "宣传资料印制费用为2万元",
                "补助标准调整为8万元的消息系误传",
                "补助标准是否提高到8万元，目前没有定论",
                "补助标准为50000元，另有培训经费8万元",
                "第三条补助标准不变，其他费用调整为8万元",
            )
        ],
        *[
            ("情况说明", f"{_R}{body}为2024年9月30日。", "2024年3月31日", False)
            for body in (
                "申请材料下载日期",
                "申请政策说明会日期",
                "首批申请审核完毕日期",
                "培训截止日期",
                "申请开始日期",
            )
        ],
        # Public cross-field controls and continuations after a change in polarity.
        ("情况说明", f"《乙市办法》不变，{_R}每艘补助标准提高至8万元。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准原为5万元，现调整为8万元。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准原为5万元，现为8万元。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准不变的说法不属实，现调整为8万元。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准由5万元提高至8万元并保持其他条款不变。", "5万元", True),
        ("情况说明", f"{_R}其他条款不变，仅将每艘补助标准由5万元改为8万元。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准由5万元提高至8万元，申请期限不变。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准修改如下：每艘8万元。", "5万元", True),
        (
            "情况说明",
            f"{_R}每艘补助标准由5万元提高至8万元，另将《乙市办法》每艘补助标准降低至5万元。",
            "5万元",
            True,
        ),
        ("情况说明", f"{_R}每艘补助标准现为8万元，原为5万元。", "5万元", True),
        ("情况说明", f"决定将{_R}的每艘补助标准提高到8万元（原为5万元）。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准调整为8万元，原5万元标准不再执行。", "5万元", True),
        ("情况说明", f"{_R}每艘补助标准原为5万元；现提高至8万元。", "5万元", True),
        ("情况说明", f"关于{_R}，现将每艘补助标准由5万元提高至8万元。", "5万元", True),
        ("情况说明", f"{_R}原规定每艘补助5万元。现调整为每艘8万元。", "5万元", True),
        ("情况说明", f"{_R}补助标准由原来的每艘5万元统一调整到8万元。", "5万元", True),
        (
            "情况说明",
            f"{_R}申请截止日期原为2024年3月31日，现为2024年9月30日。",
            "2024年3月31日",
            True,
        ),
        (
            "情况说明",
            f"{_R}申请截止日期保持不变的传闻不实，现延期至2024年9月30日。",
            "2024年3月31日",
            True,
        ),
        (
            "情况说明",
            f"{_R}申请截止日期延长至2024年9月30日并保持其他要求不变。",
            "2024年3月31日",
            True,
        ),
        (
            "情况说明",
            f"{_R}申请期限由原定的2024年3月31日延至2024年9月30日。",
            "2024年3月31日",
            True,
        ),
        (
            "情况说明",
            f"{_R}原申请截止日期为2024年3月31日；现延至2024年9月30日。",
            "2024年3月31日",
            True,
        ),
        ("情况说明", f"{_R}每艘补助标准原拟由5万元调整为8万元，决定不再调整。", "5万元", False),
        ("情况说明", f"关于{_R}补助标准提高至8万元一事，纯属误传。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准提高至8万元的建议未获通过。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准不调整，仍为5万元。", "5万元", False),
        ("情况说明", f"{_R}规定每艘补助标准5万元，培训补助标准提高至8万元。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准5万元，另将船员培训补助标准提高到8万元。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准5万元。《乙市办法》每艘补助标准8万元。", "5万元", False),
        (
            "情况说明",
            f"{_R}每艘补助标准维持5万元。另将《乙市办法》调整为每艘8万元。",
            "5万元",
            False,
        ),
        ("情况说明", f"{_R}每艘补助金额5万元，年度补助总额调整至200万元。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准由3万元调整为5万元。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准仍为5万元，申报时间调整至2024年9月30日。", "5万元", False),
        ("情况说明", f"{_R}首批已发放补助80万元。", "5万元", False),
        ("情况说明", f"{_R}2024年度共发放补助200万元。", "5万元", False),
        ("情况说明", f"{_R}每艘补助标准将调整为8万元，以上说法不实。", "5万元", False),
        (
            "情况说明",
            f"{_R}申请截止日仍为2024年3月31日，验收截止日期延至2024年9月30日。",
            "2024年3月31日",
            False,
        ),
        (
            "情况说明",
            f"{_R}申请截止时间不变，项目施工截止日期调整到2024年9月30日。",
            "2024年3月31日",
            False,
        ),
        ("情况说明", f"{_R}项目完成截止时间为2024年9月30日。", "2024年3月31日", False),
        ("情况说明", f"{_R}截至2024年9月30日，已受理申请30项。", "2024年3月31日", False),
        ("情况说明", f"{_R}申请延长至2024年9月30日的申请未获批准。", "2024年3月31日", False),
    ],
)
async def test_multi_field_amendments(app, client, auth_headers, title, change, old, veto):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="multi-field",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (name, content) in enumerate([(TITLE, _ORIGINAL), (title, change)]):
            doc = Document(
                document_id=f"field-{i}",
                title=name,
                publish_date=date(2023 + i, 3, 1),
                source=source,
                content=content,
                source_url=f"https://example.gov/{i}",
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
    for suffix in _QUESTIONS[old]:
        response = await client.post(
            "/api/chat", headers=auth_headers, json={"query": TITLE + suffix + "？"}
        )
        response.raise_for_status()
        a = response.json()
        trace = (await client.get("/api/chat/traces/" + a["trace_id"], headers=auth_headers)).json()
        for channel in ("bm25_results_json", "vector_results_json"):
            assert {hit["document_id"] for hit in trace[channel]} == {"field-0", "field-1"}
        assert a["refusal"] is veto, (suffix, a["answer"], a["refusal_reasons"])
        if veto:
            assert not a["citations"] and old not in a["answer"]
            assert "conflicting_evidence" in a["refusal_reasons"]
        else:
            assert old in a["answer"]
            assert any(old in cite["quote"] for cite in a["citations"])


_DATE_TITLE = "南桥市渔港更新补助办法"
_NAME = f"《{_DATE_TITLE}》"
_OLD, _NEW = "2024年1月1日", "2024年7月1日"
_REPLACE = f"{_NAME}第十条中的“{_OLD}”更正为“{_NEW}”。"
_DENY = f"{_NAME}施行日期调整为{_NEW}的说法不属实。"
_IMPLICIT = ("从什么时候开始适用", "哪天启用", "现在开始执行了吗")
_ALL_DATES = ("何时实施", "什么时候生效", "施行日期是哪天", *_IMPLICIT)


@pytest.mark.parametrize(
    "event,notices,veto,questions",
    [
        ("施行", [_REPLACE], True, _ALL_DATES),
        ("实施", [_REPLACE, f"{_NAME}申请截止日期延期至2024年9月1日。"], True, _ALL_DATES),
        ("执行", [_REPLACE, _DENY], True, _ALL_DATES),
        ("生效", [_DENY, _REPLACE], True, _ALL_DATES),
        ("施行", [_REPLACE.replace("第十条", "第九条")], False, _ALL_DATES),
        ("施行", [_REPLACE.replace(_OLD, "2024年2月1日")], False, _ALL_DATES),
        ("实施", [f"{_NAME}第十条申请截止日期由{_OLD}更正为{_NEW}。"], False, _ALL_DATES),
        ("生效", [f"{_NAME}支持的建设项目延期至{_NEW}开工。"], False, _ALL_DATES),
        ("执行", [_REPLACE.replace(_DATE_TITLE, "东岛市渔港更新补助办法")], False, _ALL_DATES),
        # The pre-existing explicit timing gate runs before the additional veto.
        # Its historical refusals for denials are tracked in NEW_24_25_REVISION_GATE.
        ("施行", [_DENY], False, _IMPLICIT),
        ("实施", [f"{_NAME}实施日期将延期至{_NEW}，以上消息系误传。"], False, _IMPLICIT),
        ("生效", [f"关于将{_NAME}生效日期调整为{_NEW}的申请未获批准。"], False, _IMPLICIT),
        ("施行", [f"决定不调整{_NAME}施行日期。"], False, _IMPLICIT),
    ],
)
async def test_date_substitution_and_controls(
    event, notices, veto, questions, app, client, auth_headers
):
    docs = [(_DATE_TITLE, f"第十条 本办法自{_OLD}起{event}。")]
    docs.extend((f"情况说明（{i}）", body) for i, body in enumerate(notices))
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="dates",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (title, body) in enumerate(docs):
            doc = Document(
                document_id=f"date-{i}",
                title=title,
                source=source,
                content=body,
                source_url=f"https://example.gov/{i}",
                publish_date=date(2023, 12, 1) if not i else date(2024, i, 2),
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
    for suffix in questions:
        response = await client.post(
            "/api/chat", headers=auth_headers, json={"query": _DATE_TITLE + suffix + "？"}
        )
        response.raise_for_status()
        answer = response.json()
        trace = (
            await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        ).json()
        for key in ("bm25_results_json", "vector_results_json"):
            assert {hit["document_id"] for hit in trace[key]} == {
                f"date-{i}" for i in range(len(docs))
            }
        assert answer["refusal"] is veto, (suffix, answer)
        if veto:
            assert "conflicting_evidence" in answer["refusal_reasons"]
            assert (
                not answer["citations"]
                and _OLD not in answer["answer"]
                and _NEW not in answer["answer"]
            )
        else:
            assert _OLD in answer["answer"]
            assert any(_OLD in cite["quote"] for cite in answer["citations"])


_RENT_TITLE = "云岚市创业场租补贴办法"
_NUMBER = "云人社〔2021〕36号"
_PRICE_CHANGE = "每户创业场租补贴标准由3600元调整为9600元"
_DEADLINE_CHANGE = "申请截止日期由2024年3月31日调整为2024年9月1日"


@pytest.mark.parametrize("issued", [date(2025, 1, 1), None])
@pytest.mark.parametrize(
    "body,amount,deadline",
    [
        (f"{_NUMBER}{_PRICE_CHANGE}。", True, False),
        (f"（云人社【２０２１】３６号）{_DEADLINE_CHANGE}。", False, True),
        (f"{_NUMBER}{_PRICE_CHANGE}，{_DEADLINE_CHANGE}。", True, True),
        (f"现将{_NUMBER}第三条中“3600元”修改为“9600元”。", True, False),
        (f"金人社〔2021〕36号{_PRICE_CHANGE}。", False, False),
        (f"依据{_NUMBER}，金梧市{_PRICE_CHANGE}。", False, False),
        (f"{_NUMBER}{_DEADLINE_CHANGE}的说法不属实。", False, False),
        (f"{_NUMBER}{_PRICE_CHANGE}，金人社〔2021〕36号{_DEADLINE_CHANGE}。", True, False),
    ],
)
async def test_number_only_notice_is_veto_evidence_only(
    body, amount, deadline, issued, app, client, auth_headers
):
    original = "第三条 每户创业场租补贴标准为3600元。\n\n第五条 申请截止日期为2024年3月31日。"
    docs = [
        (_RENT_TITLE, _NUMBER, date(2021, 5, 1), original),
        ("关于修订创业场租补贴的通知", None, issued, body),
    ]
    await _index_rent(app, client, auth_headers, docs)
    for question, old, veto in [
        ("每户创业场租补贴标准是多少", "3600元", amount),
        ("申请截止日期是哪天", "2024年3月31日", deadline),
    ]:
        response = await client.post(
            "/api/chat", headers=auth_headers, json={"query": _RENT_TITLE + question + "？"}
        )
        response.raise_for_status()
        answer = response.json()
        trace = (
            await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        ).json()
        for key in ("bm25_results_json", "vector_results_json"):
            assert {hit["document_id"] for hit in trace[key]} == {"rent-0", "rent-1"}
        assert answer["refusal"] is veto, (question, answer)
        if veto:
            assert "conflicting_evidence" in answer["refusal_reasons"]
            assert not answer["citations"] and old not in answer["answer"]
        else:
            assert old in answer["answer"]
            assert {cite["document_id"] for cite in answer["citations"]} == {"rent-0"}


@pytest.mark.parametrize("reference", [_NUMBER, f"《{_RENT_TITLE}》", "金人社〔2021〕36号"])
@pytest.mark.parametrize(
    "heading",
    [
        _RENT_TITLE,
        f"《{_RENT_TITLE}》（{_NUMBER}）",
        f"{_RENT_TITLE}（{_NUMBER}）",
        f"{_NUMBER} 《{_RENT_TITLE}》",
    ],
)
async def test_amendment_survives_display_and_number_lookup(
    app, client, auth_headers, reference, heading
):
    original = "每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。"
    docs = [
        (heading, _NUMBER, date(2021, 5, 1), original),
        (
            "关于修订创业场租补贴的通知",
            None,
            date(2025, 1, 1),
            reference + _PRICE_CHANGE + "，" + _DEADLINE_CHANGE + "。",
        ),
    ]
    await _index_rent(app, client, auth_headers, docs)
    for name, field, old in [
        (_RENT_TITLE, "每户创业场租补贴标准是多少", "3600元"),
        (_NUMBER, "每户创业场租补贴标准是多少", "3600元"),
        (f"《{_RENT_TITLE}》（{_NUMBER}）", "每户创业场租补贴标准是多少", "3600元"),
        (f"文件（{_NUMBER}）", "申请什么时候截止", "2024年3月31日"),
    ]:
        response = await client.post(
            "/api/chat", headers=auth_headers, json={"query": name + field + "？"}
        )
        response.raise_for_status()
        answer = response.json()
        tr = (
            await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        ).json()
        for key in ("bm25_results_json", "vector_results_json"):
            assert {item["document_id"] for item in tr[key]} == {"rent-0", "rent-1"}
        if reference.startswith("金"):
            assert not answer["refusal"] and old in answer["answer"]
            assert {cite["document_id"] for cite in answer["citations"]} == {"rent-0"}
        else:
            assert answer["refusal"] and "conflicting_evidence" in answer["refusal_reasons"]
            assert not answer["citations"] and old not in answer["answer"]


async def _index_rent(app, client, auth_headers, docs):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="rent",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (title, number, published, content) in enumerate(docs):
            doc = Document(
                document_id=f"rent-{i}",
                source=source,
                title=title,
                document_number=number,
                publish_date=published,
                content=content,
                source_url=f"https://example.gov/{i}",
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
