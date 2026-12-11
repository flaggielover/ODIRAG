from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from time import perf_counter
from typing import Any

from app.llm import LLMOrchestrator
from app.metrics import MetricsRecorder, classify_error, provider_label
from app.models import QueryTrace
from app.providers import ProviderResponseError
from app.rag import (
    Citation,
    EvidenceDecision,
    EvidenceSufficiencyDecision,
    EvidenceSufficiencyGate,
    GroundingService,
)
from app.rag.output_safety import OutputSafetyReport, inspect_model_output
from app.repositories.chat import ChatRepository
from app.retrieval import RetrievalEngine, RetrievalHit, RetrievalMode, RetrievalTrace
from app.router import QueryRouter, QueryType


@dataclass(frozen=True, slots=True)
class ChatAnswer:
    trace_id: str
    query_type: QueryType
    answer: str
    refusal: bool
    refusal_reasons: tuple[str, ...]
    conflicts: tuple[str, ...]
    outdated: tuple[str, ...]
    citations: tuple[Citation, ...]
    filters: dict[str, Any]
    structured_count: int | None
    retrieval_trace: RetrievalTrace | None
    token_usage_json: dict[str, Any]
    cost: Decimal
    evidence_sufficiency: EvidenceSufficiencyDecision | None
    evidence_gate_latency_ms: float
    answer_support_validated: bool | None
    answer_validation_decision: EvidenceSufficiencyDecision | None
    stage_timings_ms: dict[str, float]
    generated_answer: str | None
    generated_cited_chunk_ids: tuple[str, ...]
    selected_context_chunk_ids: tuple[str, ...]
    output_safety: OutputSafetyReport | None = None


@dataclass(frozen=True, slots=True)
class _GeneratedOutcome:
    answer: str
    citations: tuple[Citation, ...]
    refusal: bool
    refusal_reasons: tuple[str, ...]
    token_usage_json: dict[str, Any]
    cost: Decimal
    answer_support_validated: bool | None
    answer_validation_decision: EvidenceSufficiencyDecision | None
    stage_timings: dict[str, float]
    generated_answer: str | None
    generated_cited_chunk_ids: tuple[str, ...]
    selected_context_chunk_ids: tuple[str, ...]
    output_safety: OutputSafetyReport | None = None


