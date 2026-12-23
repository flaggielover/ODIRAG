"""Bounded telemetry shared by the request trace and per-app collectors."""

from __future__ import annotations

from typing import Any, Literal

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from pydantic import BaseModel, ConfigDict, Field

from app.capabilities import CAPABILITIES

Name = Literal[
    "claim_verification",
    "adaptive_retrieval",
    "nli",
    "policy_enrichment",
    "untrusted_content",
    "legacy_verification",
]


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False, strict=True)
    capability: Name
    mode: Literal["off", "shadow", "observe", "enforce"]
    executed: bool = False
    latency_ms: float = Field(0, ge=0)
    calls: int = Field(0, ge=0)
    judge_calls: int = Field(0, ge=0, le=8)
    characters: int = Field(0, ge=0)
    tokens: int = Field(0, ge=0)
    outcome: Literal["off", "skipped", "unavailable", "accepted", "rejected", "screened", "flagged"]
    error: Literal["timeout", "exception", "budget", "version_mismatch"] | None = None
    disagreement: bool = False


class CapabilityMetrics:
    def __init__(self, registry: CollectorRegistry):
        self.state = Gauge(
            "odirag_capability_state",
            "Effective runtime mode",
            ["capability", "mode"],
            registry=registry,
        )
        self.requests = Counter(
            "odirag_capability_requests_total",
            "Capability observations",
            ["capability", "mode", "outcome"],
            registry=registry,
        )
        self.duration = Histogram(
            "odirag_capability_latency_seconds",
            "Executed capability duration",
            ["capability", "mode"],
            registry=registry,
        )
        self.errors = Counter(
            "odirag_capability_errors_total",
            "Degradation by class",
            ["capability", "error"],
            registry=registry,
        )
        self.judge = Counter("odirag_judge_calls_total", "Observed judge calls", registry=registry)
        self.disagreements = Counter(
            "odirag_shadow_disagreement_total",
            "Shadow decisions differing from primary",
            ["capability"],
            registry=registry,
        )

    def configure(self, requested: dict[str, str]) -> None:
        for name in CAPABILITIES:
            effective = requested[name] if name == "untrusted_content" else "off"
            for mode in ("off", "observe", "shadow", "enforce"):
                self.state.labels(name, mode).set(int(mode == effective))

    def record(self, item: Observation) -> None:
        name = item.capability
        self.requests.labels(name, item.mode, item.outcome).inc()
        if item.error:
            self.errors.labels(name, item.error).inc()
        if not item.executed:
            return
        self.duration.labels(name, item.mode).observe(item.latency_ms / 1000)
        self.judge.inc(item.judge_calls)
        if item.mode == "shadow" and item.disagreement and item.error is None:
            self.disagreements.labels(name).inc()


def _verification(data: dict[str, Any]) -> list[Observation]:
    if data.get("skipped"):
        return [
            Observation(
                capability="legacy_verification",
                mode="shadow",
                outcome="skipped",
                error="budget",
                characters=data["input_chars"],
            )
        ]
    return [_decision(r) for r in data["results"]]


def _decision(row: dict[str, Any]) -> Observation:
    error = row.get("error")
    return Observation(
        capability="legacy_verification",
        mode="shadow",
        executed=True,
        calls=1,
        latency_ms=row["latency_ms"],
        outcome="unavailable" if error else "accepted" if row["accepted"] else "rejected",
        error=(
            ("timeout" if str(error).startswith("TimeoutError:") else "exception")
            if error
            else None
        ),
        disagreement=row.get("agrees_with_primary") is False and not error,
    )


def observations(
    modes: dict[str, str], screen: dict[str, Any] | None, shadow: dict[str, Any] | None
) -> list[Observation]:
    rows = []
    for name in CAPABILITIES:
        mode = modes.get(name, "off")
        if name == "untrusted_content" and screen:
            rows.append(
                Observation(
                    capability="untrusted_content",
                    mode=screen["mode"],
                    calls=1,
                    executed=True,
                    latency_ms=screen["elapsed_ms"],
                    characters=screen["input_chars"],
                    outcome=(
                        "unavailable"
                        if screen.get("error")
                        else "flagged" if screen["suspicious"] else "screened"
                    ),
                    error=screen.get("error"),
                )
            )
        else:
            rows.append(
                Observation.model_validate(
                    dict(capability=name, mode=mode, outcome="off" if mode == "off" else "skipped")
                )
            )
    if shadow:
        rows.extend(_verification(shadow))
    return rows


def annotate(
    payload: dict[str, Any],
    modes: dict[str, str] | None,
    recorder: object,
    screen: dict[str, Any] | None,
    shadow: dict[str, Any] | None,
) -> dict[str, Any]:
    if modes is None:
        return payload
    try:
        rows = observations(modes, screen, shadow)
        payload["capabilities"] = [row.model_dump() for row in rows]
        metrics = getattr(recorder, "capabilities", None)
        if metrics:
            for row in rows:
                metrics.record(row)
    except Exception:
        # Telemetry must never change a decision or displace the original error.
        payload.setdefault("capabilities", [])
    return payload


def with_capabilities(
    stages: dict[str, Any],
    modes: dict[str, str] | None,
    recorder: object,
    screen: dict[str, Any] | None,
    shadow: dict[str, Any] | None,
) -> dict[str, Any]:
    if modes is None:
        return stages
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in annotate({}, modes, recorder, screen, shadow)["capabilities"]:
        grouped.setdefault(row["capability"], []).append(row)
    return {
        **stages,
        "capabilities": {
            "version": 1,
            "status": "ok" if grouped else "error",
            "by_name": grouped,
        },
    }


def read_stage(stage: object) -> list[Observation]:
    if not isinstance(stage, dict) or stage.get("version") != 1:
        return []
    groups = stage.get("by_name")
    if not isinstance(groups, dict):
        return []
    rows = []
    for name, entries in groups.items():
        if not isinstance(entries, list):
            return []
        for entry in entries:
            try:
                row = Observation.model_validate(entry)
            except ValueError:
                return []
            if row.capability != name:
                return []
            rows.append(row)
    return rows
