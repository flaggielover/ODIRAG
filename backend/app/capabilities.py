"""Phase 6 configuration only. A requested mode is not proof of execution."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field
from pydantic_settings import BaseSettings

Mode = Literal["off", "shadow", "enforce"]
AcceptanceId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")]
CAPABILITIES = (
    "claim_verification",
    "adaptive_retrieval",
    "policy_enrichment",
    "nli",
    "untrusted_content",
)


class CapabilitySettings(BaseSettings):
    claim_verification_mode: Mode = "off"
    claim_verification_acceptance_id: AcceptanceId | None = None
    claim_verification_judge_provider: Literal["none", "direct_llm"] = "none"
    claim_verification_judge_max_calls: int = Field(8, ge=1, le=8)
    claim_verification_timeout_ms: int = Field(150, ge=1, le=150)
    claim_verification_max_chars: int = Field(24000, ge=1, le=24000)
    claim_verification_workers: int = Field(4, ge=1, le=4)

    nli_mode: Mode = "off"
    nli_acceptance_id: AcceptanceId | None = None
    nli_model: Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")] | None = None
    nli_device: Literal["cpu", "cuda"] = "cpu"
    nli_max_pairs: int = Field(64, ge=1, le=64)

    adaptive_retrieval_mode: Mode = "off"
    adaptive_retrieval_acceptance_id: AcceptanceId | None = None
    adaptive_retrieval_max_calls: int = Field(3, ge=1, le=3)
    adaptive_retrieval_latency_budget_ms: int = Field(400, ge=1, le=400)
    adaptive_retrieval_final_k: int = Field(5, ge=1, le=15)

    policy_enrichment_mode: Mode = "off"
    policy_enrichment_acceptance_id: AcceptanceId | None = None
    policy_enrichment_as_of: date | None = None
    policy_enrichment_timeout_ms: int = Field(20, ge=1, le=20)
    untrusted_content_mode: Literal["off", "observe", "enforce"] = "off"
    untrusted_content_acceptance_id: AcceptanceId | None = None

    def capability_modes(self) -> dict[str, str]:
        return {name: getattr(self, f"{name}_mode") for name in CAPABILITIES}

    def validate_modes(self, environment: str) -> None:
        for name, mode in self.capability_modes().items():
            if mode != "enforce":
                continue
            if not getattr(self, f"{name}_acceptance_id"):
                raise ValueError(f"{name}_acceptance_id required for enforce")
            if environment != "staging":
                raise ValueError("Phase 6 enforce requires staging")
        if self.nli_mode != "off" and self.nli_model is None:
            raise ValueError("nli_model is required for NLI")

    def runtime_modes(self) -> dict[str, str]:
        modes = self.capability_modes()
        for name, mode in modes.items():
            if name != "untrusted_content" and mode == "enforce":
                raise ValueError(f"{name} enforce not integrated")
        return modes
