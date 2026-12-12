"""Policy intelligence (experimental, ODIRAG 2.0 Phase 5).

Evidence-bound extraction of policy metadata (dates, versions, issuers,
relations), temporal status and as-of reasoning, multi-document comparison and
conflict detection. Nothing here is wired into the production answer path:
``PolicyIntelligenceConfig.enabled`` is ``False`` by default and the package is
used by offline experiments and tests only.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.policy_intelligence.asof import AsOf, AsOfKind, parse_as_of
from app.policy_intelligence.conflicts import FactConflict, detect_conflicts, identity_groups
from app.policy_intelligence.extraction import PolicyFactExtractor, normalize_title
from app.policy_intelligence.identity import Identity
from app.policy_intelligence.models import (
    EffectModality,
    Evidence,
    FactStatus,
    PolicyFact,
    PolicyRecord,
    PolicyRelation,
    RelationKind,
    RepealScope,
    TargetIdentity,
)
from app.policy_intelligence.temporal import (
    Comparison,
    PolicyKnowledgeBase,
    StatusAssessment,
    TemporalStatus,
)


@dataclass(frozen=True, slots=True)
class PolicyIntelligenceConfig:
    enabled: bool = False  # experimental: never changes production answers by default


__all__ = [
    "AsOf",
    "AsOfKind",
    "Comparison",
    "EffectModality",
    "Evidence",
    "FactConflict",
    "FactStatus",
    "Identity",
    "PolicyFact",
    "PolicyFactExtractor",
    "PolicyIntelligenceConfig",
    "PolicyKnowledgeBase",
    "PolicyRecord",
    "PolicyRelation",
    "RelationKind",
    "RepealScope",
    "StatusAssessment",
    "TargetIdentity",
    "TemporalStatus",
    "detect_conflicts",
    "identity_groups",
    "normalize_title",
    "parse_as_of",
]
