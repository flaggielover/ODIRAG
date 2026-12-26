"""Offline test-side experiment only. It creates no production override."""

import json
from datetime import date
from time import process_time_ns

import pytest
from app.rag.revision_conflict import revised_fact
from app.retrieval.engine import RetrievalEngine
from tests.integration.test_notice_publication_filter import TITLE, _index_publications

QUERIES = (
    "每艘补助多少万元？",
    "每艘补助标准是多少？",
    "每艘补助金额是多少？",
    "补助标准是多少？",
)
START = (
    "第三条 每艘补助标准为5万元。\n"
    "第五条 申请截止日期为2024年3月31日。\n"
    "第十条 本办法自2024年1月1日起执行。"
)
NOTICE = f"关于修改《{TITLE}》的决定"
KINDS = {
    "split": (
        NOTICE,
        "一、将第三条中的‘5万元’修改为‘8万元’。\n二、本决定自2024年3月1日起执行。",
    ),
    "single": (NOTICE, "每艘补助标准由5万元调整为8万元。"),
    "restate": (NOTICE, "每艘补助标准仍为5万元。"),
    "alias": ("有关事项的通知", f"《{TITLE[2:]}》每艘补助标准由5万元调整为8万元。"),
    "undated": (NOTICE, "每艘补助标准由5万元调整为8万元。"),
    "short": ("其他通知", f"甲市《{TITLE[2:]}》的补助标准由5万元调整为8万元。"),
    "supplement": (
        "关于修改《甲市老旧渔船更新补助办法（试行）》的决定",
        "每艘补助标准调整为8万元。",
    ),
    "timing": (NOTICE, "本决定自2024年4月1日起执行。"),
    "other": (f"关于修改《乙市{TITLE[2:]}》的决定", "每艘补助标准由5万元调整为8万元。"),
}


@pytest.mark.parametrize("fillers", [0, 6, 22])
@pytest.mark.parametrize("kind", KINDS)
async def test_untimed(app, client, auth_headers, fillers, kind, monkeypatch):
    title, text = KINDS[kind]
    records = [
        ("a", TITLE, date(2023, 7, 1), START),
        ("n", title, None if kind == "undated" else date(2024, 3, 1), text),
    ] + [
        (
            f"d{i}",
            f"临近乙市老旧渔船更新补助办法第{i}次说明",
            date(2024, 3, 3),
            "".join(QUERIES),
        )
        for i in range(fillers)
    ]
    if kind in {"alias", "short", "supplement", "undated"}:
        records.append(
            ("x", f"关于学习《{TITLE}》的通知", date(2023, 8, 1), "请各单位加强学习。")
        )
    await _index_publications(app, client, auth_headers, records)
    search = RetrievalEngine.search
    last = []

    async def capture(self, *args, **kwargs):
        tr = await search(self, *args, **kwargs)
        last.append(tr)
        return tr

    monkeypatch.setattr(RetrievalEngine, "search", capture)
    for phrase in QUERIES:
        query = TITLE + phrase
        r = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        r.raise_for_status()
        a = r.json()
        trace = last.pop()
        assert not last
        result = dict(
            kind=kind,
            fillers=fillers,
            query=query,
            condition=False,
            answer=a["answer"],
            reasons=a["refusal_reasons"],
            citations=[c["document_id"] for c in a["citations"]],
        )
        for channel in ("bm25", "vector", "fusion", "rerank", "final"):
            hits = getattr(trace, f"{channel}_results")
            result[channel] = [h.document_id for h in hits]
            result[channel + "_notice"] = [
                h.content for h in hits if h.document_id == "n"
            ]
        # Inputs and answers are already final. Only re-examine the same
        # request in memory, without modifying a hit, reply or the trace.
        assert trace.query == query
        assert trace.trace_id == a["trace_id"]
        cited = {(c["document_id"], c["chunk_id"]) for c in a["citations"]}
        facts = [h for h in trace.final_results if (h.document_id, h.chunk_id) in cited]
        assert len(facts) == len(cited)
        assert bool(facts) != a["refusal"]
        for channel in ("final", "rerank", "fusion", "dual"):
            started = process_time_ns()
            other = (
                trace.bm25_results + trace.vector_results
                if channel == "dual"
                else getattr(trace, channel + "_results")
            )
            chunks = {}
            for h in trace.final_results + other:
                key = h.document_id, h.chunk_id
                prior = chunks.setdefault(key, h)
                assert (prior.title, prior.content, prior.source_url) == (
                    h.title,
                    h.content,
                    h.source_url,
                )
                # Only the public fixture documents of the current case.
                assert h.document_id in {row[0] for row in records}
            decision = bool(facts) and revised_fact(
                query, facts, tuple(chunks.values())
            )
            result[channel + "_us"] = (process_time_ns() - started) / 1000
            result[channel + "_veto"] = decision
            assert not (a["refusal"] and decision)
        print("RECHECK", json.dumps(result, ensure_ascii=False))
