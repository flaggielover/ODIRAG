"""Whose term a statement gives: the policy's, another thing's, or unknown (WP-POL, V1-V4).

"有效期三年" may be the policy's term or that of a licence, a contract or a listed project.
The holder is found by structure: the words right before the statement, then the clauses of
its sentence, then the sentence before. Only the policy itself, or clauses that can speak
only of a document (its commencement, who interprets it), lead to ``SELF``. No list of the
things that may expire is needed.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from app.policy_intelligence.fact_extraction.binding import SubjectBinder, SubjectBinding
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _ANAPHOR,
    _ANY_TITLE,
    _BRACKETED,
    _CLAUSE_EDGE,
    _CLAUSE_NOISE,
    _EXPLICIT_SELF,
    _SELF_REFERENCE,
    _SELF_START,
    _TERM_NAME,
)
from app.policy_intelligence.fact_extraction.repeal_words import KIND, PREDICATE
from app.policy_intelligence.fact_extraction.values import normalize_title

_LABEL = re.compile(
    r"^\s*(?:[一二三四五六七八九十\d]+\s*[、.．]|[（(][一二三四五六七八九十\d]+[）)])\s*"
)
# "自发证之日起(有效期三年)", "原则上", "同时": they name no holder
_FILLER = re.compile(
    r"(?:(?:自|从)[^，,。；]{1,30}?(?:之日|日|后|时)起?(?:计算)?|原则上|一般|同时|另外|此外|其中?|但|暂|共|的|为|是)$"
)
_OPENING = re.compile(r"^(?:其(?!他|它|余)|且|并|但|同时|另外|此外|附则|现)")
# what can be said only of a document
_OF_DOCUMENT = re.compile(
    r"(?:施行|实施|执行|试行|印发|发布|公布|颁布|落实|遵照执行)(?:之日)?$|解释(?:工作)?$|解释工作由|适用(?:于|范围)|(?:印发|下发|转发)给[^，,。；]{1,20}$|适用$"
    r"|^特此(?:通知|公告|通告)$|以本[^，,。；]{1,6}为准$|^按[^，,。；]{0,4}原[^，,。；]{0,6}办理$"
    r"|^(?:至|到|截至)[\d一二三四五六七八九〇零十年月日\s]+止?$|(?:负责|承担)(?:具体)?(?:的)?解释|解释权|已?经[^，,。；]{1,40}(?:同意|通过|批准)$"
)
# a heading on a line of its own names no holder, nor does a circumstance
_HEADING = re.compile(
    r"\s*(?:第[一二三四五六七八九十百\d]+[章节]|[一二三四五六七八九十]+、|附则)[^，,。；\n]{0,15}"
)
_ASIDE = re.compile(r"此[前后外][^，,。；]*|暂行|[^，,。；的]{1,10}(?:期间|期满后?|届满后?)")
_NAMED_AGAIN = re.compile(rf"(?:该|此|上述|前述|这一|这个|这份){KIND}.*", re.DOTALL)
_ADDRESSED = re.compile(r"[：:]\s*\n")
# "许可证由市局核发", "市局核发许可证", "依照本办法取得的许可证": the next clause goes on with it
_SAYS_OF_THING = re.compile(
    r"^(?!根据|依据|按|对|在|实施|如|若|请|凡)(?P<thing>[^，,。；]{1,20}?)"
    r"(?:由|经|自|应|须|需|实行|采用|采取|分为?|为|是|可|统一|一经|不得|一式)"
)
# who acts, and what can have no term: neither is the holder that the next clause goes on with
_NO_HOLDER = re.compile(
    r"(?:资金|经费|费用?|补贴|补助|奖励|标准|工作|名额|比例|期限?|^各.{1,6}|单位|部门|机关|机构|政府|委员会|企业|公司|人|[局厅部委署院])$"
)
_GRANTS = re.compile(
    r"(?:核发|颁发|发放|发给|签发|授予|取得|获得|领取|出具|签订|订立|认定|备案)[^，,。；]{1,20}$"
)
_NOUN_PHRASE = re.compile(
    r"(?:[^，,。；]*(?:的|所称|所指))?[^，,。；的\d]*(?:[证书照件单函据格质号项果级]|资格|合同|协议|报告)"
)
_WITHOUT_SUBJECT = re.compile(r"^(?:自|从|由|经|已经|于|现|请|特此|予以|至|到|截至)")
_ANNOUNCES = re.compile(r"通知(?:如下|你们)[^《》。；\n]{0,10}[：:。]?\s*$")
_ITS_OWN = re.compile(r"试行|施行|实施|执行")  # "试行有效期两年"
_CIRCUMSTANCE = re.compile(r"(?:在|自|从|经|于|按|根据|依据)[^，,。；的]{1,20}")
_ABOUT_ITSELF = re.compile(r"^(?:共|为|是|属|经|已经)")
_NOUN_AFTER_SELF = re.compile(r"^(?:的(?!解释|施行|实施|执行)|所|[^，,。；]*的[^，,。；]{1,20}$)")
_QUALIFIES = re.compile(r"\s*(?:的(?!\s*$)|以[上下内外]|[及或]以[上下]|不等)")


def owned_terms(
    ctx: ExtractionContext, binder: SubjectBinder, pattern: re.Pattern[str]
) -> Iterator[tuple[re.Match[str], SubjectBinding]]:
    """The statements of ``pattern`` with the holder of the term each one gives."""

    for match in pattern.finditer(ctx.text):
        if match.end() > match.start() and not _QUALIFIES.match(ctx.text, match.end()):
            yield match, term_holder(ctx, binder, match.start())


def term_holder(ctx: ExtractionContext, binder: SubjectBinder, position: int) -> SubjectBinding:
    start = ctx.hard_sentence_start(position)
    clauses = _clauses(ctx.text, start, position)
    before, head = clauses[:-1], clauses[-1]
    if (holder := _holder(ctx, binder, head, adjacent=True)) is not None:
        return holder
    if (holder := _nearest(ctx, binder, before)) is not None:
        return holder
    if any(_OF_DOCUMENT.search(segment) for _, segment in before):
        return SubjectBinding.SELF
    # "许可证由市局核发。有效期三年。": the subject may go on, or not
    earlier = ctx.hard_sentence_start(max(start - 1, 0))
    previous = _nearest(ctx, binder, _clauses(ctx.text, earlier, max(start - 1, earlier)))
    return SubjectBinding.UNKNOWN if previous is SubjectBinding.OTHER else SubjectBinding.SELF


def _nearest(
    ctx: ExtractionContext, binder: SubjectBinder, clauses: list[tuple[int, str]]
) -> SubjectBinding | None:
    for index in range(len(clauses) - 1, -1, -1):
        begin, segment = clauses[index]
        if (holder := _holder(ctx, binder, clauses[index], adjacent=False)) is not None:
            return holder
        opens_line = begin == 0 or ctx.text[begin - 1] == "\n"
        if opens_line and _OF_DOCUMENT.search(_bare(segment)):
            # after "各单位" and a line break only a title on the line above is its subject
            above = clauses[index - 1] if index else (0, "")
            return (
                _holder(ctx, binder, above, adjacent=False)
                if "《" in above[1]
                else (SubjectBinding.SELF)
            )
    return None


def _holder(
    ctx: ExtractionContext, binder: SubjectBinder, clause: tuple[int, str], *, adjacent: bool
) -> SubjectBinding | None:
    """What one clause says about the holder; None when it names nothing."""

    begin, raw = clause
    if "《" not in raw and _stands_apart(ctx, begin, raw):
        return None
    if term := _TERM_NAME.search(raw):  # an earlier statement of a term: its holder goes on
        raw = raw[: term.start()]
    segment = _LABEL.sub("", raw)
    if titles := list(_ANY_TITLE.finditer(segment)):
        return _titled(ctx, binder, segment, titles[-1], adjacent=adjacent)
    rest = _bare(segment)
    if not rest or _ASIDE.fullmatch(rest):
        return None
    if _ANAPHOR.match(rest):
        return _named_again(ctx, binder, begin, raw, rest)
    if _names_policy(ctx, rest) or _ITS_OWN.fullmatch(rest):
        return SubjectBinding.SELF
    if own := _SELF_START.match(rest):
        return _after_self(rest[own.end() :], adjacent=adjacent)
    unnamed = _WITHOUT_SUBJECT.match(rest) is not None  # "由市局颁发": what was named before
    if unnamed if adjacent else unnamed or _OF_DOCUMENT.search(rest):
        return None
    return _other_holder(rest, adjacent=adjacent)


def _stands_apart(ctx: ExtractionContext, begin: int, raw: str) -> bool:
    """The addressee of a notice and a heading are not the subject of what follows."""

    end = begin + len(raw)
    if _ADDRESSED.match(ctx.text, end):
        return True
    return _HEADING.fullmatch(raw) is not None and ctx.text[end : end + 1] == "\n"


def _named_again(
    ctx: ExtractionContext, binder: SubjectBinder, begin: int, raw: str, rest: str
) -> SubjectBinding:
    """The holder "该办法" or "该证" refers to."""

    if _NAMED_AGAIN.fullmatch(rest) is None:  # "该证": something else; a bare "该": unknown
        return SubjectBinding.OTHER if len(rest) > 1 else SubjectBinding.UNKNOWN
    found = binder.clause(begin + len(raw))
    if found is SubjectBinding.OTHER and _ANNOUNCES.search(ctx.text, 0, begin):
        return SubjectBinding.UNKNOWN  # after "现将有关事项通知如下" nothing was named
    return found


def _other_holder(rest: str, *, adjacent: bool) -> SubjectBinding:
    known = adjacent or _names_thing(rest)
    return SubjectBinding.OTHER if known else SubjectBinding.UNKNOWN


def _titled(
    ctx: ExtractionContext,
    binder: SubjectBinder,
    segment: str,
    last: re.Match[str],
    *,
    adjacent: bool,
) -> SubjectBinding | None:
    """The holder in a clause that names a document by its title."""

    named = binder.title(segment[: last.start()], last, segment[last.end() :])
    rest = _bare(segment[last.end() :])
    if named is not SubjectBinding.SELF:
        return _of_other_title(rest, adjacent=adjacent)
    if normalize_title(segment) in ctx.mentions or rest == "的通知":
        return SubjectBinding.SELF
    return _after_self(rest, adjacent=adjacent)


def _names_thing(rest: str) -> bool:
    """Whether a clause is about a thing that the next clause can give a term to."""

    if match := _SAYS_OF_THING.match(rest):
        return _NO_HOLDER.search(match.group("thing")) is None
    return _GRANTS.search(rest) is not None or _NOUN_PHRASE.fullmatch(rest) is not None


def _names_policy(ctx: ExtractionContext, rest: str) -> bool:
    """Whether a clause is nothing but a name of the policy."""

    if re.fullmatch(KIND, rest):  # a notice may say "通知", a 办法 does not mean itself by "标准"
        return rest in {"文件", "政策"} or normalize_title(ctx.subject).endswith(rest)
    return (
        rest == "本文"
        or rest.endswith("的通知")
        or normalize_title(rest) in ctx.mentions
        or _EXPLICIT_SELF.search(rest) is not None
        or _SELF_REFERENCE.match(rest) is not None
    )


def _of_other_title(rest: str, *, adjacent: bool) -> SubjectBinding | None:
    """A clause that repeals another document is not about the term of that document."""

    if not adjacent and PREDICATE.search(rest):
        return None
    return SubjectBinding.OTHER


def _after_self(rest: str, *, adjacent: bool) -> SubjectBinding:
    """ "本办法" is the holder, "本办法规定的补贴资格" and "本办法所称许可证" are not."""

    if not rest or _OF_DOCUMENT.search(rest) or _CIRCUMSTANCE.fullmatch(rest):
        return SubjectBinding.SELF
    if not adjacent and _ABOUT_ITSELF.match(rest):
        return SubjectBinding.SELF
    if adjacent or _NOUN_AFTER_SELF.match(rest):
        return SubjectBinding.OTHER
    return SubjectBinding.UNKNOWN


def _bare(segment: str) -> str:
    """The words of a clause that can name a subject."""

    rest = _BRACKETED.sub("", segment)
    rest = _CLAUSE_NOISE.sub("", _CLAUSE_NOISE.sub("", rest))
    rest = _OPENING.sub("", rest)
    while (shorter := _CLAUSE_NOISE.sub("", _FILLER.sub("", rest))) != rest:
        rest = shorter
    return rest


def _clauses(text: str, start: int, end: int) -> list[tuple[int, str]]:
    parts = []
    for match in _CLAUSE_EDGE.finditer(text, start, end):
        if match.lastgroup == "edge":
            parts.append((start, text[start : match.start()]))
            start = match.end()
    parts.append((start, text[start:end]))
    return parts
