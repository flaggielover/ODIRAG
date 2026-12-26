"""Only a verified, complete statement can deny one specific change."""

import re

from app.rag.timing_syntax import _CALENDAR, _CHANGE, _EVENT, _STOP
from app.repositories.indexing import CompleteBodyMetadata
from app.retrieval.models import RetrievalHit

_DATE = re.compile(r"\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?")
_RETRACTION = re.compile(
    r"(?:(?:该|此|这一|上述|以上)?(?:说法|消息|传言|表述|信息))?(?:并)?"
    r"(?:不属实|失实|不实|(?:系|是|纯属)(?:谣言|误传))"
)
_EVENT_FIELD = r"(?:施行|生效|实施|执行|实行)(?:时间|日期)"
_DATE_ACTION = rf"(?:将)?(?:调整|延期|延后|更改|改|推迟|变更)(?:为|至){_DATE.pattern}"
_DENIED_EVENT = re.compile(
    rf"(?:@{_EVENT_FIELD}{_DATE_ACTION}(?:的|，|,)?{_RETRACTION.pattern}"
    rf"|(?:关于)?将@{_EVENT_FIELD}{_DATE_ACTION}的申请未获批准"
    rf"|(?:决定)?不(?:调整|变更)@{_EVENT_FIELD})"
)


def _verified(hit: RetrievalHit) -> bool:
    metadata = hit.metadata
    if not isinstance(metadata, CompleteBodyMetadata):
        return False
    record = getattr(metadata, "record", None)
    return bool(
        record
        and record.complete_body is True
        and record.official_status == metadata.get("official_status") == "official"
        and record.document_id == hit.document_id
        and record.chunk_id == hit.chunk_id
        and record.content == hit.content
        and record.title == hit.title
        and record.source_url == hit.source_url
        and record.document_version == metadata.get("document_version")
        and record.chunk_index == metadata.get("chunk_index") == 0
        and record.attachment_id is metadata.get("attachment_id") is None
        and record.page_number is metadata.get("page_number") is None
    )


def complete_denial(hit: RetrievalHit, title: str) -> bool:
    if not _verified(hit):
        return False
    heading = "".join(hit.title.split())
    if "《" in heading or any(p.search(heading) for p in (_CALENDAR, _CHANGE, _EVENT, _STOP)):
        return False
    body = "".join(hit.content.split()).removesuffix("。")
    name = f"《{''.join(title.split())}》"
    return name in body and bool(_DENIED_EVENT.fullmatch(body.replace(name, "@")))
