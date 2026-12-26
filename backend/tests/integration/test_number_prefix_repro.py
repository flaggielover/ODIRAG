"""Public development counterexamples for #57, not independent holdout data."""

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


@pytest.mark.parametrize("ref", [_NUMBER, "金人社〔2021〕36号"])
async def test_numbered_notice_prefix_does_not_change_authority(app, client, auth_headers, ref):
    docs = [
        (
            _RENT_TITLE,
            _NUMBER,
            date(2021, 5, 1),
            "每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。",
        ),
        (
            "关于修订创业场租补贴的通知",
            None,
            date(2025, 1, 1),
            ref + _PRICE_CHANGE + "，" + _DEADLINE_CHANGE + "。",
        ),
    ]
    await _index_rent(app, client, auth_headers, docs)
    prefixes = [
        _NUMBER,
        f"请问，{_NUMBER}",
        f"根据{_NUMBER}，",
        f"请问，文件（{_NUMBER}）",
        _NUMBER + "的规定",
    ]
    fields = [("每户创业场租补贴标准是多少", "3600元"), ("申请什么时候截止", "2024年3月31日")]
    errors = []
    for prefix, (field, expected) in product(prefixes, fields):
        query = prefix + field + "？"
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        answer = response.json()
        trace = await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        trace.raise_for_status()
        for key in ("bm25_results_json", "vector_results_json"):
            assert {h["document_id"] for h in trace.json()[key]} == {"rent-0", "rent-1"}
        cited = {c["document_id"] for c in answer["citations"]}
        if ref == _NUMBER:
            correct = (
                answer["refusal"]
                and "conflicting_evidence" in answer["refusal_reasons"]
                and not cited
                and expected not in answer["answer"]
            )
        else:
            correct = (
                not answer["refusal"]
                and cited == {"rent-0"}
                and expected in answer["answer"]
                and "9600元" not in answer["answer"]
                and "2024年9月1日" not in answer["answer"]
            )
        if not correct:
            errors.append((query, answer["refusal"], sorted(cited)))
    assert not errors, (ref, len(errors), errors)


@pytest.mark.parametrize("ref", [_NUMBER, "金人社〔2021〕36号"])
async def test_file_provision_does_not_authorize_a_different_issuer(app, client, auth_headers, ref):
    await _index_rent(
        app,
        client,
        auth_headers,
        [
            (_RENT_TITLE, _NUMBER, date(2021, 5, 1), "每户创业场租补贴标准为3600元。"),
            ("关于修订创业场租补贴的通知", None, date(2025, 1, 1), ref + _PRICE_CHANGE + "。"),
        ],
    )
    for frame in ("文件中规定的", "文件规定的", "文件第三条规定的"):
        query = _NUMBER + frame + "每户创业场租补贴标准是多少？"
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        answer = response.json()
        trace = await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        trace.raise_for_status()
        for key in ("bm25_results_json", "vector_results_json"):
            assert {h["document_id"] for h in trace.json()[key]} == {"rent-0", "rent-1"}
        if ref == _NUMBER or "第三条" in frame:
            # Neither superseded facts nor an unlocated article can support this answer.
            assert answer["refusal"] and not answer["citations"]
        else:
            assert not answer["refusal"] and "3600元" in answer["answer"]
            assert {c["document_id"] for c in answer["citations"]} == {"rent-0"}
        assert "9600元" not in answer["answer"]


@pytest.mark.parametrize("ref", [_NUMBER, "金人社〔2021〕36号"])
@pytest.mark.parametrize("article", ["", "第三条 ", "第五条 "])
async def test_provision_owner_and_location_precede_field_scoring(
    app, client, auth_headers, ref, article
):
    await _index_rent(
        app,
        client,
        auth_headers,
        [
            (
                _RENT_TITLE,
                _NUMBER,
                date(2021, 5, 1),
                article + "每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。",
            ),
            (
                "关于修订创业场租补贴的通知",
                None,
                date(2025, 1, 1),
                ref + _PRICE_CHANGE + "，" + _DEADLINE_CHANGE + "。",
            ),
        ],
    )
    frames = (
        "所规定的",
        "的规定，",
        "文件所规定的",
        "文件中规定的",
        "文件要求的",
        "文件所载的",
        "文件 第三条 规定的",
        "第三条规定的",
        "第三条的",
        "第三条中规定的",
        "的第三条规定的",
        "文件第三条的",
        "第三条所载的",
        "第三条",
        "第三条，",
        "第三条规定",
        "文件第三条规定",
        "文件的规定",
    )
    fields = [("每户创业场租补贴标准是多少", "3600元"), ("申请什么时候截止", "2024年3月31日")]
    errors = []
    for frame, (field, expected) in product(frames, fields):
        query = _NUMBER + frame + field + "？"
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        answer = response.json()
        ids = {c["document_id"] for c in answer["citations"]}
        if ref == _NUMBER or ("第三条" in frame and article != "第三条 "):
            good = answer["refusal"] and not ids and expected not in answer["answer"]
        else:
            good = not answer["refusal"] and ids == {"rent-0"} and expected in answer["answer"]
        if not good or "9600元" in answer["answer"] or "2024年9月1日" in answer["answer"]:
            errors.append((query, answer["refusal_reasons"], sorted(ids)))
    assert not errors, errors
