from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.config import Settings
from app.dependencies import (
    AdminUser,
    CurrentUser,
    DatabaseSession,
    get_app_settings,
    get_application_runtime,
)
from app.errors import AppError, NotFoundError
from app.rag import GroundingService
from app.rag.outcome import FailureCategory, Outcome
from app.repositories.chat import ChatRepository
from app.repositories.observability import ObservabilityRepository
from app.router import QueryRouter, QueryType
from app.runtime import ApplicationRuntime
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    CitationResponse,
    EvidenceSufficiencyResponse,
    QueryTraceResponse,
    TraceFailureSummaryResponse,
)
from app.schemas.observability import AnswerLineageResponse
from app.services.chat import ChatAnswer, ChatService
from app.services.observability import LineageService
from app.services.starters import StarterCache, StarterPage

router = APIRouter(prefix="/chat", tags=["chat"])


def get_chat_service(
    session: DatabaseSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
    runtime: Annotated[ApplicationRuntime, Depends(get_application_runtime)],
) -> ChatService:
    return ChatService(
        ChatRepository(session),
        QueryRouter(),
        runtime.retrieval_engine(session),
        runtime.evidence_sufficiency_gate,
        GroundingService(
            minimum_hits=settings.grounding_minimum_hits,
            minimum_score=settings.grounding_minimum_score,
            require_official_source=settings.grounding_require_official_source,
            refuse_on_conflict=settings.grounding_refuse_on_conflict,
        ),
        orchestrator=runtime.llm_orchestrator,
        prompt=runtime.grounded_answer_prompt,
        prompt_version=runtime.grounded_answer_prompt_version,
        recorder=runtime.observability_recorder,
        capability_modes=runtime.requested_capability_modes,
        shadow_verifiers=runtime.answer_shadow_verifiers,
        shadow_timeout_seconds=runtime.answer_shadow_timeout_seconds,
        untrusted_content=runtime.untrusted_content_policy,
    )


ChatServiceDependency = Annotated[ChatService, Depends(get_chat_service)]


def get_lineage_service(session: DatabaseSession) -> LineageService:
    return LineageService(ObservabilityRepository(session))


LineageServiceDependency = Annotated[LineageService, Depends(get_lineage_service)]


@router.post("", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    request: Request,
    _user: CurrentUser,
    service: ChatServiceDependency,
) -> ChatResponse:
    request_id = getattr(request.state, "request_id", None)
    try:
        result = await service.answer(
            payload.query,
            explicit_filters=payload.filters,
            request_id=str(request_id)[:64] if request_id is not None else None,
        )
    except ValueError as exc:
        raise AppError("INVALID_CHAT_REQUEST", str(exc), status_code=422) from exc
    return _response(result)


@router.get("/starters")
async def chat_starters(
    request: Request, response: Response, _admin: AdminUser, session: DatabaseSession
) -> StarterPage:
    response.headers["Cache-Control"] = "private, no-store"
    cache: StarterCache = request.app.state.starters
    return await cache.read(session)


@router.get("/traces", response_model=list[QueryTraceResponse])
async def chat_traces(
    _user: CurrentUser,
    service: ChatServiceDependency,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    query_type: Annotated[QueryType | None, Query()] = None,
    refusal: Annotated[bool | None, Query()] = None,
    outcome: Annotated[Outcome | None, Query()] = None,
    failure_category: Annotated[FailureCategory | None, Query()] = None,
) -> list[QueryTraceResponse]:
    traces = await service.list_traces(
        limit=limit,
        query_type=query_type.value if query_type is not None else None,
        refusal=refusal,
        outcome=outcome.value if outcome is not None else None,
        failure_category=failure_category.value if failure_category is not None else None,
    )
    return [QueryTraceResponse.for_viewer(trace, admin=_user.is_superuser) for trace in traces]


@router.get("/traces/failure-summary", response_model=TraceFailureSummaryResponse)
async def chat_trace_failure_summary(
    _user: CurrentUser,
    service: ChatServiceDependency,
    since: Annotated[datetime | None, Query()] = None,
) -> TraceFailureSummaryResponse:
    summary = await service.failure_summary(since=since)
    return TraceFailureSummaryResponse(since=since, **summary)


@router.get("/traces/{trace_id}", response_model=QueryTraceResponse)
async def chat_trace(
    trace_id: str,
    _user: CurrentUser,
    service: ChatServiceDependency,
) -> QueryTraceResponse:
    trace = await service.get_trace(trace_id)
    if trace is None:
        raise NotFoundError("Query trace", trace_id)
    return QueryTraceResponse.for_viewer(trace, admin=_user.is_superuser)


@router.get("/traces/{trace_id}/lineage", response_model=AnswerLineageResponse)
async def chat_trace_lineage(
    trace_id: str,
    _user: CurrentUser,
    service: LineageServiceDependency,
) -> AnswerLineageResponse:
    return await service.answer_lineage(trace_id)


def _response(result: ChatAnswer) -> ChatResponse:
    return ChatResponse(
        trace_id=result.trace_id,
        query_type=result.query_type,
        answer=result.answer,
        refusal=result.refusal,
        refusal_reasons=list(result.refusal_reasons),
        conflicts=list(result.conflicts),
        outdated=list(result.outdated),
        citations=[
            CitationResponse(
                document_id=citation.document_id,
                chunk_id=citation.chunk_id,
                title=citation.title,
                source=citation.source,
                publication_date=citation.publication_date,
                url=citation.url,
                page=citation.page,
                quote=citation.quote,
            )
            for citation in result.citations
        ],
        filters=result.filters,
        structured_count=result.structured_count,
        evidence_sufficiency=(
            EvidenceSufficiencyResponse(**result.evidence_sufficiency.as_dict())
            if result.evidence_sufficiency is not None
            else None
        ),
    )
