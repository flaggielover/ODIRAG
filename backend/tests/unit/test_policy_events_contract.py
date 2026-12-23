"""WP-POL, first package: the public set frozen with docs/v2/WP_POL_CONTRACT.md.

Only the integrity of the set is checked here. The cases describe behaviour that is not
implemented yet, so they are scored by ``scripts/eval/policy_semantics_score.py`` and
become tests together with the implementation.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

DEV_SET = (
    Path(__file__).resolve().parents[3] / "data/evaluation/v2/policy_intelligence/pol1_dev_v1.jsonl"
)
DIGEST = "67666ba80c6f4d1f7128c5ad3db64668e38099bbbe3d39dd1cdd498e0bf9af14"


def test_the_public_set_is_the_frozen_one() -> None:
    raw = DEV_SET.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == DIGEST


def test_the_public_set_is_consistent() -> None:
    cases = [json.loads(line) for line in DEV_SET.read_text(encoding="utf-8").split("\n") if line]
    assert len({case["case_id"] for case in cases}) == len(cases)
    assert Counter(case["class"] for case in cases) == {
        "must_decide": 167,
        "must_abstain": 25,
        "may_abstain": 15,
    }
    for case in cases:
        assert ("status" in case) == (case["class"] != "must_abstain"), case["case_id"]
        texts = {document["document_id"]: document["text"] for document in case["documents"]}
        for item in case.get("evidence", []):
            assert item["quote"] in texts[item["document_id"]], case["case_id"]
