from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.chat import get_chat_service
from app.config import Settings
from app.dependencies import (
    AdminUser,
    CurrentUser,
    DatabaseSession,
    get_app_settings,
    get_application_runtime,
)
from app.errors import AppError, NotFoundError
from app.repositories.evaluation import EvaluationRepository
from app.runtime import ApplicationRuntime, resolve_runtime_path
from app.schemas.evaluation import (
    EvaluationJobRequest,
    EvaluationMatrixRequest,
    EvaluationMatrixResponse,
    EvaluationResumeRequest,
    EvaluationRunRequest,
    EvaluationRunResponse,
)
from app.services.evaluation import (
    RESUMABLE_STATUSES,
    RUN_STATUS_QUEUED,
    ChatServiceFactory,
    EvaluationApplicationService,
    EvaluationConfigMismatchError,
)
from app.services.evaluation_dispatch import publish, queue_resume

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


def get_evaluation_service(
    session: DatabaseSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
    runtime: Annotated[ApplicationRuntime, Depends(get_application_runtime)],
) -> EvaluationApplicationService:
    return build_evaluation_service(session, settings, runtime)


def build_evaluation_service(
    session: AsyncSession,
    settings: Settings,
    runtime: ApplicationRuntime,
    *,
    chat_service_factory: ChatServiceFactory | None = None,
) -> EvaluationApplicationService:
    return EvaluationApplicationService(
        EvaluationRepository(session),
        get_chat_service(session, settings, runtime),
        artifact_root=resolve_runtime_path(settings.evaluation_artifact_dir),
        embedding_model=runtime.embedding_provider.model_name,
        rerank_model=getattr(runtime.rerank_provider, "model_name", None),
        default_retrieval_version="hybrid-rrf-rerank-v1",
        default_prompt_version=runtime.grounded_answer_prompt_version,
        chat_service_factory=chat_service_factory,
        stale_after_seconds=settings.evaluation_stale_after_seconds,
        live_bm25_index=lambda: runtime.bm25_index,
    )


EvaluationServiceDependency = Annotated[
    EvaluationApplicationService, Depends(get_evaluation_service)
]


@router.post("/run", response_model=EvaluationRunResponse)
async def run_evaluation(
    payload: EvaluationRunRequest,
    _admin: AdminUser,
    service: EvaluationServiceDependency,
) -> EvaluationRunResponse:
    try:
        run = await service.run(payload)
    except EvaluationConfigMismatchError as exc:
        raise AppError("EVALUATION_CONFIG_CHANGED", str(exc), status_code=409) from exc
    except ValueError as exc:
        raise AppError("INVALID_EVALUATION_REQUEST", str(exc), status_code=422) from exc
    return EvaluationRunResponse.model_validate(run)


@router.post("/jobs", response_model=EvaluationRunResponse, status_code=202)
async def submit_evaluation_job(
    payload: EvaluationJobRequest,
    background: BackgroundTasks,
    _admin: AdminUser,
    service: EvaluationServiceDependency,
) -> EvaluationRunResponse:
    """Queue an evaluation on the worker; poll GET /evaluations/{id} for progress."""

    run_request = EvaluationRunRequest.model_validate(
        payload.model_dump(exclude={"concurrency", "case_timeout_seconds", "max_attempts"})
    )
    options = payload.model_dump(include={"concurrency", "case_timeout_seconds", "max_attempts"})
    try:
        run = await service.create_run(
            run_request, status=RUN_STATUS_QUEUED, dispatch_options=options
        )
    except ValueError as exc:
        raise AppError("INVALID_EVALUATION_REQUEST", str(exc), status_code=422) from exc
    background.add_task(publish, run.id, 0, options)
    return EvaluationRunResponse.model_validate(run)


