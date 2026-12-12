"""Release boundary of the Phase 5 result files (data governance round 4).

When a document has no title, the extractor names its subject by the opening characters of the
text. That is corpus prose, not an identifier, so the offline script publishes it as
``withheld:sha256:<hex>``. The guard checks, with hashes only, that no tracked result file holds
the opening text of any candidate corpus document.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]
RESULTS = REPO / "docs/research/phase5/results"
PREFIX_HASHES = REPO / "backend/tests/fixtures/policy_text_prefix_sha256.json"


@pytest.fixture(scope="module")
def offline() -> ModuleType:
    path = REPO / "scripts/eval/policy_intelligence_offline.py"
    spec = importlib.util.spec_from_file_location("policy_intelligence_offline", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module
    spec.loader.exec_module(module)
    return module


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in [key, *_strings(item)]]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def test_text_prefixes_are_withheld_in_values_and_keys(offline: ModuleType) -> None:
    documents = [{"text": "甲" * 40}, {"text": "短文"}, {"text": ""}]
    prefixes = offline.text_prefixes(documents)
    assert prefixes == {"甲" * 30, "短文"}
    digest = hashlib.sha256(("甲" * 30).encode("utf-8")).hexdigest()
    value = {"甲" * 30: ["短文", "《乙办法》", {"subject": "甲" * 30}], "n": 1}
    redacted, count = offline.withhold_text_prefixes(value, prefixes)
    assert count == 3  # the key, "短文" and the nested subject
    assert redacted[f"withheld:sha256:{digest}"][1] == "《乙办法》"
    assert redacted[f"withheld:sha256:{digest}"][2]["subject"] == f"withheld:sha256:{digest}"
    assert redacted["n"] == 1


def test_withhold_existing_changes_only_the_prefixes(offline: ModuleType, tmp_path: Path) -> None:
    result = {"records": [{"subject": "甲" * 30}, {"subject": "乙办法"}], "metric": 0.5}
    path = tmp_path / "result.json"
    raw = json.dumps(result, ensure_ascii=False, indent=1) + "\n"
    path.write_text(raw, "utf-8")
    note = offline.withhold_existing(path, [{"text": "甲" * 31}])
    after = json.loads(path.read_text("utf-8"))
    assert note["withheld_text_prefix_values"] == 1
    assert note["original_sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert after["records"][1] == {"subject": "乙办法"} and after["metric"] == 0.5
    assert after["records"][0]["subject"].startswith("withheld:sha256:")
    path.write_text(json.dumps(result), "utf-8")  # not this script's format
    with pytest.raises(SystemExit):
        offline.withhold_existing(path, [{"text": "甲" * 31}])


def test_no_tracked_result_holds_the_opening_text_of_a_document() -> None:
    registry = json.loads(PREFIX_HASHES.read_text("utf-8"))
    prefixes = set(registry["sha256"])
    assert registry["chars"] == 30 and len(prefixes) == 91
    files = sorted(RESULTS.glob("*.json"))
    assert files
    for path in files:
        strings = _strings(json.loads(path.read_text("utf-8")))
        found = {hashlib.sha256(s.encode("utf-8")).hexdigest() for s in strings} & prefixes
        assert not found, f"{path.name}: {len(found)} document opening texts"
