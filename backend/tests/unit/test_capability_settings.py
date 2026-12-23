import pytest
from pydantic import ValidationError

from app.config import Settings

NAMES = (
    "claim_verification",
    "adaptive_retrieval",
    "policy_enrichment",
    "nli",
    "untrusted_content",
)
STAGE = dict(
    environment="staging",
    bootstrap_admin=False,
    jwt_secret_key="a" * 40,
    cors_origins=["https://localhost"],
)


@pytest.mark.parametrize("name", NAMES)
def test_modes_are_explicit_and_independent(name, monkeypatch):
    key = f"ODIRAG_{name.upper()}_MODE"
    assert Settings(_env_file=None).capability_modes() == dict.fromkeys(NAMES, "off")
    mode = "observe" if name == "untrusted_content" else "shadow"
    monkeypatch.setenv("ODIRAG_NLI_MODEL", "local-eval")
    monkeypatch.setenv(key, mode)
    assert Settings(_env_file=None).capability_modes()[name] == mode
    monkeypatch.setenv(key, "enabled")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("name", NAMES)
def test_enforce_requires_own_id_and_staging(name, monkeypatch):
    monkeypatch.setenv("ODIRAG_NLI_MODEL", "local-eval")
    monkeypatch.setenv(f"ODIRAG_{name.upper()}_MODE", "enforce")
    marker = f"ODIRAG_{name.upper()}_ACCEPTANCE_ID"
    with pytest.raises(ValidationError, match="acceptance_id"):
        Settings(_env_file=None, **STAGE)
    for invalid in (" ", "a\nb", "../x", "a" * 97):
        monkeypatch.setenv(marker, invalid)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **STAGE)
    monkeypatch.setenv(marker, "AC-2026-12.3")
    with pytest.raises(ValidationError, match="staging"):
        Settings(_env_file=None, **(STAGE | {"environment": "production"}))
    settings = Settings(_env_file=None, **STAGE)
    assert settings.capability_modes()[name] == "enforce"
    if name != "untrusted_content":
        from app.runtime import build_application_runtime

        with pytest.raises(ValueError, match="not integrated"):
            build_application_runtime(settings)


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("adaptive_retrieval_max_calls", 4),
        ("adaptive_retrieval_latency_budget_ms", 401),
        ("adaptive_retrieval_final_k", 0),
        ("nli_max_pairs", 65),
        ("policy_enrichment_timeout_ms", 21),
        ("claim_verification_judge_max_calls", 9),
        ("claim_verification_max_chars", 24001),
        ("policy_enrichment_as_of", "2023-02-29"),
        ("nli_mode", "shadow"),
    ],
)
def test_invalid_capability_budget(key, bad):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{key: bad})
