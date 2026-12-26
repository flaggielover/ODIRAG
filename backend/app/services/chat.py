from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from time import perf_counter
from typing import Any

import structlog

from app.bm25.publication import PublicationScope
from app.capability_trace import with_capabilities
from app.llm import AnswerResult, LLMOrchestrator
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
from app.rag.evidence import constrained_query
from app.rag.outcome import FailureCategory, Outcome, Stage, StageLog, StageStatus
from app.rag.output_safety import OutputSafetyReport, inspect_model_output
from app.rag.requirements import predicate, scope_requested, separate_qualification
from app.rag.untrusted_content import (
    ContextScreening,
    UntrustedContentPolicy,
    assemble_spotlighted_context,
    new_boundary,
    screen_text,
)
from app.rag.verification import (
    AnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
    VerificationResult,
    run_shadow_verifiers,
)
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
    shadow_verification: dict[str, Any] | None = None
    untrusted_content: dict[str, Any] | None = None
    outcome: str = Outcome.ANSWERED.value
    failure_stage: str | None = None
    failure_category: str | None = None
    failure_reason: str | None = None
    stage_status: dict[str, Any] = field(default_factory=dict)
    request_id: str | None = None


@dataclass(slots=True)
class _RequestState:
    """What is known about a request so far; used to trace failed requests."""

    query_type: str = "unknown"
    filters: dict[str, Any] = field(default_factory=dict)
    retrieval_trace: RetrievalTrace | None = None
    evidence_sufficiency: EvidenceSufficiencyDecision | None = None
    stage_timings_ms: dict[str, float] = field(default_factory=dict)
    selected_context_chunk_ids: tuple[str, ...] = ()
    generated_answer: str | None = None
    token_usage_json: dict[str, Any] = field(default_factory=dict)
    untrusted_content: dict[str, Any] | None = None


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
    shadow_verification: dict[str, Any] | None = None


