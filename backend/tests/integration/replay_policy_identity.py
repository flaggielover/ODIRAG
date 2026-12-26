"""Explicit offline replay on the joint tree only. No release decision."""

from dataclasses import replace
from datetime import date
from itertools import product

import pytest

from app.models import Document, Source
from app.rag.evidence import EvidenceSufficiencyGate
from app.retrieval import RetrievalHit

from .qualified_policy_probe import qualified

TITLE = "云岚市创业场租补贴办法"
NUMBER = "云人社〔2021〕36号"
FOREIGN = "金人社〔2021〕36号"
HEADINGS = {
    "plain": TITLE,
    "quoted": f"《{TITLE}》（{NUMBER}）",
    "suffix": f"{TITLE}（{NUMBER}）",
    "prefix": f"{NUMBER} 《{TITLE}》",
    "mismatch": f"《{TITLE}》（{FOREIGN}）",
}
FIELDS = {
    "amount": (
        "每户创业场租补贴标准为3600元。",
        "每户创业场租补贴标准由3600元调整为9600元。",
        "每户创业场租补贴标准是多少？",
    ),
    "limit": (
        "申请截止日期为2024年3月31日。",
        "申请截止日期延长至2024年9月30日。",
        "申请什么时候截止？",
    ),
    "start": ("本办法自2024年6月1日起施行。", "施行日期推迟至2026年1月1日。", "何时施行？"),
}
REFERENCES = {"title": f"《{TITLE}》", "number": NUMBER, "foreign": FOREIGN, "none": ""}