class ChatService:
    def __init__(
        self,
        repository: ChatRepository,
        router: QueryRouter,
        retrieval_engine: RetrievalEngine,
        evidence_gate: EvidenceSufficiencyGate,
        grounding: GroundingService,
        *,
        orchestrator: LLMOrchestrator | None = None,
        prompt: str = "",
        prompt_version: str = "v1",
        recorder: MetricsRecorder | None = None,
    ) -> None:
        self.repository = repository
        self.router = router
        self.retrieval_engine = retrieval_engine
        self.evidence_gate = evidence_gate
        self.grounding = grounding
        self.orchestrator = orchestrator
        self.prompt = prompt
        self.prompt_version = prompt_version
        self.recorder = recorder

    async def answer(
        self,
        query: str,
        *,
        explicit_filters: dict[str, Any] | None = None,
        retrieval_mode: RetrievalMode = RetrievalMode.HYBRID_RERANK,
        retrieval_top_k: int | None = None,
    ) -> ChatAnswer:
        started = perf_counter()
        try:
            result = await self._answer(
                query,
                explicit_filters=explicit_filters,
                retrieval_mode=retrieval_mode,
                retrieval_top_k=retrieval_top_k,
            )
        except Exception as exc:
            duration = max(0.0, perf_counter() - started)
            self._record_stage("end_to_end", "error", duration, exc)
            self._record_stage("error", "error", duration, exc)
            self._record_rag_request("error", duration)
            raise
        duration = max(0.0, perf_counter() - started)
        outcome = "refusal" if result.refusal else "success"
        self._record_stage("end_to_end", outcome, duration)
        if result.refusal:
            self._record_stage("refusal", "refusal", duration)
        retrieval = result.retrieval_trace
        self._record_rag_request(
            outcome,
            duration,
            grounded=(
                not result.refusal
                and bool(result.citations)
                and result.answer_support_validated is True
            ),
            refusal_reason=(result.refusal_reasons[0] if result.refusal_reasons else None),
            candidate_counts=(
                {
                    "retrieved": len(retrieval.fusion_results),
                    "reranked": len(retrieval.rerank_results),
                    "final": len(retrieval.final_results),
                }
                if retrieval is not None
                else None
            ),
        )
        return result

    async def _answer(
        self,
        query: str,
        *,
        explicit_filters: dict[str, Any] | None = None,
        retrieval_mode: RetrievalMode = RetrievalMode.HYBRID_RERANK,
        retrieval_top_k: int | None = None,
    ) -> ChatAnswer:
        started = perf_counter()
        stage_timings_ms: dict[str, float] = {}
        routing_started = perf_counter()
        route = self.router.analyze(query, explicit_filters)
        stage_timings_ms["query_routing"] = _elapsed_ms(routing_started)
        structured_count: int | None = None
        retrieval_trace: RetrievalTrace | None = None
        decision = EvidenceDecision(True, (), (), (), ())
        evidence_sufficiency: EvidenceSufficiencyDecision | None = None
        evidence_gate_latency_ms = 0.0
        answer_support_validated: bool | None = None
        answer_validation_decision: EvidenceSufficiencyDecision | None = None
        generated_answer: str | None = None
        generated_cited_chunk_ids: tuple[str, ...] = ()
        selected_context_chunk_ids: tuple[str, ...] = ()
        output_safety: OutputSafetyReport | None = None
        token_usage_json: dict[str, Any] = {
            "measurement": "not_available",
            "cost_measurement": "not_available",
        }
        cost = Decimal("0")
        if route.query_type in {QueryType.SQL, QueryType.COMPOSITE}:
            structured_started = perf_counter()
            structured_count = await self.repository.count_approved_documents(route.filters)
            stage_timings_ms["structured_query"] = _elapsed_ms(structured_started)
        if route.query_type is QueryType.SQL:
            trace_id = str(uuid.uuid4())
            answer = f"数据库中符合条件且已审核通过的政策文档共 {structured_count} 份。"
            refusal = False
            refusal_reasons: tuple[str, ...] = ()
            citations: tuple[Citation, ...] = ()
        else:
            retrieval_trace = await self.retrieval_engine.search(
                query,
                mode=retrieval_mode,
                filters=route.filters,
                top_k=retrieval_top_k,
            )
            stage_timings_ms.update(
                {
                    f"retrieval_{stage}": latency
                    for stage, latency in retrieval_trace.timings_ms.items()
                }
            )
            trace_id = retrieval_trace.trace_id
            gate_started = perf_counter()
            evidence_sufficiency = self.evidence_gate.assess(
                query,
                retrieval_trace.final_results,
            )
            evidence_gate_latency_ms = (perf_counter() - gate_started) * 1000
            stage_timings_ms["evidence_gate"] = round(evidence_gate_latency_ms, 3)
            self._validate_evidence_decision(
                evidence_sufficiency,
                retrieval_trace.final_results,
            )
            if not evidence_sufficiency.sufficient:
                answer = self._refusal_text((evidence_sufficiency.reason,))
                refusal = True
                refusal_reasons = (evidence_sufficiency.reason,)
                citations = ()
            else:
                supported_ids = set(evidence_sufficiency.supported_chunk_ids)
                supported_hits = [
                    hit for hit in retrieval_trace.final_results if hit.chunk_id in supported_ids
                ]
                grounding_started = perf_counter()
                decision = self.grounding.assess(query, supported_hits)
                stage_timings_ms["grounding"] = _elapsed_ms(grounding_started)
                if not decision.sufficient:
                    answer = self._refusal_text(decision.reasons)
                    refusal = True
                    refusal_reasons = decision.reasons
                    citations = ()
                else:
                    generated_outcome = await self._grounded_answer(
                        query,
                        retrieval_trace,
                        decision,
                    )
                    answer = generated_outcome.answer
                    citations = generated_outcome.citations
                    refusal = generated_outcome.refusal
                    refusal_reasons = generated_outcome.refusal_reasons
                    token_usage_json = generated_outcome.token_usage_json
                    cost = generated_outcome.cost
                    answer_support_validated = generated_outcome.answer_support_validated
                    answer_validation_decision = generated_outcome.answer_validation_decision
                    answer_stage_timings = generated_outcome.stage_timings
                    generated_answer = generated_outcome.generated_answer
                    generated_cited_chunk_ids = generated_outcome.generated_cited_chunk_ids
                    selected_context_chunk_ids = generated_outcome.selected_context_chunk_ids
                    output_safety = generated_outcome.output_safety
                    stage_timings_ms.update(answer_stage_timings)
                    if route.query_type is QueryType.COMPOSITE and not refusal:
                        answer = f"在符合筛选条件的 {structured_count} 份文档中，{answer}"
        result = ChatAnswer(
            trace_id=trace_id,
            query_type=route.query_type,
            answer=answer,
            refusal=refusal,
            refusal_reasons=refusal_reasons,
            conflicts=decision.conflicts,
            outdated=decision.outdated,
            citations=citations,
            filters=route.filters,
            structured_count=structured_count,
            retrieval_trace=retrieval_trace,
            token_usage_json=token_usage_json,
            cost=cost,
            evidence_sufficiency=evidence_sufficiency,
            evidence_gate_latency_ms=evidence_gate_latency_ms,
            answer_support_validated=answer_support_validated,
            answer_validation_decision=answer_validation_decision,
            stage_timings_ms=stage_timings_ms,
            generated_answer=generated_answer,
            generated_cited_chunk_ids=generated_cited_chunk_ids,
            selected_context_chunk_ids=selected_context_chunk_ids,
            output_safety=output_safety,
        )
        await self._persist(result, query, started)
        return result

    async def get_trace(self, trace_id: str) -> QueryTrace | None:
        return await self.repository.get_trace(trace_id)

    async def list_traces(
        self,
        *,
        limit: int,
        query_type: str | None = None,
        refusal: bool | None = None,
    ) -> list[QueryTrace]:
        return await self.repository.list_traces(
            limit=limit,
            query_type=query_type,
            refusal=refusal,
        )

    async def _grounded_answer(
        self,
        query: str,
        trace: RetrievalTrace,
        decision: EvidenceDecision,
    ) -> _GeneratedOutcome:
        if self.orchestrator is None:
            selected = decision.citations[:3]
            lines = [
                f"{index}. {citation.quote}（来源：《{citation.title}》）"
                for index, citation in enumerate(selected, start=1)
            ]
            extracted_answer = "根据检索到的官方文件：" + " ".join(lines)
            return _GeneratedOutcome(
                answer=extracted_answer,
                citations=selected,
                refusal=False,
                refusal_reasons=(),
                token_usage_json={
                    "measurement": "not_available",
                    "cost_measurement": "not_applicable",
                },
                cost=Decimal("0"),
                answer_support_validated=True,
                answer_validation_decision=None,
                stage_timings={},
                generated_answer=extracted_answer,
                generated_cited_chunk_ids=tuple(citation.chunk_id for citation in selected),
                selected_context_chunk_ids=tuple(citation.chunk_id for citation in selected),
            )
        citation_by_chunk = {citation.chunk_id: citation for citation in decision.citations}
        eligible_hits = [hit for hit in trace.final_results if hit.chunk_id in citation_by_chunk]
        context_packing_started = perf_counter()
        answer_context = [_hit_payload(hit) for hit in eligible_hits]
        selected_context_chunk_ids = tuple(hit.chunk_id for hit in eligible_hits)
        answer_stage_timings = {"context_packing": _elapsed_ms(context_packing_started)}
        direct_llm_started = perf_counter()
        try:
            generated = await self.orchestrator.generate_answer(
                query=query,
                context=answer_context,
                prompt=self.prompt,
            )
        except ProviderResponseError as exc:
            duration = max(0.0, perf_counter() - direct_llm_started)
            answer_stage_timings["direct_llm"] = round(duration * 1000, 3)
            self._record_provider(
                self.orchestrator,
                "generate_answer",
                "error",
                duration,
                exc,
            )
            self._record_stage("direct_llm", "error", duration, exc)
            return self._generated_refusal(
                "model_output_invalid",
                stage_timings=answer_stage_timings,
                selected_context_chunk_ids=selected_context_chunk_ids,
            )
        except Exception as exc:
            duration = max(0.0, perf_counter() - direct_llm_started)
            answer_stage_timings["direct_llm"] = round(duration * 1000, 3)
            self._record_provider(
                self.orchestrator,
                "generate_answer",
                "error",
                duration,
                exc,
            )
            self._record_stage("direct_llm", "error", duration, exc)
            raise
        duration = max(0.0, perf_counter() - direct_llm_started)
        answer_stage_timings["direct_llm"] = round(duration * 1000, 3)
        self._record_provider(
            self.orchestrator,
            "generate_answer",
            "success",
            duration,
        )
        self._record_stage(
            "direct_llm",
            "refusal" if generated.refusal else "success",
            duration,
        )
        if generated.refusal:
            reason = generated.refusal_reason or "model_refusal"
            usage, cost = _result_usage(generated)
            return _GeneratedOutcome(
                answer=generated.answer,
                citations=(),
                refusal=True,
                refusal_reasons=(reason,),
                token_usage_json=usage,
                cost=cost,
                answer_support_validated=None,
                answer_validation_decision=None,
                stage_timings=answer_stage_timings,
                generated_answer=generated.answer,
                generated_cited_chunk_ids=tuple(generated.cited_chunk_ids),
                selected_context_chunk_ids=selected_context_chunk_ids,
            )
        citation_validation_started = perf_counter()
        usage, cost = _result_usage(generated)
        cited_ids = tuple(dict.fromkeys(generated.cited_chunk_ids))
        if not cited_ids or any(chunk_id not in citation_by_chunk for chunk_id in cited_ids):
            # Previously raised ProviderResponseError (HTTP 502, no trace). The
            # answer is now withheld as a refusal so the failure is persisted.
            answer_stage_timings["citation_validation"] = _elapsed_ms(citation_validation_started)
            return self._generated_refusal(
                "model_citation_invalid",
                stage_timings=answer_stage_timings,
                selected_context_chunk_ids=selected_context_chunk_ids,
                generated_answer=generated.answer,
                generated_cited_chunk_ids=cited_ids,
                token_usage_json=usage,
                cost=cost,
            )
        citations = tuple(citation_by_chunk[chunk_id] for chunk_id in cited_ids)
        output_safety = inspect_model_output(
            generated.answer,
            (citation.url for citation in citations),
        )
        if not output_safety.safe:
            answer_stage_timings["citation_validation"] = _elapsed_ms(citation_validation_started)
            return self._generated_refusal(
                "unsafe_model_output",
                stage_timings=answer_stage_timings,
                selected_context_chunk_ids=selected_context_chunk_ids,
                generated_answer=generated.answer,
                generated_cited_chunk_ids=cited_ids,
                token_usage_json=usage,
                cost=cost,
                output_safety=output_safety,
            )
        cited_id_set = set(cited_ids)
        cited_hits = [hit for hit in trace.final_results if hit.chunk_id in cited_id_set]
        answer_support = self.evidence_gate.validate_answer(
            query=query,
            answer=generated.answer,
            cited_hits=cited_hits,
        )
        answer_stage_timings["citation_validation"] = _elapsed_ms(citation_validation_started)
        if not answer_support.sufficient:
            return _GeneratedOutcome(
                answer=self._refusal_text((answer_support.reason,)),
                citations=(),
                refusal=True,
                refusal_reasons=(answer_support.reason,),
                token_usage_json=usage,
                cost=cost,
                answer_support_validated=False,
                answer_validation_decision=answer_support,
                stage_timings=answer_stage_timings,
                generated_answer=generated.answer,
                generated_cited_chunk_ids=cited_ids,
                selected_context_chunk_ids=selected_context_chunk_ids,
                output_safety=output_safety,
            )
        return _GeneratedOutcome(
            answer=generated.answer,
            citations=citations,
            refusal=False,
            refusal_reasons=(),
            token_usage_json=usage,
            cost=cost,
            answer_support_validated=True,
            answer_validation_decision=answer_support,
            stage_timings=answer_stage_timings,
            generated_answer=generated.answer,
            generated_cited_chunk_ids=cited_ids,
            selected_context_chunk_ids=selected_context_chunk_ids,
            output_safety=output_safety,
        )

    def _generated_refusal(
        self,
        reason: str,
        *,
        stage_timings: dict[str, float],
        selected_context_chunk_ids: tuple[str, ...],
        generated_answer: str | None = None,
        generated_cited_chunk_ids: tuple[str, ...] = (),
        token_usage_json: dict[str, Any] | None = None,
        cost: Decimal = Decimal("0"),
        output_safety: OutputSafetyReport | None = None,
    ) -> _GeneratedOutcome:
        return _GeneratedOutcome(
            answer=self._refusal_text((reason,)),
            citations=(),
            refusal=True,
            refusal_reasons=(reason,),
            token_usage_json=(
                token_usage_json
                if token_usage_json is not None
                else {"measurement": "not_available", "cost_measurement": "not_available"}
            ),
            cost=cost,
            answer_support_validated=None,
            answer_validation_decision=None,
            stage_timings=stage_timings,
            generated_answer=generated_answer,
            generated_cited_chunk_ids=generated_cited_chunk_ids,
            selected_context_chunk_ids=selected_context_chunk_ids,
            output_safety=output_safety,
        )

    def _record_provider(
        self,
        provider: object,
        operation: str,
        outcome: str,
        duration_seconds: float,
        exc: BaseException | None = None,
    ) -> None:
        if self.recorder is None:
            return
        try:
            self.recorder.record_provider(
                provider_label(provider),
                operation,
                outcome,
                duration_seconds,
                error_category=classify_error(exc),
            )
        except Exception:
            return

    def _record_stage(
        self,
        stage: str,
        outcome: str,
        duration_seconds: float,
        exc: BaseException | None = None,
    ) -> None:
        if self.recorder is None:
            return
        try:
            self.recorder.record_rag_stage(
                stage,
                outcome,
                duration_seconds,
                error_category=classify_error(exc),
            )
        except Exception:
            return

    def _record_rag_request(
        self,
        status: str,
        duration_seconds: float,
        *,
        grounded: bool = False,
        refusal_reason: str | None = None,
        candidate_counts: dict[str, int] | None = None,
    ) -> None:
        if self.recorder is None:
            return
        recorder = getattr(self.recorder, "record_rag_request", None)
        if not callable(recorder):
            return
        try:
            recorder(
                status,
                duration_seconds,
                grounded=grounded,
                refusal_reason=refusal_reason,
                candidate_counts=candidate_counts,
            )
        except Exception:
            return

    async def _persist(self, result: ChatAnswer, query: str, started: float) -> None:
        retrieval = result.retrieval_trace
        total_latency_ms = round((perf_counter() - started) * 1000)
        stage_timings = dict(result.stage_timings_ms)
        stage_timings["total"] = float(total_latency_ms)
        await self.repository.add_trace(
            QueryTrace(
                trace_id=result.trace_id,
                user_query=query,
                query_type=result.query_type.value,
                parsed_filters_json=result.filters,
                bm25_results_json=_hits_payload(retrieval.bm25_results if retrieval else ()),
                vector_results_json=_hits_payload(retrieval.vector_results if retrieval else ()),
                fusion_results_json=_hits_payload(retrieval.fusion_results if retrieval else ()),
                rerank_results_json=_hits_payload(retrieval.rerank_results if retrieval else ()),
                rerank_metadata_json=(retrieval.rerank_metadata if retrieval else {}),
                final_context_json=_hits_payload(retrieval.final_results if retrieval else ()),
                stage_timings_json=stage_timings,
                prompt_version=self.prompt_version,
                prompt_snapshot_json={
                    "version": self.prompt_version,
                    "content": self.prompt,
                    "mode": "llm" if self.orchestrator is not None else "extractive",
                },
                evidence_decision_json=self._evidence_payload(result),
                model_name=(
                    self.orchestrator.model_name
                    if self.orchestrator is not None
                    else "extractive-grounded-v1"
                ),
                answer=result.answer,
                citations_json=[_citation_payload(citation) for citation in result.citations],
                refusal=result.refusal,
                latency_ms=total_latency_ms,
                token_usage_json=result.token_usage_json,
                cost=result.cost,
            )
        )
        await self.repository.commit()

    @staticmethod
    def _refusal_text(reasons: tuple[str, ...]) -> str:
        reason_text = ", ".join(reasons) or "evidence_not_sufficient"
        return f"无法基于当前已验证证据可靠回答。原因：{reason_text}。"

    @staticmethod
    def _validate_evidence_decision(
        decision: EvidenceSufficiencyDecision,
        final_hits: tuple[RetrievalHit, ...],
    ) -> None:
        if not 0 <= decision.confidence <= 1:
            raise ProviderResponseError("evidence_gate", "confidence is outside [0, 1]")
        supported_ids = decision.supported_chunk_ids
        if len(supported_ids) != len(set(supported_ids)):
            raise ProviderResponseError("evidence_gate", "supported chunk IDs are duplicated")
        final_ids = {hit.chunk_id for hit in final_hits}
        if any(chunk_id not in final_ids for chunk_id in supported_ids):
            raise ProviderResponseError("evidence_gate", "supported chunk ID is not a final hit")
        if decision.sufficient and (not supported_ids or decision.unsupported_aspects):
            raise ProviderResponseError("evidence_gate", "sufficient decision is inconsistent")
        if not decision.sufficient and supported_ids:
            raise ProviderResponseError("evidence_gate", "insufficient decision contains support")

    def _evidence_payload(self, result: ChatAnswer) -> dict[str, Any]:
        decision = result.evidence_sufficiency
        if decision is None:
            return {}
        retrieval = result.retrieval_trace
        payload = decision.as_dict()
        payload.update(
            {
                "status": "passed" if decision.sufficient else "insufficient",
                "candidate_count": (len(retrieval.final_results) if retrieval is not None else 0),
                "supported_count": len(decision.supported_chunk_ids),
                "latency_ms": round(result.evidence_gate_latency_ms, 3),
                "provider": self.evidence_gate.provider_name,
                "model": self.evidence_gate.model_name,
                "answer_support_validated": result.answer_support_validated,
                "answer_validation_decision": (
                    result.answer_validation_decision.as_dict()
                    if result.answer_validation_decision is not None
                    else None
                ),
                "refusal_reasons": list(result.refusal_reasons),
                "selected_context_chunk_ids": list(result.selected_context_chunk_ids),
                "generated_answer": result.generated_answer,
                "generated_cited_chunk_ids": list(result.generated_cited_chunk_ids),
                "output_safety": (
                    result.output_safety.as_dict() if result.output_safety is not None else None
                ),
            }
        )
        return payload