_logger = structlog.get_logger(__name__)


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
        answer_verifier: AnswerVerifier | None = None,
        shadow_verifiers: Sequence[AnswerVerifier] = (),
        shadow_timeout_seconds: float = 0.25,
        untrusted_content: UntrustedContentPolicy | None = None,
        capability_modes: dict[str, str] | None = None,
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
        # Production decision stays with the lexical validator unless a caller
        # explicitly injects another verifier (none does in Phase 1).
        self.answer_verifier: AnswerVerifier = answer_verifier or LexicalAnswerVerifier(
            evidence_gate
        )
        self.shadow_verifiers = tuple(shadow_verifiers)
        self.shadow_timeout_seconds = shadow_timeout_seconds
        # Off unless configured: production prompts and answers are unchanged.
        self.untrusted_content = untrusted_content
        self.capability_modes = capability_modes

    async def answer(
        self,
        query: str,
        *,
        explicit_filters: dict[str, Any] | None = None,
        retrieval_mode: RetrievalMode = RetrievalMode.HYBRID_RERANK,
        retrieval_top_k: int | None = None,
        request_id: str | None = None,
    ) -> ChatAnswer:
        started = perf_counter()
        stages = StageLog()
        state = _RequestState()
        try:
            result = await self._answer(
                query,
                explicit_filters=explicit_filters,
                retrieval_mode=retrieval_mode,
                retrieval_top_k=retrieval_top_k,
                request_id=request_id,
                stages=stages,
                state=state,
            )
            stages.start(Stage.PERSISTENCE)
            await self._persist(result, query, started)
        except Exception as exc:
            duration = max(0.0, perf_counter() - started)
            self._record_stage("end_to_end", "error", duration, exc)
            self._record_stage("error", "error", duration, exc)
            self._record_rag_request("error", duration)
            stages.fail(exc)
            await self._persist_failure(query, started, stages, state, request_id)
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

    async def preview(self, query: str) -> ChatAnswer:
        """Run the user path without writing synthetic conversations or request metrics."""
        return await self._answer(
            query,
            explicit_filters=None,
            retrieval_mode=RetrievalMode.HYBRID_RERANK,
            retrieval_top_k=None,
            request_id=None,
            stages=StageLog(),
            state=_RequestState(),
        )

    async def _answer(
        self,
        query: str,
        *,
        explicit_filters: dict[str, Any] | None = None,
        retrieval_mode: RetrievalMode = RetrievalMode.HYBRID_RERANK,
        retrieval_top_k: int | None = None,
        request_id: str | None = None,
        stages: StageLog,
        state: _RequestState,
    ) -> ChatAnswer:
        stage_timings_ms = state.stage_timings_ms
        routing_started = perf_counter()
        stages.start(Stage.ROUTING)
        route = self.router.analyze(
            query, explicit_filters, retrieval_analyzer=self.retrieval_engine.analyzer
        )
        stage_timings_ms["query_routing"] = _elapsed_ms(routing_started)
        stages.record(Stage.ROUTING, StageStatus.OK, query_type=route.query_type.value)
        state.query_type = route.query_type.value
        state.filters = route.filters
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
        shadow_verification: dict[str, Any] | None = None
        token_usage_json: dict[str, Any] = {
            "measurement": "not_available",
            "cost_measurement": "not_available",
        }
        cost = Decimal("0")
        if route.query_type in {QueryType.SQL, QueryType.COMPOSITE}:
            structured_started = perf_counter()
            stages.start(Stage.STRUCTURED_QUERY)
            structured_count = await self.repository.count_approved_documents(route.filters)
            stage_timings_ms["structured_query"] = _elapsed_ms(structured_started)
            stages.record(Stage.STRUCTURED_QUERY, StageStatus.OK, count=structured_count)
        if route.query_type is QueryType.SQL:
            trace_id = str(uuid.uuid4())
            answer = f"数据库中符合条件且已审核通过的政策文档共 {structured_count} 份。"
            refusal = False
            refusal_reasons: tuple[str, ...] = ()
            citations: tuple[Citation, ...] = ()
        else:
            stages.start(Stage.RETRIEVAL)
            retrieval_trace = await self.retrieval_engine.search(
                query,
                mode=retrieval_mode,
                filters=route.filters,
                top_k=retrieval_top_k,
            )
            state.retrieval_trace = retrieval_trace
            stage_timings_ms.update(
                {
                    f"retrieval_{stage}": latency
                    for stage, latency in retrieval_trace.timings_ms.items()
                }
            )
            _record_retrieval_stages(stages, retrieval_trace)
            trace_id = retrieval_trace.trace_id
            gate_started = perf_counter()
            stages.start(Stage.EVIDENCE_GATE)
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
            state.evidence_sufficiency = evidence_sufficiency
            if not evidence_sufficiency.sufficient:
                answer = self._refusal_text((evidence_sufficiency.reason,))
                refusal = True
                refusal_reasons = (evidence_sufficiency.reason,)
                citations = ()
                stages.refuse(
                    Stage.EVIDENCE_GATE,
                    evidence_sufficiency.reason,
                    category=(
                        FailureCategory.RETRIEVAL_EMPTY
                        if not retrieval_trace.final_results
                        else FailureCategory.INSUFFICIENT_EVIDENCE
                    ),
                    candidate_count=len(retrieval_trace.final_results),
                )
            else:
                stages.record(
                    Stage.EVIDENCE_GATE,
                    StageStatus.OK,
                    candidate_count=len(retrieval_trace.final_results),
                    supported_count=len(evidence_sufficiency.supported_chunk_ids),
                )
                supported_ids = set(evidence_sufficiency.supported_chunk_ids)
                supported_hits = [
                    hit for hit in retrieval_trace.final_results if hit.chunk_id in supported_ids
                ]
                grounding_started = perf_counter()
                stages.start(Stage.EVIDENCE_SELECTION)
                decision = self._ground_publication(query, retrieval_trace, supported_hits)
                stage_timings_ms["grounding"] = _elapsed_ms(grounding_started)
                if not decision.sufficient:
                    answer = self._refusal_text(decision.reasons)
                    refusal = True
                    refusal_reasons = decision.reasons
                    citations = ()
                    stages.refuse(
                        Stage.EVIDENCE_SELECTION,
                        ",".join(decision.reasons) or "evidence_not_sufficient",
                        input_count=len(supported_hits),
                    )
                else:
                    stages.record(
                        Stage.EVIDENCE_SELECTION,
                        StageStatus.OK,
                        input_count=len(supported_hits),
                        citation_count=len(decision.citations),
                        conflicts=len(decision.conflicts),
                        outdated=len(decision.outdated),
                    )
                    generated_outcome = await self._grounded_answer(
                        query,
                        retrieval_trace,
                        decision,
                        stages=stages,
                        state=state,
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
                    shadow_verification = generated_outcome.shadow_verification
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
            shadow_verification=shadow_verification,
            untrusted_content=state.untrusted_content,
            outcome=stages.outcome(refusal=refusal).value,
            failure_stage=(
                stages.terminal_stage.value
                if refusal and stages.terminal_stage is not None
                else None
            ),
            failure_category=(
                stages.terminal_category.value
                if refusal and stages.terminal_category is not None
                else None
            ),
            failure_reason=(
                (stages.terminal_reason or ",".join(refusal_reasons)) if refusal else None
            ),
            stage_status=stages.as_dict(),
            request_id=request_id,
        )
        return result

    def _ground_publication(
        self, query: str, trace: RetrievalTrace, hits: list[RetrievalHit]
    ) -> EvidenceDecision:
        # All supporting hits still take part in conflict and status checks.
        # Never infer an uncontested publication from just the gate's selected
        # hits: it may have removed an update from the positive evidence pool.
        scope = _single_publication(query, trace, hits)
        decision = self.grounding.assess(query, hits, publication=scope)
        if not decision.sufficient:
            return decision
        originals = [hit for hit in hits if trace.analysis.can_cite(hit.document_id)]
        if len(originals) == len(hits):
            return decision
        # Never reinstate a policy already excluded as outdated. No surviving
        # original fails the ordinary count and official-source checks.
        accepted = {citation.chunk_id for citation in decision.citations}
        # A second pass necessarily discarded context. No extra fields here.
        checked = self.grounding.assess(query, [h for h in originals if h.chunk_id in accepted])
        return replace(checked, outdated=decision.outdated, conflicts=decision.conflicts)

    async def get_trace(self, trace_id: str) -> QueryTrace | None:
        return await self.repository.get_trace(trace_id)

    async def list_traces(
        self,
        *,
        limit: int,
        query_type: str | None = None,
        refusal: bool | None = None,
        outcome: str | None = None,
        failure_category: str | None = None,
    ) -> list[QueryTrace]:
        return await self.repository.list_traces(
            limit=limit,
            query_type=query_type,
            refusal=refusal,
            outcome=outcome,
            failure_category=failure_category,
        )

    async def failure_summary(self, *, since: datetime | None = None) -> dict[str, Any]:
        return await self.repository.failure_summary(since=since)

    def _extractive_answer(
        self,
        query: str,
        trace: RetrievalTrace,
        decision: EvidenceDecision,
        stages: StageLog,
        constrained: bool,
    ) -> _GeneratedOutcome:
        """Render literal quotes only when the visible evidence still covers the query."""
        selected = decision.citations if constrained else decision.citations[:3]
        for citation in selected:
            if _instruction_in_citation(citation):
                reason = "untrusted_instruction_in_output"
                stages.refuse(Stage.OUTPUT_SAFETY, reason)
                return self._generated_refusal(
                    reason,
                    stage_timings={},
                    selected_context_chunk_ids=tuple(c.chunk_id for c in selected),
                )
        if constrained:
            visible = {c.chunk_id: c.quote for c in selected}
            check = self.evidence_gate.assess(
                query,
                [
                    replace(h, content=visible[h.chunk_id])
                    for h in trace.final_results
                    if h.chunk_id in visible
                ],
            )
            if not check.sufficient:
                stages.refuse(Stage.ANSWER_VALIDATION, "citations_do_not_cover_query")
                return self._generated_refusal(
                    "citations_do_not_cover_query",
                    stage_timings={},
                    selected_context_chunk_ids=tuple(visible),
                )
        stages.record(
            Stage.GENERATION,
            StageStatus.OK,
            mode="extractive",
            citation_count=len(selected),
        )
        stages.record(Stage.OUTPUT_SAFETY, StageStatus.OK, mode="extractive")
        for skipped in (Stage.CITATION_VALIDATION, Stage.ANSWER_VALIDATION):
            if constrained:
                stages.record(skipped, StageStatus.OK, mode="extractive")
            else:
                stages.record(skipped, StageStatus.SKIPPED, reason="extractive_mode")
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

    def _screen_context(
        self,
        policy: UntrustedContentPolicy,
        hits: list[RetrievalHit],
        state: _RequestState,
    ) -> ContextScreening:
        items = [(hit.chunk_id, f"{hit.title}\n{hit.content}") for hit in hits]
        modes = self.capability_modes
        started = perf_counter() if modes is not None else None
        try:
            screening = policy.screen(items)
        except Exception as exc:
            if started is not None:
                state.untrusted_content = {
                    "mode": (modes or {}).get("untrusted_content", "off"),
                    "error": "timeout" if isinstance(exc, TimeoutError) else "exception",
                    "elapsed_ms": _elapsed_ms(started),
                    "input_chars": sum(len(text) for _, text in items),
                }
            raise
        state.untrusted_content = screening.as_dict()
        if started is not None:
            state.untrusted_content.update(
                elapsed_ms=_elapsed_ms(started),
                input_chars=sum(len(text) for _, text in items),
            )
        return screening

    async def _grounded_answer(
        self,
        query: str,
        trace: RetrievalTrace,
        decision: EvidenceDecision,
        *,
        stages: StageLog,
        state: _RequestState,
    ) -> _GeneratedOutcome:
        constrained = constrained_query(query, trace.final_results)
        if self.orchestrator is None:
            return self._extractive_answer(query, trace, decision, stages, constrained)
        citation_by_chunk = {citation.chunk_id: citation for citation in decision.citations}
        eligible_hits = [hit for hit in trace.final_results if hit.chunk_id in citation_by_chunk]
        context_packing_started = perf_counter()
        policy = self.untrusted_content
        boundary: str | None = None
        screening: ContextScreening | None = None
        generation_prompt = self.prompt
        if policy is not None and policy.active:
            screening = self._screen_context(policy, eligible_hits, state)
            quarantined = set(screening.quarantined_chunk_ids)
            if quarantined:
                eligible_hits = [hit for hit in eligible_hits if hit.chunk_id not in quarantined]
                citation_by_chunk = {
                    chunk_id: citation
                    for chunk_id, citation in citation_by_chunk.items()
                    if chunk_id not in quarantined
                }
                if not eligible_hits:
                    stages.refuse(
                        Stage.EVIDENCE_SELECTION,
                        "untrusted_context_quarantined",
                        quarantined_count=len(quarantined),
                    )
                    return self._generated_refusal(
                        "untrusted_context_quarantined",
                        stage_timings={"context_packing": _elapsed_ms(context_packing_started)},
                        selected_context_chunk_ids=(),
                    )
            if policy.enforcing:
                boundary = new_boundary()
                generation_prompt = policy.system_prompt(boundary)
        answer_context = [_hit_payload(hit) for hit in eligible_hits]
        if boundary is not None:
            answer_context = assemble_spotlighted_context(answer_context, boundary, screening)
        selected_context_chunk_ids = tuple(hit.chunk_id for hit in eligible_hits)
        answer_stage_timings = {"context_packing": _elapsed_ms(context_packing_started)}
        state.selected_context_chunk_ids = selected_context_chunk_ids
        direct_llm_started = perf_counter()
        stages.start(Stage.GENERATION)
        try:
            generated = await self.orchestrator.generate_answer(
                query=query,
                context=answer_context,
                prompt=generation_prompt,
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
            stages.refuse(
                Stage.GENERATION,
                "model_output_invalid",
                category=FailureCategory.GENERATION_ERROR,
                error_type=type(exc).__name__,
                context_count=len(selected_context_chunk_ids),
            )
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
        state.generated_answer = generated.answer
        if generated.refusal:
            reason = generated.refusal_reason or "model_refusal"
            usage, cost = _result_usage(generated)
            # The model's free-text refusal reason is kept in the trace
            # answer; the stage reason is the fixed code.
            stages.refuse(
                Stage.GENERATION,
                "model_refusal",
                context_count=len(selected_context_chunk_ids),
            )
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
        stages.record(
            Stage.GENERATION,
            StageStatus.OK,
            mode="llm",
            context_count=len(selected_context_chunk_ids),
        )
        citation_validation_started = perf_counter()
        usage, cost = _result_usage(generated)
        state.token_usage_json = usage
        pipeline = AnswerPipeline(
            service=self,
            state=state,
            stages=stages,
            generated=generated,
            eligible=citation_by_chunk,
            policy=policy,
            boundary=boundary,
            timings=answer_stage_timings,
            started=citation_validation_started,
            usage=usage,
            cost=cost,
            cited_ids=tuple(dict.fromkeys(generated.cited_chunk_ids)),
        )
        return await pipeline.run(query, trace, decision, constrained=constrained)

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
                outcome=result.outcome,
                failure_stage=result.failure_stage,
                failure_category=result.failure_category,
                failure_reason=result.failure_reason,
                request_id=result.request_id,
                stage_status_json=with_capabilities(
                    result.stage_status,
                    self.capability_modes,
                    self.recorder,
                    result.untrusted_content,
                    result.shadow_verification,
                ),
            )
        )
        await self.repository.commit()

    async def _persist_failure(
        self,
        query: str,
        started: float,
        stages: StageLog,
        state: _RequestState,
        request_id: str | None,
    ) -> None:
        """Best-effort trace for a request that raised.

        Never raises: a failure here must not mask the original exception.
        Stores only code-authored identifiers (see app.rag.outcome).
        """

        retrieval = state.retrieval_trace
        total_latency_ms = round((perf_counter() - started) * 1000)
        stage_timings = dict(state.stage_timings_ms)
        stage_timings["total"] = float(total_latency_ms)
        evidence = state.evidence_sufficiency
        evidence_payload: dict[str, Any] = evidence.as_dict() if evidence is not None else {}
        evidence_payload.update(
            {
                "status": "error",
                "selected_context_chunk_ids": list(state.selected_context_chunk_ids),
                "generated_answer": state.generated_answer,
            }
        )
        try:
            rollback = getattr(self.repository, "rollback", None)
            if callable(rollback):
                await rollback()
            await self.repository.add_trace(
                QueryTrace(
                    trace_id=retrieval.trace_id if retrieval is not None else str(uuid.uuid4()),
                    user_query=query,
                    query_type=state.query_type,
                    parsed_filters_json=state.filters,
                    bm25_results_json=_hits_payload(retrieval.bm25_results if retrieval else ()),
                    vector_results_json=_hits_payload(
                        retrieval.vector_results if retrieval else ()
                    ),
                    fusion_results_json=_hits_payload(
                        retrieval.fusion_results if retrieval else ()
                    ),
                    rerank_results_json=_hits_payload(
                        retrieval.rerank_results if retrieval else ()
                    ),
                    rerank_metadata_json=(retrieval.rerank_metadata if retrieval else {}),
                    final_context_json=_hits_payload(retrieval.final_results if retrieval else ()),
                    stage_timings_json=stage_timings,
                    prompt_version=self.prompt_version,
                    prompt_snapshot_json={
                        "version": self.prompt_version,
                        "mode": "llm" if self.orchestrator is not None else "extractive",
                    },
                    evidence_decision_json=evidence_payload,
                    model_name=(
                        self.orchestrator.model_name
                        if self.orchestrator is not None
                        else "extractive-grounded-v1"
                    ),
                    answer=None,
                    citations_json=[],
                    refusal=False,
                    latency_ms=total_latency_ms,
                    token_usage_json=state.token_usage_json
                    or {"measurement": "not_available", "cost_measurement": "not_available"},
                    cost=Decimal("0"),
                    outcome=Outcome.ERROR.value,
                    failure_stage=(
                        stages.terminal_stage.value if stages.terminal_stage is not None else None
                    ),
                    failure_category=(
                        stages.terminal_category.value
                        if stages.terminal_category is not None
                        else None
                    ),
                    failure_reason=stages.terminal_reason,
                    request_id=request_id,
                    stage_status_json=with_capabilities(
                        stages.as_dict(),
                        self.capability_modes,
                        self.recorder,
                        state.untrusted_content,
                        None,
                    ),
                )
            )
            await self.repository.commit()
        except Exception as persist_exc:  # pragma: no cover - exercised via stub failures
            _logger.warning(
                "chat_failure_trace_not_persisted",
                error_type=type(persist_exc).__name__,
                failure_stage=(
                    stages.terminal_stage.value if stages.terminal_stage is not None else None
                ),
            )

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
                "shadow_verification": result.shadow_verification,
            }
        )
        if result.untrusted_content is not None:
            payload["untrusted_content"] = {
                key: value
                for key, value in result.untrusted_content.items()
                if key not in ("elapsed_ms", "input_chars")
            }
        return payload


