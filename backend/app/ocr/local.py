"""Opt-in offline Tesseract adapter. No API or Celery startup side effects."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import signal
import sys
from contextlib import suppress
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.ocr.base import OcrResult


class OcrSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ODIRAG_OCR_", frozen=True, extra="forbid")
    provider: Literal["disabled", "local"] = "disabled"
    languages: Literal["chi_sim+eng", "chi_sim", "eng"] = "chi_sim+eng"
    max_pages: int = Field(20, ge=1, le=50)
    timeout_s: float = Field(30, gt=0, le=120)
    min_confidence: float = Field(0.85, gt=0, le=1)
    tessdata: Path = Path("/usr/share/tesseract-ocr/5/tessdata")


def _identity(executable: Path, options: OcrSettings) -> str:
    digest = hashlib.sha256(b"odirag-tesseract-tsv-v8")
    digest.update(options.model_dump_json(exclude={"tessdata"}).encode())
    for path in [
        executable,
        *(options.tessdata / (lang + ".traineddata") for lang in options.languages.split("+")),
    ]:
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


class _WorkerPages(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    pages: list[str] = Field(min_length=1, max_length=50)
    ambiguous: bool = False
    ambiguous_reference: bool = False
    empty_pages: int = Field(0, ge=0, le=50)
    confidence: list[float] = Field(min_length=1, max_length=50)


async def _reap(process: asyncio.subprocess.Process) -> None:
    # Stop work immediately, but leave the worker alive to reap Tesseract.
    # Only a wedged process group needs an unconditional kill.
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        async with asyncio.timeout(0.5):
            await process.communicate()
    except TimeoutError:
        pass
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.communicate()


class LocalOcrProvider:
    name = "tesseract-local"

    def __init__(self, options: OcrSettings):
        if options.provider != "local":
            raise ValueError("local OCR is disabled")
        executable = shutil.which("tesseract")
        if not executable:
            raise RuntimeError("Tesseract unavailable")
        self.executable = Path(executable).resolve()
        self.options = options
        self.version = _identity(self.executable, options)
        self._slot = asyncio.Lock()

    def failure(self, code: str, *, retryable: bool = False) -> OcrResult:
        return OcrResult(
            "",
            status="failed",
            provider=self.name,
            version=self.version,
            error_code=code,
            retryable=retryable,
        )

    async def _run(self, content: bytes, kind: str) -> bytes:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(Path(__file__).with_name("tesseract_worker.py")),
            str(self.executable),
            kind,
            self.options.model_dump_json(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            env={"OMP_THREAD_LIMIT": "1", "LANG": "C.UTF-8"},
        )
        try:
            output, _ = await process.communicate(content)
        finally:
            if process.returncode is None:
                await _reap(process)
        if process.returncode:
            raise RuntimeError("isolated OCR worker failed")
        return output

    async def recognize(self, content: bytes, *, file_type: str, filename: str) -> OcrResult:
        del filename
        if file_type.lower() not in {"png", "jpeg", "jpg", "webp", "pdf"}:
            return self.failure("OCR_UNSUPPORTED")
        if not content or len(content) > 50 * 1024 * 1024:
            return self.failure("OCR_INPUT_SIZE")
        try:
            async with asyncio.timeout(self.options.timeout_s):
                async with self._slot:
                    data = json.loads(await self._run(content, file_type.lower()))
            if not isinstance(data, dict):
                return self.failure("OCR_WORKER_FAILED")
            if data.get("error") in ("OCR_INVALID_DOCUMENT", "OCR_PAGE_LIMIT"):
                return self.failure(data["error"])
            return self._result(_WorkerPages.model_validate(data))
        except TimeoutError:
            return self.failure("OCR_TIMEOUT", retryable=True)
        except (OSError, RuntimeError, ValueError, KeyError):
            return self.failure("OCR_WORKER_FAILED", retryable=True)

    def _result(self, data: _WorkerPages) -> OcrResult:
        confidences = tuple(data.confidence)
        if (
            len(data.pages) != len(confidences)
            or len(data.pages) > self.options.max_pages
            or not all(0 <= x <= 1 for x in confidences)
        ):
            return self.failure("OCR_WORKER_FAILED")
        pages = tuple(
            text.replace("\f", " ").strip() if score >= self.options.min_confidence else ""
            for text, score in zip(data.pages, confidences, strict=True)
        )
        good = sum(bool(p) for p in pages)
        code = None
        status: Literal["success", "partial", "failed"] = "success"
        if good < len(pages):
            status = "partial" if good else "failed"
            code = (
                "OCR_EMPTY_PAGE" if data.empty_pages == len(pages) - good else "OCR_LOW_CONFIDENCE"
            )
            if data.ambiguous:
                code = "OCR_AMBIGUOUS_AMOUNT"
            elif data.ambiguous_reference:
                code = "OCR_AMBIGUOUS_REFERENCE"
        return OcrResult(
            "\f".join(pages) if good else "",
            pages,
            status,
            self.name,
            self.version,
            code,
            page_confidences=confidences,
        )


def offline_provider(settings: OcrSettings) -> LocalOcrProvider | None:
    return LocalOcrProvider(settings) if settings.provider == "local" else None