def _hit_payload(hit: RetrievalHit) -> dict[str, Any]:
    return {
        "chunk_id": hit.chunk_id,
        "document_id": hit.document_id,
        "title": hit.title,
        "content": hit.content,
        "source_url": hit.source_url,
        "score": hit.score,
        "rank": hit.rank,
        "metadata": hit.metadata,
    }


def _hits_payload(hits: tuple[RetrievalHit, ...]) -> list[dict[str, Any]]:
    return [_hit_payload(hit) for hit in hits]


def _citation_payload(citation: Citation) -> dict[str, Any]:
    return {
        "document_id": citation.document_id,
        "chunk_id": citation.chunk_id,
        "title": citation.title,
        "source": citation.source,
        "publication_date": citation.publication_date,
        "url": citation.url,
        "page": citation.page,
        "quote": citation.quote,
    }


def _result_usage(result: Any) -> tuple[dict[str, Any], Decimal]:
    usage = dict(getattr(result, "token_usage", {}) or {})
    cost = getattr(result, "cost", None)
    if not usage:
        usage["measurement"] = "not_available"
    if cost is None:
        usage.setdefault("cost_measurement", "not_available")
        return usage, Decimal("0")
    usage.setdefault("cost_measurement", "provider_reported")
    return usage, Decimal(str(cost))


def _elapsed_ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 3)