@dataclass(slots=True, kw_only=True)
class AnswerPipeline:
    """One generated answer. Each gate must succeed before the next one runs."""

    service: ChatService
    state: _RequestState
    stages: StageLog
    generated: AnswerResult
    eligible: dict[str, Citation]
    policy: UntrustedContentPolicy | None
    boundary: str | None
    timings: dict[str, float]
    started: float
    usage: dict[str, Any]
    cost: Decimal
    cited_ids: tuple[str, ...]

    async def run(
        self, query: str, trace: RetrievalTrace, decision: EvidenceDecision, *, constrained: bool
    ) -> _GeneratedOutcome:
        self.stages.start(Stage.CITATION_VALIDATION)
        if not _citations_cover_context(query, decision.citations, self.eligible, self.cited_ids):
            return self._refuse(
                Stage.CITATION_VALIDATION,
                "model_citation_invalid",
                cited_count=len(self.cited_ids),
                unknown_count=sum(cid not in self.eligible for cid in self.cited_ids),
            )
        citations = tuple(self.eligible[cid] for cid in self.cited_ids)
        self.stages.record(Stage.CITATION_VALIDATION, StageStatus.OK, cited_count=len(citations))
        safety = self._check_output(citations)
        if isinstance(safety, _GeneratedOutcome):
            return safety
        request = self._verification_input(query, trace, constrained)
        return await self._verify(request, citations, safety)

    def _refuse(
        self, stage: Stage, reason: str, report: OutputSafetyReport | None = None, **details: Any
    ) -> _GeneratedOutcome:
        self.stages.refuse(stage, reason, **details)
        self.timings["citation_validation"] = _elapsed_ms(self.started)
        return self.service._generated_refusal(
            reason,
            stage_timings=self.timings,
            selected_context_chunk_ids=self.state.selected_context_chunk_ids,
            generated_answer=self.generated.answer,
            generated_cited_chunk_ids=self.cited_ids,
            token_usage_json=self.usage,
            cost=self.cost,
            output_safety=report,
        )

    def _check_output(
        self, citations: tuple[Citation, ...]
    ) -> OutputSafetyReport | _GeneratedOutcome:
        self.stages.start(Stage.OUTPUT_SAFETY)
        if self.policy is not None and self.boundary is not None:
            inspection = self.policy.inspect_output(self.generated.answer, self.boundary)
            if self.state.untrusted_content is not None:
                self.state.untrusted_content["output_inspection"] = list(inspection.kinds)
            if not inspection.safe:
                return self._refuse(
                    Stage.OUTPUT_SAFETY,
                    "untrusted_instruction_in_output",
                    violation_kinds=list(inspection.kinds),
                )
        report = inspect_model_output(self.generated.answer, (c.url for c in citations))
        if not report.safe:
            return self._refuse(
                Stage.OUTPUT_SAFETY,
                "unsafe_model_output",
                report,
                violation_kinds=list(report.kinds),
            )
        self.stages.record(Stage.OUTPUT_SAFETY, StageStatus.OK)
        return report

    def _verification_input(
        self, query: str, trace: RetrievalTrace, constrained: bool
    ) -> VerificationInput:
        # The citation list follows model order. Verification follows retrieval
        # order and sees only the visible quote on constrained queries.
        cited = set(self.cited_ids)
        hits = tuple(
            replace(hit, content=self.eligible[hit.chunk_id].quote) if constrained else hit
            for hit in trace.final_results
            if hit.chunk_id in cited
        )
        self.stages.start(Stage.ANSWER_VALIDATION)
        return VerificationInput(query=query, answer=self.generated.answer, cited_hits=hits)

    async def _verify(
        self,
        request: VerificationInput,
        citations: tuple[Citation, ...],
        safety: OutputSafetyReport,
    ) -> _GeneratedOutcome:
        primary = await self.service.answer_verifier.verify(request)
        support = _verification_decision(primary, self.cited_ids)
        shadow = await self._shadow(request, primary)
        self.timings["citation_validation"] = _elapsed_ms(self.started)
        if support.sufficient:
            self.stages.record(Stage.ANSWER_VALIDATION, StageStatus.OK, verifier=primary.verifier)
        else:
            self.stages.refuse(
                Stage.ANSWER_VALIDATION,
                support.reason,
                verifier=primary.verifier,
                unsupported_aspects=len(support.unsupported_aspects),
            )
        return _GeneratedOutcome(
            answer=(
                self.generated.answer
                if support.sufficient
                else self.service._refusal_text((support.reason,))
            ),
            citations=citations if support.sufficient else (),
            refusal=not support.sufficient,
            refusal_reasons=() if support.sufficient else (support.reason,),
            token_usage_json=self.usage,
            cost=self.cost,
            answer_support_validated=support.sufficient,
            answer_validation_decision=support,
            stage_timings=self.timings,
            generated_answer=self.generated.answer,
            generated_cited_chunk_ids=self.cited_ids,
            selected_context_chunk_ids=self.state.selected_context_chunk_ids,
            output_safety=safety,
            shadow_verification=shadow,
        )

    async def _shadow(
        self, request: VerificationInput, primary: VerificationResult
    ) -> dict[str, Any] | None:
        if not self.service.shadow_verifiers:
            return None
        return await run_shadow_verifiers(
            self.service.shadow_verifiers,
            request,
            primary,
            timeout_seconds=self.service.shadow_timeout_seconds,
        )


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


