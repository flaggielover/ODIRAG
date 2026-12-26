"""Read-only probe restricted to single dated instruments in a closed fixture catalogue.

Only compute alternative gate inputs. No returned judgment can be used for generation.
"""

import re
from dataclasses import replace
from datetime import date

from app.policy_intelligence.identity import document_number_key, document_number_mentions
from app.rag.revision_conflict import _display_name

_BOUND = re.compile(r"^(20[0-9]{2})年?(以前|之前|之后|以后)发布的")
_DATE_FIELD = re.compile(r"申请(?:什么时候截止|截止日期是哪天)|何时(?:实施|施行|生效)")
# Only support the closed fixture vocabulary. No free-form subject slot.
_ALLOWANCE = re.compile(
    r"(?P<field>(?:每户|每人|每艘)?(?P<program>创业场租|交通|培训|住房)?"
    r"(?:补贴标准|补助金额|补助标准))(?:是多少|为多少元)"
)


def _single_field(suffix, title, content):
    question = suffix.removesuffix("？").removesuffix("?")
    if _DATE_FIELD.fullmatch(question):
        return True
    amount = _ALLOWANCE.fullmatch(question)
    if not amount or amount["field"] not in content:
        return False
    # Do not substitute another program merely because a word occurs in a notice.
    return not amount["program"] or amount["program"] in title


def instrument(h):
    m = h.metadata
    key = document_number_key(m.get("document_number"))
    if not key or m.get("attachment_id") is not None or m.get("official_status") != "official":
        return
    refs = document_number_mentions(h.title)
    if refs and (len(refs) != 1 or refs[0].key != key):
        return
    title = _display_name(h)
    if len(title) < 6 or "《" in title or "》" in title:
        return
    forms = (title, f"《{title}》", f"{key}《{title}》", f"《{title}》({key})", f"{title}({key})")
    if document_number_key(h.title) not in forms:
        return
    return title, key


def qualified(query, hits):
    """The caller must provide the complete catalogue of this isolated test."""
    raw = query.strip()
    prefix = _BOUND.match(raw)
    if prefix:
        raw = raw[prefix.end() :]
    mentions = document_number_mentions(raw)
    if len(mentions) > 1 or any(not r.key for r in mentions):
        return
    choices = []
    for h in hits:
        if not (identity := instrument(h)):
            continue
        title, key = identity
        if mentions and mentions[0].key != key:
            continue
        names = [title, f"《{title}》"]
        if mentions:
            number = mentions[0].raw
            names = [number, f"文件（{number}）", f"《{title}》（{number}）"]
        suffix = next(
            (
                raw[len(n) :]
                for n in names
                if raw.startswith(n) and _single_field(raw[len(n) :], title, h.content)
            ),
            None,
        )
        if suffix:
            choices.append((h, title, suffix))
    if len(choices) != 1:
        return
    owner, title, predicate = choices[0]
    if prefix:
        try:
            year = date.fromisoformat(str(owner.metadata["publish_date"])).year
        except (KeyError, ValueError):
            return
        bound = int(prefix[1])
        if not (year < bound if prefix[2].endswith("前") else year > bound):
            return
    if any(
        h is not owner
        and (
            title == _display_name(h)
            or document_number_key(h.metadata.get("document_number"))
            == document_number_key(owner.metadata.get("document_number"))
        )
        for h in hits
    ):
        return
    return f"《{title}》" + predicate, [replace(h, title=title) if h is owner else h for h in hits]
