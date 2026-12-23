"""Frozen on fab6325 with normalized clocks, local paths and repository commits."""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.models import Attachment
from app.ocr import OcrResult
from app.services.parsing import ParsingService

SNAPSHOT = Path(__file__).with_name("parsing_audit.json")
CASES = (
    "text",
    "empty",
    "large",
    "legacy",
    "unsupported",
    "nosuffix",
    "absent",
    "missing",
    "upstream",
    "upstream_ocr",
    "image",
    "image_ok",
    "image_error",
    "image_empty",
    "pdf_bad",
)


class StubOcr:
    name = "local-test"
    version = "fixture-v1"

    def __init__(self, case):
        self.case = case

    async def recognize(self, *args, **kwargs):
        if self.case == "image_error":
            raise TimeoutError("fixture")
        return OcrResult(text="" if self.case == "image_empty" else "正文")


def audit(row):
    fields = {k: v for k, v in vars(row).items() if not k.startswith("_")}
    return {
        key: (
            "set"
            if isinstance(val, datetime)
            or (key == "local_path" and val)
            or (key == "ocr_latency_ms" and val is not None)
            else val
        )
        for key, val in fields.items()
    }


async def capture(case, tmp_path):
    suffix = {"legacy": ".doc", "unsupported": ".xyz", "nosuffix": "", "pdf_bad": ".pdf"}.get(
        case, ".png" if case.startswith("image") else ".txt"
    )
    path = tmp_path / ("audit" + suffix)
    if case != "missing":
        path.write_bytes(b"" if case == "empty" else b"fixed text")
    row = Attachment(
        id=5,
        attachment_name=path.name,
        source_url="https://example.org/file",
        local_path=None if case.startswith("upstream") or case == "absent" else str(path),
        requires_ocr=case == "upstream_ocr",
        parsed_text="  source   " if case.startswith("upstream") else None,
    )
    repo = AsyncMock()
    repo.get_attachment.return_value = row
    commits = []
    repo.commit.side_effect = lambda: commits.append(audit(row))
    service = ParsingService(
        repo,
        ocr_provider=StubOcr(case) if case.startswith("image_") else None,
        max_file_bytes=3 if case == "large" else 512,
    )
    results = []
    for force in (False, False, True):
        try:
            artifact = await service.parse_attachment(5, force=force)
            result = artifact.text
        except (ValueError, FileNotFoundError, TimeoutError, RuntimeError) as exc:
            result = type(exc).__name__
        results.append([result, audit(row), len(commits)])
    return dict(results=results, commits=commits)


@pytest.mark.parametrize("case", CASES)
async def test_audit_matches_frozen_parser(case, tmp_path):
    record = await capture(case, tmp_path)
    raw = json.dumps(record, sort_keys=True, ensure_ascii=False).encode()
    assert hashlib.sha256(raw).hexdigest() == json.loads(SNAPSHOT.read_text())[case]