def _record_retrieval_stages(stages: StageLog, trace: RetrievalTrace) -> None:
    stages.record(
        Stage.RETRIEVAL,
        StageStatus.OK,
        mode=trace.mode.value,
        bm25_count=len(trace.bm25_results),
        vector_count=len(trace.vector_results),
        fused_count=len(trace.fusion_results),
        final_count=len(trace.final_results),
        warnings=list(trace.warnings),
    )
    metadata = trace.rerank_metadata
    failed_open = [
        warning for warning in trace.warnings if warning.startswith("rerank_failed_open")
    ]
    if failed_open:
        stages.record(
            Stage.RERANK,
            StageStatus.DEGRADED,
            reason=str(metadata.get("error_code") or "rerank_failed_open"),
            provider=metadata.get("provider"),
        )
    elif metadata.get("applied"):
        stages.record(
            Stage.RERANK,
            StageStatus.OK,
            provider=metadata.get("provider"),
            reranked_count=metadata.get("reranked_count"),
        )
    else:
        reason = (
            "rerank_provider_disabled"
            if "rerank_provider_disabled" in trace.warnings
            else ("no_candidates" if not trace.fusion_results else f"mode_{trace.mode.value}")
        )
        stages.record(Stage.RERANK, StageStatus.SKIPPED, reason=reason)


