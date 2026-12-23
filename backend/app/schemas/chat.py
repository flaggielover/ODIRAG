from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.capability_trace import Observation, read_stage
from app.router import QueryType


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    filters: dict[str, Any] = Field(default_factory=dict)


class CitationResponse(BaseModel):
    document_id: str
    chunk_id: str
    title: str
    source: str
    publication_date: str | None
    url: str
    page: int | None
    quote: str


class EvidenceSufficiencyResponse(BaseModel):
    sufficient: bool
    confidence: float = Field(ge=0, le=1)
    reason: str
    supported_chunk_ids: list[str]
    unsupported_aspects: list[str]


class ChatResponse(BaseModel):
    trace_id: str
    query_type: QueryType
    answer: str
    refusal: bool
    refusal_reasons: list[str]
    conflicts: list[str]
    outdated: list[str]
    citations: list[CitationResponse]
    filters: dict[str, Any]
    structured_count: int | None
    evidence_sufficiency: EvidenceSufficiencyResponse | None


class QueryTraceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trace_id: str
    user_query: str
    query_type: str
    parsed_filters_json: dict[str, Any]
    bm25_results_json: list[dict[str, Any]]
    vector_results_json: list[dict[str, Any]]
    fusion_results_json: list[dict[str, Any]]
    rerank_results_json: list[dict[str, Any]]
    rerank_metadata_json: dict[str, Any]
    final_context_json: list[dict[str, Any]]
    stage_timings_json: dict[str, float]
    prompt_version: str | None
    prompt_snapshot_json: dict[str, Any]
    evidence_decision_json: dict[str, Any]
    model_name: str | None
    answer: str | None
    citations_json: list[dict[str, Any]]
    refusal: bool
    latency_ms: int
    token_usage_json: dict[str, Any]
    cost: Decimal
    created_at: datetime
    outcome: str | None = None
    failure_stage: str | None = None
    failure_category: str | None = None
    failure_reason: str | None = None
    request_id: str | None = None
    stage_status_json: dict[str, Any] = Field(default_factory=dict)
    capabilities: list[Observation] = Field(default_factory=list)

    @classmethod
    def for_viewer(cls, trace: object, *, admin: bool) -> QueryTraceResponse:
        response = cls.model_validate(trace)
        response.evidence_decision_json.pop("capabilities", None)
        stage = response.stage_status_json.pop("capabilities", None)
        if admin:
            response.capabilities = read_stage(stage)
        return response


class TraceFailureBucket(BaseModel):
    failure_category: str | None
    failure_stage: str | None = None
    failure_reason: str | None = None
    count: int


class TraceFailureSummaryResponse(BaseModel):
    total: int
    since: datetime | None
    by_outcome: dict[str, int]
    by_category: list[TraceFailureBucket]
    top_reasons: list[TraceFailureBucket]