@router.post("/{run_id}/resume", response_model=EvaluationRunResponse, status_code=202)
async def resume_evaluation_job(
    run_id: int,
    payload: EvaluationResumeRequest,
    background: BackgroundTasks,
    _admin: AdminUser,
    service: EvaluationServiceDependency,
) -> EvaluationRunResponse:
    run = await service.get_run(run_id)
    if run is None:
        raise NotFoundError("Evaluation run", run_id)
    if run.status not in RESUMABLE_STATUSES:
        raise AppError(
            "EVALUATION_NOT_RESUMABLE",
            f"evaluation run in status {run.status!r} cannot be resumed",
            status_code=409,
        )
    options = payload.model_dump()
    generation = run.dispatch_generation + 1
    if not await queue_resume(service.repository.session, run, options):
        raise AppError("EVALUATION_NOT_RESUMABLE", "run changed during resume", status_code=409)
    background.add_task(publish, run.id, generation, options)
    return EvaluationRunResponse.model_validate(run)


@router.get("/deployment-config", response_model=dict[str, Any])
async def get_deployment_config(
    _admin: AdminUser,
    service: EvaluationServiceDependency,
) -> dict[str, Any]:
    """Pipeline snapshot a production-protocol run would be measured against."""

    return service.deployment_config()


@router.get("/compare", response_model=dict[str, Any])
async def compare_evaluations(
    _user: CurrentUser,
    service: EvaluationServiceDependency,
    baseline: Annotated[int, Query(ge=1)],
    candidate: Annotated[int, Query(ge=1)],
) -> dict[str, Any]:
    baseline_run = await service.get_run(baseline)
    if baseline_run is None:
        raise NotFoundError("Evaluation run", baseline)
    candidate_run = await service.get_run(candidate)
    if candidate_run is None:
        raise NotFoundError("Evaluation run", candidate)
    try:
        return await service.compare(baseline_run, candidate_run)
    except ValueError as exc:
        raise AppError("EVALUATIONS_NOT_COMPARABLE", str(exc), status_code=409) from exc


@router.post("/matrix", response_model=EvaluationMatrixResponse)
async def run_evaluation_matrix(
    payload: EvaluationMatrixRequest,
    _admin: AdminUser,
    service: EvaluationServiceDependency,
) -> EvaluationMatrixResponse:
    try:
        result = await service.run_matrix(payload)
    except ValueError as exc:
        raise AppError("INVALID_EVALUATION_REQUEST", str(exc), status_code=422) from exc
    return EvaluationMatrixResponse.model_validate(result)


@router.get("", response_model=list[EvaluationRunResponse])
async def list_evaluations(
    _user: CurrentUser,
    service: EvaluationServiceDependency,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[EvaluationRunResponse]:
    runs = await service.list_runs(limit=limit)
    return [EvaluationRunResponse.model_validate(run) for run in runs]


@router.get("/{run_id}", response_model=EvaluationRunResponse)
async def get_evaluation(
    run_id: int,
    _user: CurrentUser,
    service: EvaluationServiceDependency,
) -> EvaluationRunResponse:
    run = await service.get_run(run_id)
    if run is None:
        raise NotFoundError("Evaluation run", run_id)
    return EvaluationRunResponse.model_validate(run)


@router.get("/{run_id}/report", response_model=dict[str, Any])
async def get_evaluation_report(
    run_id: int,
    _user: CurrentUser,
    service: EvaluationServiceDependency,
) -> dict[str, Any]:
    run = await service.get_run(run_id)
    if run is None:
        raise NotFoundError("Evaluation run", run_id)
    try:
        return await service.report(run)
    except ValueError as exc:
        raise AppError("EVALUATION_REPORT_UNAVAILABLE", str(exc), status_code=409) from exc


@router.get("/{run_id}/config-diff", response_model=dict[str, Any])
async def get_evaluation_config_diff(
    run_id: int,
    _admin: AdminUser,
    service: EvaluationServiceDependency,
) -> dict[str, Any]:
    """Differences between the run's recorded pipeline and the current deployment."""

    run = await service.get_run(run_id)
    if run is None:
        raise NotFoundError("Evaluation run", run_id)
    return await service.config_diff(run)