async def _index(app, client, auth_headers, heading, field, reference):
    original, amendment, _ = FIELDS[field]
    rows = [("a", HEADINGS[heading], NUMBER, date(2021, 5, 1), "云岚市", original)]
    if reference != "none":
        rows.append(
            (
                "n",
                "关于修订创业场租补贴的通知",
                None,
                date(2025, 5, 1),
                None,
                REFERENCES[reference] + amendment,
            )
        )
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="p", name="政务", domain="example.gov", homepage_url="https://example.gov"
        )
        for key, title, number, when, city, body in rows:
            doc = Document(
                document_id=key,
                title=title,
                document_number=number,
                publish_date=when,
                city=city,
                content=body,
                source=source,
                source_url="https://example.gov/" + key,
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()


def _observer(seen):
    real = EvidenceSufficiencyGate.assess

    def observe(self, query, hits):
        active = real(self, query, hits)
        if query not in seen:
            alternative = None
            if inputs := qualified(query, hits):
                rewritten, pool = inputs
                assert [replace(h, title="") for h in pool] == [replace(h, title="") for h in hits]
                alternative = real(self, rewritten, pool)
                if alternative.sufficient:
                    ids = {
                        h.document_id for h in hits if h.chunk_id in alternative.supported_chunk_ids
                    }
                    assert ids == {"a"}
            seen[query] = active, alternative
        return active

    return observe


@pytest.mark.parametrize("heading,field,reference", product(HEADINGS, FIELDS, REFERENCES))
async def test_offline_scope(app, client, auth_headers, heading, field, reference, monkeypatch):
    await _index(app, client, auth_headers, heading, field, reference)
    seen = {}
    monkeypatch.setattr(EvidenceSufficiencyGate, "assess", _observer(seen))
    questions = [TITLE, f"《{TITLE}》", f"《{TITLE}》（{NUMBER}）", f"文件（{NUMBER}）", NUMBER]
    changed = reference in ("title", "number")
    counts = {"actual": 0, "shadow": 0, "recovered": 0, "excluded": 0}
    for prefix, name in product(("", "2024年以前发布的"), questions):
        query = prefix + name + FIELDS[field][2]
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        answer = response.json()
        trace = await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        trace.raise_for_status()
        if changed:
            for channel in ("bm25_results_json", "vector_results_json"):
                assert {h["document_id"] for h in trace.json()[channel]} == {"a", "n"}
            assert answer["refusal"] and not answer["citations"]
        elif not answer["refusal"]:
            assert {c["document_id"] for c in answer["citations"]} == {"a"}
        active, shadow = seen[query]
        counts["actual"] += int(active.sufficient)
        if heading == "mismatch":
            assert shadow is None
            counts["excluded"] += 1
            continue
        assert active.sufficient != answer["refusal"]
        assert shadow is not None
        if changed:
            assert not shadow.sufficient and shadow.reason == "conflicting_evidence"
        elif active.sufficient:
            assert shadow.sufficient
        counts["shadow"] += int(shadow.sufficient)
        counts["recovered"] += int(not active.sufficient and shadow.sufficient)
    assert len(seen) == 10
    print("PROBE", heading, field, reference, *counts.values())


def test_guards():
    A, N, M = TITLE, NUMBER, FOREIGN
    doc = RetrievalHit(
        "c",
        "d",
        "测试",
        A,
        "",
        1,
        metadata={
            "official_status": "official",
            "document_number": N,
            "publish_date": "2021-01-01",
        },
    )
    ask = "何时施行？"
    q = "2024年以前发布的" + N + ask
    bad = [
        replace(doc, metadata={**doc.metadata, **k})
        for k in [
            {"attachment_id": "att"},
            {"document_number": M},
            {"official_status": "unknown"},
            {"publish_date": None},
            {"publish_date": "2024-01-01"},
            {"publish_date": "2025-02-01"},
        ]
    ]
    bad += [replace(doc, title=f"《{A}》（{M}）")]
    assert qualified(q, [doc]) and all(not qualified(q, [h]) for h in bad)
    assert not qualified(q, [doc, replace(doc, document_id="other")])
    for name in (
        M,
        "2021年之后发布的" + N,
        "2022年以后发布的" + A,
        N + "和" + M,
        "依据" + N,
        "《其他办法》（" + N + "）",
        "东" + N,
        N.replace("36", "3 6"),
        N + "调整前",
        N + "申请",
        A + "其他事项",
    ):
        assert not qualified(name + ask, [doc]), name
    print("negative owner/date/attachment controls passed")


@pytest.mark.parametrize(
    "subject",
    [
        "与别市办法的",
        "所引用文件的",
        "以外其他政策的",
        "和乙市创业办法",
        "制定的其他办法",
        "废止前的",
        "调整前的",
        "除外",
        "的配套通知",
        "每户交通",
        "每艘创业场租",
        "每户创业场租及其他",
    ],
)
def test_single_instrument_cannot_answer_a_second_subject(subject):
    doc = RetrievalHit(
        "c",
        "d",
        FIELDS["amount"][0],
        TITLE,
        "",
        1.0,
        metadata={
            "official_status": "official",
            "document_number": NUMBER,
            "publish_date": "2021-05-01",
        },
    )
    for prefix in ("", "2024年以前发布的"):
        for name in (NUMBER, TITLE, f"《{TITLE}》（{NUMBER}）"):
            stem = prefix + name
            assert qualified(stem + FIELDS["amount"][2], [doc])
            assert not qualified(stem + subject + "补贴标准是多少？", [doc])


async def test_second_subject_does_not_gain_support_in_shadow(
    app, client, auth_headers, monkeypatch
):
    await _index(app, client, auth_headers, "plain", "amount", "none")
    seen = {}
    monkeypatch.setattr(EvidenceSufficiencyGate, "assess", _observer(seen))
    errors = []
    for fragment in (
        "与别市办法的",
        "所引用文件的",
        "以外其他政策的",
        "和乙市创业办法",
        "制定的其他办法",
        "废止前的",
        "每户创业场租",
    ):
        query = f"2024年以前发布的{NUMBER}{fragment}补贴标准是多少？"
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        active, shadow = seen[query]
        if fragment == "每户创业场租":
            assert active.sufficient and not response.json()["refusal"]
            assert shadow and shadow.sufficient
        else:
            assert not active.sufficient and response.json()["refusal"]
            if shadow is not None:
                errors.append((fragment, shadow.sufficient))
    assert not errors, errors
