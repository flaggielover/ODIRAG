"""Bind an attachment point to the complete parse that produced it."""

import hashlib
from typing import Any

from sqlalchemy import String, cast, func, literal, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import CTE

from app.models import Attachment, Chunk

# Frame metadata by character count, distinguish NULL from empty, leave the
# entire unnormalised page stream last. No splitting, trimming or case folding.
_FIELDS = (
    "attachment_name",
    "source_url",
    "file_hash",
    "page_count",
    "parser",
    "parser_version",
    "extraction_method",
    "ocr_provider",
    "ocr_version",
)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def snapshot(attachment: Attachment) -> str:
    parts = []
    for name in _FIELDS:
        value = getattr(attachment, name)
        parts.append("-1:" if value is None else f"{len(str(value))}:{value}")
    return digest("".join(parts) + (attachment.parsed_text or ""))


class _Digest(FunctionElement[str]):
    type = String(64)
    inherit_cache = True


@compiles(_Digest, "postgresql")
def _postgres(expr: _Digest, compiler: SQLCompiler, **kw: Any) -> str:
    data = compiler.process(expr.clauses, **kw)
    return f"encode(sha256(convert_to({data}, 'UTF8')), 'hex')"


@compiles(_Digest, "sqlite")
def _sqlite(expr: _Digest, compiler: SQLCompiler, **kw: Any) -> str:
    return f"odirag_sha256({compiler.process(expr.clauses, **kw)})"


def current_snapshots(ids: set[str]) -> CTE:
    # Hash each candidate attachment once in the same statement as eligibility.
    # Never transfer whole documents over the database connection.
    prefix: ColumnElement[str] = literal("")
    for name in _FIELDS:
        value = cast(getattr(Attachment, name), String)
        size = cast(func.coalesce(func.length(value), -1), String)
        prefix = prefix + size + ":" + func.coalesce(value, "")
    candidates = select(Chunk.attachment_id).where(Chunk.chunk_id.in_(ids))
    return (
        select(Attachment.id, _Digest(prefix + Attachment.parsed_text).label("revision"))
        .where(Attachment.id.in_(candidates), Attachment.parsed_text.is_not(None))
        .cte("current_parses")
        .prefix_with("MATERIALIZED")
    )
