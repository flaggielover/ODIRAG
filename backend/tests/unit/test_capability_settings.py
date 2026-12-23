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


@pytest.mark.parametrize(
    ("name", "limit"),
    [
        ("claim_verification_judge_max_calls", 8),
        ("claim_verification_timeout_ms", 150),
        ("claim_verification_max_chars", 24000),
        ("claim_verification_workers", 4),
        ("nli_max_pairs", 64),
        ("adaptive_retrieval_max_calls", 3),
        ("adaptive_retrieval_latency_budget_ms", 400),
        ("adaptive_retrieval_final_k", 15),
        ("policy_enrichment_timeout_ms", 20),
    ],
)
def test_budget_boundaries_from_environment(monkeypatch, name, limit):
    key = f"ODIRAG_{name.upper()}"
    for value in (1, limit):
        monkeypatch.setenv(key, str(value))
        assert getattr(Settings(_env_file=None), name) == value
    for value in (0, limit + 1):
        monkeypatch.setenv(key, str(value))
        with pytest.raises(ValidationError, match=name):
            Settings(_env_file=None)


@pytest.mark.parametrize("environment", ["development", "test", "production"])
@pytest.mark.parametrize("name", NAMES)
def test_enforce_never_allowed_outside_staging(monkeypatch, name, environment):
    monkeypatch.setenv("ODIRAG_NLI_MODEL", "local-eval")
    monkeypatch.setenv(f"ODIRAG_{name.upper()}_MODE", "enforce")
    monkeypatch.setenv(f"ODIRAG_{name.upper()}_ACCEPTANCE_ID", "AC-123")
    with pytest.raises(ValidationError, match="requires staging"):
        Settings(_env_file=None, **(STAGE | {"environment": environment}))


@pytest.mark.parametrize("name", NAMES)
def test_acceptance_id_is_scoped_and_ascii(monkeypatch, name):
    monkeypatch.setenv("ODIRAG_NLI_MODEL", "local-eval")
    monkeypatch.setenv(f"ODIRAG_{name.upper()}_MODE", "enforce")
    for other in NAMES:
        if other != name:
            monkeypatch.setenv(f"ODIRAG_{other.upper()}_ACCEPTANCE_ID", "other-id")
    key = f"ODIRAG_{name.upper()}_ACCEPTANCE_ID"
    with pytest.raises(ValidationError, match=f"{name}_acceptance_id"):
        Settings(_env_file=None, **STAGE)
    for invalid in ("", "id\n", "１２３", "-id"):
        monkeypatch.setenv(key, invalid)
        with pytest.raises(ValidationError, match=f"{name}_acceptance_id"):
            Settings(_env_file=None, **STAGE)
    monkeypatch.setenv(key, "A_1:." + "x" * 91)
    assert Settings(_env_file=None, **STAGE).capability_modes()[name] == "enforce"


async def test_shadow_only_records_requested_modes_and_sanitized_startup_audit(monkeypatch):
    from unittest.mock import Mock

    from app import runtime

    audit = Mock()
    monkeypatch.setattr(runtime, "logger", audit)
    local = dict(
        environment="test",
        embedding_provider="deterministic",
        embedding_cache_provider="memory",
        vector_store_provider="memory",
        rerank_provider="none",
        answer_provider="extractive",
    )
    defaults = Settings(_env_file=None, **local)
    assert defaults.claim_verification_judge_provider == "none"
    modes = {name: "off" if name == "untrusted_content" else "shadow" for name in NAMES}
    for name, mode in modes.items():
        monkeypatch.setenv(f"ODIRAG_{name.upper()}_MODE", mode)
    monkeypatch.setenv("ODIRAG_CLAIM_VERIFICATION_JUDGE_PROVIDER", "direct_llm")
    monkeypatch.setenv("ODIRAG_NLI_MODEL", "private-model")
    monkeypatch.setenv("ODIRAG_NLI_ACCEPTANCE_ID", "private-acceptance")
    settings = Settings(_env_file=None, **local)
    assert settings.claim_verification_judge_provider == "direct_llm"
    for config, expected in ((defaults, dict.fromkeys(NAMES, "off")), (settings, modes)):
        audit.reset_mock()
        active = runtime.build_application_runtime(config)
        try:
            assert active.requested_capability_modes == expected
            audit.info.assert_called_once_with(
                "capability_configuration", environment="test", requested=expected
            )
            assert active.llm_orchestrator is None
            assert active.answer_shadow_verifiers == ()
            assert active.http_clients == ()
            assert active.untrusted_content_policy is None
        finally:
            await active.close()