def _verification_decision(
    result: VerificationResult, cited_ids: tuple[str, ...]
) -> EvidenceSufficiencyDecision:
    if result.decision is not None:
        return result.decision
    return EvidenceSufficiencyDecision(
        result.accepted,
        1.0 if result.accepted else 0.0,
        result.reason,
        cited_ids if result.accepted else (),
        (),
    )


def _single_publication(
    query: str, trace: RetrievalTrace, hits: Sequence[RetrievalHit]
) -> PublicationScope | None:
    analysis = trace.analysis
    if analysis.original_query != query or analysis.applied_filters:
        return None
    if len(hits) != 1 or list(trace.final_results) != list(hits):
        return None
    return analysis._scope


def _instruction_in_citation(citation: Citation) -> bool:
    """Recognize bracketed role headers as separate lines in quoted documents."""
    text = f"{citation.title}\n{citation.quote}".replace("【", "\n").replace("[", "\n")
    result = screen_text(text)
    return result.suspicious or "role_line_prefix" in result.kinds


def _citations_cover_context(
    query: str,
    originals: tuple[Citation, ...],
    eligible: dict[str, Citation],
    cited: tuple[str, ...],
) -> bool:
    """Reject unknown citations and prevent a generator from omitting a qualifying chunk."""
    if not cited or any(cid not in eligible for cid in cited):
        return False
    return not scope_requested(predicate(query)) or all(
        c.chunk_id in cited or not separate_qualification(c.quote) for c in originals
    )
