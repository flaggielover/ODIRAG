"""Answer verification strategies (primary + shadow)."""

from app.rag.verification.base import (
    AnswerVerifier,
    Claim,
    ClaimCheck,
    ClaimVerdict,
    ClaimVerdictLabel,
    EntailmentScores,
    NLIBackend,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.composite import CompositeAnswerVerifier
from app.rag.verification.lexical import LexicalAnswerVerifier
from app.rag.verification.shadow import run_shadow_verifiers

__all__ = [
    "AnswerVerifier",
    "Claim",
    "ClaimCheck",
    "ClaimVerdict",
    "ClaimVerdictLabel",
    "CompositeAnswerVerifier",
    "EntailmentScores",
    "LexicalAnswerVerifier",
    "NLIBackend",
    "VerificationInput",
    "VerificationResult",
    "run_shadow_verifiers",
]
