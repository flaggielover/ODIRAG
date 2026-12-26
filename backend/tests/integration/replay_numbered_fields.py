"""Explicit development replay. Requires #57 fixtures, never a sealed test set.

From backend run python -m pytest -q tests/integration/replay_numbered_fields.py
on a clean temporary tree. Assertions include both answer and evidence ownership.
"""

from datetime import date
from itertools import product

import pytest

from tests.integration.test_revised_notice import (
    _DEADLINE_CHANGE,
    _NUMBER,
    _PRICE_CHANGE,
    _RENT_TITLE,
    _index_rent,
)

OTHER = "金人社〔2021〕36号"
MONEY = "每户创业场租补贴标准是多少"
END = "申请什么时候截止"
FRAMES = [
    "文件中规定的",
    "文件规定的",
    "文件第三条规定的",
    "文件的规定，",
    "文件规定，",
    "文件所规定的",
    "文件中的",
    "文件要求的",
    "文件所载的",
    "文件 第三条 规定的",
    "的规定，",
    "的规定的",
    "的规定中",
    "所规定的",
    "规定的",
    "文件第三条的规定，",
]
CONTROLS = {
    MONEY: [
        ("correct", "每户创业场租补贴标准为3600元。"),
        ("other", "每人创业场租补贴标准为3600元。"),
        ("budget", "创业场租补贴预算金额为3600元。"),
        ("other_topic", "每户交通补贴标准为3600元。"),
        ("split", "每户创业场租补贴标准另行通知。每户交通补贴标准为3600元。"),
        ("cancel", "每户创业场租补贴标准3600元已取消。"),
        ("negated", "每户创业场租补贴标准并非3600元。"),
        ("pending", "每户创业场租补贴标准拟定为3600元。"),
        ("no_amount", "每户创业场租补贴标准另行通知。"),
    ],
    END: [
        ("correct", "申请截止日期为2024年3月31日。"),
        ("other", "培训截止日期为2024年3月31日。"),
        ("split", "申请材料须提交。培训截止日期为2024年3月31日。"),
        ("start", "申请开始日期为2024年3月31日。"),
        ("update", "申请截止日期另行通知。公示日期为2024年3月31日。"),
        ("cancel", "原申请截止日期2024年3月31日已取消。"),
        ("negated", "申请截止日期并非2024年3月31日。"),
        ("pending", "申请截止日期拟定为2024年3月31日。"),
        ("no_date", "申请截止日期另行通知。"),
    ],
}


async def _seed_case(app, client, auth_headers, body, ref):
    await _index_rent(
        app,
        client,
        auth_headers,
        [
            (_RENT_TITLE, _NUMBER, date(2021, 5, 1), body),
            (
                "关于修订创业场租补贴的通知",
                None,
                date(2025, 1, 1),
                ref + _PRICE_CHANGE + "，" + _DEADLINE_CHANGE + "。",
            ),
        ],
    )


async def _check(client, headers, frame, field, answerable, *, require_both):
    query = _NUMBER + frame + field + "？"
    r = await client.post("/api/chat", headers=headers, json={"query": query})
    r.raise_for_status()
    result = r.json()
    if require_both:
        trace = await client.get("/api/chat/traces/" + result["trace_id"], headers=headers)
        trace.raise_for_status()
        for channel in ("bm25_results_json", "vector_results_json"):
            assert {h["document_id"] for h in trace.json()[channel]} == {"rent-0", "rent-1"}
    cited = {c["document_id"] for c in result["citations"]}
    answer = result["answer"]
    old = "3600元" if field == MONEY else "2024年3月31日"
    if answerable:
        return (
            not result["refusal"]
            and cited == {"rent-0"}
            and old in answer
            and "9600元" not in answer
            and "2024年9月1日" not in answer
        )
    return (
        result["refusal"]
        and not cited
        and all(t not in answer for t in ("9600元", "2024年9月1日", "3600元", "2024年3月31日"))
    )


@pytest.mark.parametrize("ref,article", product([_NUMBER, OTHER], ["", "第三条 ", "第五条 "]))
async def test_issuer_article(app, client, auth_headers, ref, article):
    await _seed_case(
        app,
        client,
        auth_headers,
        article + "每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。",
        ref,
    )
    errors = []
    for frame, field in product(FRAMES, (MONEY, END)):
        answerable = ref == OTHER and ("第三条" not in frame or article == "第三条 ")
        if not await _check(client, auth_headers, frame, field, answerable, require_both=True):
            errors.append((frame, field, answerable))
    assert not errors, errors


@pytest.mark.parametrize(
    "field,kind,body",
    [(field, kind, body) for field, rows in CONTROLS.items() for kind, body in rows],
)
async def test_source_fact(app, client, auth_headers, field, kind, body):
    await _seed_case(app, client, auth_headers, body, OTHER)
    errors = []
    for frame in ("文件中规定的", "文件所载的", ""):
        if not await _check(
            client, auth_headers, frame, field, kind == "correct", require_both=False
        ):
            errors.append((frame, field, kind))
    assert not errors, errors
