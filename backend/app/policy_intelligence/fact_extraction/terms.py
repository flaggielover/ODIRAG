"""Whose term a statement gives: the policy's, another thing's, or unknown (WP-POL, V1-V4).

"有效期三年" may be the policy's term or that of a licence, a contract or a listed project.
The holder is found by structure: the words right before the statement, then the clauses of
its sentence, then the sentence before. Only the policy itself, or clauses that can speak
only of a document (its commencement, who interprets it), lead to ``SELF``. No list of the
things that may expire is needed.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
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


_SENTENCE_END = re.compile(r"[。；！？]")
_LONGEST_CLAUSE = 400  # a table without marks: what stands before a term there is not read

Clause = tuple[int, str]


class TermHolders:
    """Who each term of one document belongs to.

    Many terms may stand in one sentence. What a clause says is worked out once and kept.
    """

    def __init__(self, ctx: ExtractionContext, binder: SubjectBinder) -> None:
        self._ctx = ctx
        self._binder = binder
        self._sentences: dict[int, _Sentence] = {}
        self._before: dict[int, SubjectBinding] = {}

    def owned(self, pattern: re.Pattern[str]) -> Iterator[tuple[re.Match[str], SubjectBinding]]:
        """The statements of ``pattern`` with the holder of the term each one gives."""

        text = self._ctx.text
        for match in pattern.finditer(text):
            if match.end() > match.start() and not _QUALIFIES.match(text, match.end()):
                yield match, self.of(match.start())

    def of(self, position: int) -> SubjectBinding:
        """Who the term that is stated at ``position`` belongs to."""

        start = self._ctx.hard_sentence_start(position)
        sentence = self._sentence(start)
        if position - sentence.clause_begin(position) > _LONGEST_CLAUSE:
            return SubjectBinding.UNKNOWN
        count, own = sentence.until(position)
        if (holder := _holder(self._ctx, self._binder, own[-1], adjacent=True)) is not None:
            return holder
        if (holder := sentence.nearest(count, own[:-1])) is not None:
            return holder
        if sentence.speaks_of_document(count, own[:-1]):
            return SubjectBinding.SELF
        if start not in self._before:
            self._before[start] = self._sentence_before(start)
        return self._before[start]

    def _sentence(self, start: int) -> _Sentence:
        if start not in self._sentences:
            self._sentences[start] = _Sentence(self._ctx, self._binder, start)
        return self._sentences[start]

    def _sentence_before(self, start: int) -> SubjectBinding:
        """ "许可证由市局核发。有效期三年。": the subject may go on, or not."""

        end = max(start - 1, 0)
        sentence = self._sentence(self._ctx.hard_sentence_start(end))
        other = sentence.nearest(*sentence.until(end)) is SubjectBinding.OTHER
        return SubjectBinding.UNKNOWN if other else SubjectBinding.SELF


class _Sentence:
    """The clauses of one sentence, and the holder each of them leaves to those after it."""

    def __init__(self, ctx: ExtractionContext, binder: SubjectBinder, start: int) -> None:
        self._ctx = ctx
        self._binder = binder
        stop = _SENTENCE_END.search(ctx.text, start)
        self._clauses, self._closed = _clauses(
            ctx.text, start, stop.start() if stop else len(ctx.text)
        )
        self._begins = [begin for begin, _ in self._clauses]
        self._found: dict[int, SubjectBinding | None] = {0: None}  # by number of clauses
        self._of_document = next(
            (n for n, (_, words) in enumerate(self._clauses) if _OF_DOCUMENT.search(words)),
            len(self._clauses),
        )

    def clause_begin(self, position: int) -> int:
        return self._begins[self._ended(position)]

    def until(self, position: int) -> tuple[int, list[Clause]]:
        """How many clauses end before ``position``, and the words from there on.

        These are one clause, or several when ``position`` stands inside brackets: marks in
        closed brackets do not end a clause, but those before it in the same brackets do.
        """

        count = self._ended(position)
        return count, _clauses(self._ctx.text, self._begins[count], position)[0]

    def _ended(self, position: int) -> int:
        span = bisect_left(self._closed, position, key=lambda closed: closed[1])
        if span < len(self._closed):
            position = min(position, self._closed[span][0])
        return bisect_right(self._begins, position) - 1

    def speaks_of_document(self, count: int, more: list[Clause]) -> bool:
        return self._of_document < count or any(_OF_DOCUMENT.search(words) for _, words in more)

    def nearest(self, count: int, more: list[Clause]) -> SubjectBinding | None:
        """The holder that ``more``, or else the nearest of the first ``count`` clauses, gives."""

        above = self._clauses[count - 1] if count else None
        for index in range(len(more) - 1, -1, -1):
            decided, holder = self._gives(more[index], more[index - 1] if index else above)
            if decided:
                return holder
        return self._kept(count)

    def _kept(self, count: int) -> SubjectBinding | None:
        known = count
        while known not in self._found:
            above = self._clauses[known - 2] if known > 1 else None
            decided, holder = self._gives(self._clauses[known - 1], above)
            if decided:
                self._found[known] = holder
            else:
                known -= 1
        self._found.update(dict.fromkeys(range(known, count + 1), self._found[known]))
        return self._found[count]

    def _gives(self, clause: Clause, above: Clause | None) -> tuple[bool, SubjectBinding | None]:
        """Whether one clause ends the search for a holder, and the holder it gives."""

        begin, words = clause
        if (holder := _holder(self._ctx, self._binder, clause, adjacent=False)) is not None:
            return True, holder
        opens_line = begin == 0 or self._ctx.text[begin - 1] == "\n"
        if not (opens_line and _OF_DOCUMENT.search(_bare(words))):
            return False, None
        # after "各单位" and a line break only a title on the line above is its subject
        if above is not None and "《" in above[1]:
            return True, _holder(self._ctx, self._binder, above, adjacent=False)
        return True, SubjectBinding.SELF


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


def _clauses(text: str, start: int, end: int) -> tuple[list[Clause], list[tuple[int, int]]]:
    """The clauses between two offsets, and the titles and brackets that were kept whole."""

    parts, closed = [], []
    for match in _CLAUSE_EDGE.finditer(text, start, end):
        if match.lastgroup == "edge":
            parts.append((start, text[start : match.start()]))
            start = match.end()
        else:
            closed.append(match.span())
    parts.append((start, text[start:end]))
    return parts, closed
