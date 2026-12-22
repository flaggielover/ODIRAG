"""Frozen chat and persisted trace contract from 6efce46 (WP-AP)."""

import hashlib
import itertools
import json
import uuid
from dataclasses import asdict
from decimal import Decimal

import pytest

from app.llm import AnswerResult
from app.rag.verification import shadow
from app.retrieval import engine
from app.services import chat
from tests.unit.test_answer_verification import _AlwaysReject, _Raising
from tests.unit.test_chat_grounding import CaptureRecorder, _service
from tests.unit.test_chat_trace_outcomes import QUERY
from tests.unit.test_untrusted_content import BENIGN, MALICIOUS, _documents, enforce_policy

FROZEN = {
    "extract": "71ab408fe90cba398516ab172fcb6f8a331b55c7cccca06d3f07cbdc49f79710",
    "foreign": "39b8da3e64b13cae6e407cefd00f974e03f1a5f5de81a48d7ec23ca9b781b062",
    "leak": "69384bee078b4ab0ee6ca08f3f7dbf2ae080a5fb2186ffa3e614f40c77b86923",
    "missing": "7e31d0098eb901d1b1683a2795b8d3f6540b6b6b6b25198c70799f446a54c329",
    "model": "3ffdf8166cb22daef7e16ae43bd24835b083f2c78b94bbb43752cd06fad06a55",
    "ok": "d70b64a0fad8759535cd804648646902d2cacf9bfc69bf900779bdc26672d504",
    "primary_error": "85bc3bbc75361291a0d66bce8a657830b149f923eaea129ca107cd041e1da00f",
    "quarantine": "ad51882e24e09665b396c4308fdd23d374f18103ddecd6410f6692493f695e37",
    "shadow": "526fa648d392bc00dc73084ba1b469ebb54d33602c65db3536c70ef184f95325",
    "unsafe": "24814fe5239823885de4c3efae62c736150f6c9a0d79f0b5e094d2a0044b24cf",
    "unsupported": "dd5187b41d9b299178fef291be8d122892dffef3d1b8d6e535af9e9459ca0453",
}


async def _capture(case):
    recorder = CaptureRecorder()
    text = {
        "model": "不确定",
        "unsafe": BENIGN + "![x](//a.example/p)",
        "unsupported": BENIGN + "500万元。",
        "leak": "FIXED_BOUNDARY",
    }.get(case, BENIGN)
    cited = {"missing": [], "foreign": ["unknown"]}.get(case, ["chunk-1", "chunk-1"])
    service = await _service(
        AnswerResult(
            answer=text,
            cited_chunk_ids=cited,
            refusal=case == "model",
            refusal_reason="模型拒答" if case == "model" else None,
            token_usage={"total_tokens": 31},
            cost=Decimal("0.0123"),
        ),
        documents=_documents(MALICIOUS if case == "quarantine" else BENIGN),
        recorder=recorder,
    )
    if case == "extract":
        service.orchestrator = None
    if case in {"quarantine", "leak"}:
        service.untrusted_content = enforce_policy()
    if case == "shadow":
        service.shadow_verifiers = (_AlwaysReject(), _Raising())
    if case == "primary_error":
        service.answer_verifier = _Raising()
        with pytest.raises(RuntimeError):
            await service.answer(QUERY)
        answer = None
    else:
        answer = asdict(await service.answer(QUERY))
    trace = service.repository.trace
    return {
        "answer": answer,
        "trace": {c.key: getattr(trace, c.key) for c in trace.__table__.columns},
        "stages": recorder.stage_events,
        "providers": recorder.provider_events,
    }


@pytest.mark.parametrize("case", FROZEN)
async def test_answer_pipeline_trace(monkeypatch, case):
    ticks = itertools.count()
    for mod in (chat, engine, shadow):
        monkeypatch.setattr(mod, "perf_counter", lambda: next(ticks) * 0.001)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=1))
    monkeypatch.setattr(chat, "new_boundary", lambda: "FIXED_BOUNDARY")
    capture = await _capture(case)
    raw = json.dumps(capture, sort_keys=True, ensure_ascii=False, default=str).encode()
    assert hashlib.sha256(raw).hexdigest() == FROZEN[case], raw.decode()


async def test_interleaved_requests_keep_primary_and_shadow_results_separate():
    import asyncio

    ready = asyncio.Barrier(2)

    class SynchronizedReject(_AlwaysReject):
        async def verify(self, request):
            await ready.wait()
            return await super().verify(request)

    services = [
        await _service(AnswerResult(answer=text, cited_chunk_ids=["chunk-1"]))
        for text in (BENIGN, BENIGN + "500万元。")
    ]
    for service in services:
        service.shadow_verifiers = (SynchronizedReject(), _Raising())
    good, bad = await asyncio.gather(*(service.answer(QUERY) for service in services))
    assert not good.refusal and good.answer == BENIGN and good.citations
    assert bad.refusal and not bad.citations
    for service, result in zip(services, (good, bad), strict=True):
        trace = service.repository.trace
        assert trace.trace_id == result.trace_id and trace.refusal is result.refusal
        payload = trace.evidence_decision_json["shadow_verification"]
        assert payload["primary"]["accepted"] is not result.refusal


async def test_constrained_verifier_receives_only_the_visible_quote():
    title = "晨光企业补贴办法"
    provision = "本办法自2026年3月1日起施行。"
    body = provision + "另有一项未展示的规定，资金使用须经审核。" * 36
    service = await _service(
        AnswerResult(answer=provision, cited_chunk_ids=["chunk-1"]),
        documents=[("chunk-1", body, title, "https://example.gov/policy")],
    )
    received = []
    original = service.answer_verifier

    class Capture:
        async def verify(self, request):
            received.extend(hit.content for hit in request.cited_hits)
            return await original.verify(request)

    service.answer_verifier = Capture()
    result = await service.answer(f"《{title}》何时施行？")
    assert not result.refusal and len(result.citations) == 1
    assert received == [result.citations[0].quote]
    assert "2026年3月1日" in received[0] and "未展示" not in received[0]
