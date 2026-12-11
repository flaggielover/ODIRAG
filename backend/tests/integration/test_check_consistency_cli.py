"""Final stabilization P2-04-R: the consistency CLI's exit code and JSON for embedding spaces.

Runs ``scripts/index/check_consistency.py`` (its ``_run``) against the test
deployment: real database rows indexed through the API, the runtime's BM25
snapshot written to the path the CLI reads, and the runtime's vector store.
Only the handles the CLI would otherwise build from ODIRAG_* settings are
handed over (the test deployment's settings, database and runtime), and the
embedding fields of stored points are rewritten the way an older or other
indexer would have written them. The vector store is the in-memory one: a
real Qdrant collection is not exercised here.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from .test_evaluation_reproducibility import _index_documents

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "index" / "check_consistency.py"


def _load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_consistency_cli", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Borrowed:
    """The test deployment's handle; the CLI must not close it."""

    def __init__(self, target: Any) -> None:
        self._target = target

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)

    async def close(self) -> None:
        return None

    async def dispose(self) -> None:
        return None


@pytest.fixture
async def cli(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str], monkeypatch
) -> ModuleType:  # type: ignore[no-untyped-def]
    await _index_documents(app, client, auth_headers)
    runtime = app.state.runtime
    runtime.bm25_snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    runtime.bm25_index.save(runtime.bm25_snapshot_path)
    module = _load_cli()
    monkeypatch.setattr(module, "Settings", lambda: app.state.settings)
    monkeypatch.setattr(module, "DatabaseManager", lambda settings: _Borrowed(app.state.database))
    monkeypatch.setattr(module, "build_application_runtime", lambda settings: _Borrowed(runtime))
    return module


async def _check(module: ModuleType, tmp_path: Path, *flags: str) -> tuple[int, dict[str, Any]]:
    output = tmp_path / "report.json"
    arguments = argparse.Namespace(
        output=output, skip_vectors=False, allow_partial="--allow-partial" in flags
    )
    code = await module._run(arguments)
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return code, payload


def _rewrite_first_point(app: FastAPI, **payload: str | None) -> None:
    store = app.state.runtime.vector_store
    point = store._points[sorted(store._points)[0]]
    for key, value in payload.items():
        if value is None:
            point.payload.pop(key, None)
        else:
            point.payload[key] = value


async def test_cli_reports_a_fully_verified_corpus_as_consistent(
    app: FastAPI, cli: ModuleType, tmp_path: Path
) -> None:
    code, payload = await _check(cli, tmp_path)
    assert payload["status"] == "consistent", payload
    assert code == 0
    assert payload["vector_points_without_embedding_model"] == 0
    assert payload["vector_points_without_embedding_version"] == 0


async def test_cli_model_conflict_with_missing_version_fails_even_with_allow_partial(
    app: FastAPI, cli: ModuleType, tmp_path: Path
) -> None:
    _rewrite_first_point(app, embedding_model="another-embedding-model", embedding_version=None)
    code, payload = await _check(cli, tmp_path, "--allow-partial")
    assert payload["status"] == "inconsistent"
    assert payload["vector_points_with_other_embedding"] == 1
    assert payload["vector_points_without_embedding_version"] == 1
    assert code == 1


async def test_cli_missing_model_with_the_expected_version_is_partial(
    app: FastAPI, cli: ModuleType, tmp_path: Path
) -> None:
    _rewrite_first_point(app, embedding_model=None)
    code, payload = await _check(cli, tmp_path)
    assert payload["status"] == "partial"
    assert payload["consistent"] is False
    assert payload["vector_points_without_embedding_model"] == 1
    assert payload["vector_points_with_other_embedding"] == 0
    assert code == 3
    allowed, allowed_payload = await _check(cli, tmp_path, "--allow-partial")
    assert allowed == 0
    assert allowed_payload["status"] == "partial"  # accepted, not relabelled
