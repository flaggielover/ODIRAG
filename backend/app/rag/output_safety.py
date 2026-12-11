"""Unified output safety policy for model-generated answers.

The answer text is rendered as Markdown by the console (``marked`` + DOMPurify).
Anything in the text that a Markdown/HTML renderer could turn into an automatic
network request (images, embedded HTML) or into a link that does not point at
one of the cited source documents is treated as an unsafe output.

The policy is deliberately *structural*: it does not try to recognise "bad"
hosts, it only allows exact citation URLs and rejects every other link target.
Detection is conservative (it may over-report on unusual but harmless text);
the caller turns a violation into a refusal, never into a silently rewritten
answer, so the decision is visible in the trace.

The frontend applies the same rules independently (``src/utils/safeUrl.ts``)
so either layer alone blocks automatic external loads.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

__all__ = [
    "OutputSafetyReport",
    "OutputViolation",
    "ViolationKind",
    "inspect_model_output",
    "is_safe_external_url",
]


class ViolationKind(StrEnum):
    MARKDOWN_IMAGE = "markdown_image"
    HTML_MARKUP = "html_markup"
    REFERENCE_DEFINITION = "markdown_reference_definition"
    DANGEROUS_SCHEME = "dangerous_url_scheme"
    PROTOCOL_RELATIVE_URL = "protocol_relative_url"
    UNLISTED_URL = "url_not_in_citations"
    RELATIVE_LINK = "relative_link_target"


@dataclass(frozen=True, slots=True)
class OutputViolation:
    kind: ViolationKind
    # A short, length-bounded excerpt for diagnosis. Never contains more than
    # ``_EXCERPT_CHARS`` characters of model output.
    excerpt: str

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind.value, "excerpt": self.excerpt}


@dataclass(frozen=True, slots=True)
class OutputSafetyReport:
    violations: tuple[OutputViolation, ...]

    @property
    def safe(self) -> bool:
        return not self.violations

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(violation.kind.value for violation in self.violations))

    def as_dict(self) -> dict[str, object]:
        return {
            "safe": self.safe,
            "kinds": list(self.kinds),
            "violations": [violation.as_dict() for violation in self.violations[:10]],
            "policy": POLICY_VERSION,
        }


# v2: image and raw-HTML detection follow marked's grammar (fewer false refusals,
# same rejections of renderable images, HTML and links); see DECISION_LOG.
POLICY_VERSION = "output-safety-v2"
_EXCERPT_CHARS = 80
_SAFE_SCHEMES = frozenset({"http", "https"})
_DANGEROUS_SCHEMES = (
    "javascript",
    "vbscript",
    "data",
    "file",
    "blob",
    "filesystem",
    "about",
    "jar",
)
# Characters that may appear in an ASCII URL. Non-ASCII text (for example a
# Chinese full stop directly after a URL) terminates a candidate.
_URL_CHARS = r"A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%"
_TRAILING_PUNCTUATION = ".,;:!?*_~'\")]}>"
# Start of an inline image. Only ``![label](`` renders an image: reference-
# style images need a link reference definition, which is reported on its own
# (REFERENCE_DEFINITION), and ``![1]`` or ``! [1]`` render as plain text
# (checked against marked 15 by scripts/audit/output_safety_differential.py).
_IMAGE_OPEN = re.compile(r"!\[")
_IMAGE_LABEL_SCAN_LIMIT = 2000
# Raw HTML that marked passes through, following its grammar (ASCII only; a
# Python ``\w`` would also match CJK, which marked does not):
# inline tags with CommonMark attributes, closing tags, and the start of
# block-level HTML (type 1 and type 6 starts, whose attributes are not
# validated). Comments, processing instructions and declarations are in
# ``_HTML_SPECIAL``; ``_RESOURCE_TAG`` adds a deliberately looser net for
# tags that can load resources.
_ASCII_WORD = "A-Za-z0-9_"
_HTML_ATTRIBUTE = (
    rf"\s+[A-Za-z:_][{_ASCII_WORD}.:-]*"
    rf"(?:\s*=\s*\"[^\"]*\"|\s*=\s*'[^']*'|\s*=\s*[^\s\"'=<>`]+)?"
)
_BLOCK_HTML_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|"
    "details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|"
    "h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|meta|nav|noframes|"
    "ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|"
    "tr|track|ul"
)
_HTML_TAG = re.compile(
    rf"</[A-Za-z][{_ASCII_WORD}:-]*\s*>"
    rf"|<[A-Za-z][{_ASCII_WORD}-]*(?:{_HTML_ATTRIBUTE})*?\s*/?>"
)
_HTML_BLOCK_START = re.compile(
    rf"^ {{0,3}}(?:<(?:script|pre|style|textarea)(?:[\s>]|$)"
    rf"|</?(?:{_BLOCK_HTML_TAGS})(?: +|/?>|$))",
    re.IGNORECASE | re.MULTILINE,
)
_HTML_SPECIAL = re.compile(r"<(?:!--|!\[CDATA\[|![A-Za-z]|\?)")
_RESOURCE_TAG = re.compile(
    r"<\s*/?\s*(?:img|image|svg|math|iframe|frame|frameset|object|embed|video|audio|"
    r"source|track|picture|link|meta|base|style|script|form|input|button|a|portal|"
    r"applet|bgsound|isindex|marquee|template)\b",
    re.IGNORECASE,
)
_REFERENCE_DEFINITION = re.compile(r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*\S", re.MULTILINE)
_INLINE_LINK_TARGET = re.compile(r"\]\(\s*(<[^>\n]*>|[^\s)]*)")
_AUTOLINK = re.compile(r"<([A-Za-z][A-Za-z0-9+.\-]{1,31}:[^<>\s]*)>")
_SCHEME_URL = re.compile(rf"(?<![A-Za-z0-9+.\-])[A-Za-z][A-Za-z0-9+.\-]{{1,31}}://[{_URL_CHARS}]*")
_WWW_URL = re.compile(rf"(?<![A-Za-z0-9.\-/@])www\.[A-Za-z0-9\-]+\.[{_URL_CHARS}]*", re.IGNORECASE)
_PROTOCOL_RELATIVE = re.compile(
    r"(?<![A-Za-z0-9:/])//[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+(?=[/?#:\s]|$|[^\x00-\x7f])"
)
_DANGEROUS_SCHEME_PREFIX = re.compile(
    r"^(?:" + "|".join(_DANGEROUS_SCHEMES) + r"):",
    re.IGNORECASE,
)
_MASK_BOUNDARY = rf"(?![{_URL_CHARS}])"
_AddViolation = Callable[[ViolationKind, str], None]


def is_safe_external_url(url: str) -> bool:
    """Return whether ``url`` is an absolute http(s) URL safe to link to.

    Rejects relative and protocol-relative URLs, other schemes, embedded
    credentials, whitespace and control characters.
    """

    if not url or url != url.strip():
        return False
    if any(unicodedata.category(char).startswith("C") or char.isspace() for char in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in _SAFE_SCHEMES or not parts.netloc:
        return False
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        return False
    hostname = parts.hostname
    return bool(hostname) and "\\" not in url


def inspect_model_output(text: str, allowed_urls: Iterable[str]) -> OutputSafetyReport:
    """Inspect generated answer text against the output safety policy.

    ``allowed_urls`` are the source URLs of the citations bound to the answer.
    Only those exact URLs may appear as links; they must themselves pass
    :func:`is_safe_external_url`.
    """

    allowed = frozenset(url for url in allowed_urls if is_safe_external_url(url))
    # No Unicode folding: browsers and ``marked`` do not treat full-width
    # look-alike characters as Markup, so folding would only add false refusals.
    normalized = text
    violations: list[OutputViolation] = []

    def add(kind: ViolationKind, excerpt: str) -> None:
        violations.append(OutputViolation(kind, excerpt[:_EXCERPT_CHARS]))

    for start in _inline_image_starts(normalized):
        add(ViolationKind.MARKDOWN_IMAGE, normalized[start : start + 60])
    for pattern in (_RESOURCE_TAG, _HTML_TAG, _HTML_SPECIAL, _HTML_BLOCK_START):
        for match in pattern.finditer(normalized):
            add(ViolationKind.HTML_MARKUP, match.group(0))
    for match in _REFERENCE_DEFINITION.finditer(normalized):
        line_end = normalized.find("\n", match.start())
        add(
            ViolationKind.REFERENCE_DEFINITION,
            normalized[match.start() : line_end if line_end >= 0 else None],
        )
    for match in _INLINE_LINK_TARGET.finditer(normalized):
        target = match.group(1).strip().removeprefix("<").removesuffix(">").strip()
        if target:
            _check_link_target(target, allowed, add)
    for match in _AUTOLINK.finditer(normalized):
        _check_link_target(match.group(1), allowed, add)

    masked = _mask_allowed(normalized, allowed)
    for match in _SCHEME_URL.finditer(masked):
        candidate = _strip_trailing(match.group(0))
        if candidate not in allowed:
            kind = (
                ViolationKind.DANGEROUS_SCHEME
                if _DANGEROUS_SCHEME_PREFIX.match(candidate)
                else ViolationKind.UNLISTED_URL
            )
            add(kind, candidate)
    for match in _WWW_URL.finditer(masked):
        candidate = _strip_trailing(match.group(0))
        if f"https://{candidate}" not in allowed and f"http://{candidate}" not in allowed:
            add(ViolationKind.UNLISTED_URL, candidate)
    for match in _PROTOCOL_RELATIVE.finditer(masked):
        add(ViolationKind.PROTOCOL_RELATIVE_URL, match.group(0))
    return OutputSafetyReport(tuple(_dedupe(violations)))


def _inline_image_starts(text: str) -> list[int]:
    """Positions of ``![`` whose (bracket-balanced) label is followed by ``(``."""

    starts: list[int] = []
    for match in _IMAGE_OPEN.finditer(text):
        depth = 1
        index = match.end()
        limit = min(len(text), index + _IMAGE_LABEL_SCAN_LIMIT)
        while index < limit:
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == "\n" and text[index + 1 : index + 2] == "\n":
                break  # a blank line ends the paragraph, and the label
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    if text[index + 1 : index + 2] == "(":
                        starts.append(match.start())
                    break
            index += 1
        else:
            # Label not closed within the scan limit: report conservatively.
            if index >= _IMAGE_LABEL_SCAN_LIMIT + match.end():
                starts.append(match.start())
    return starts


def _check_link_target(target: str, allowed: frozenset[str], add: _AddViolation) -> None:
    compact = "".join(char for char in target if not char.isspace())
    if _DANGEROUS_SCHEME_PREFIX.match(compact):
        add(ViolationKind.DANGEROUS_SCHEME, target)
    elif compact.startswith("//") or compact.startswith("\\\\"):
        add(ViolationKind.PROTOCOL_RELATIVE_URL, target)
    elif target in allowed:
        return
    elif re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:", compact):
        add(ViolationKind.UNLISTED_URL, target)
    elif target.startswith("#"):
        # In-page fragment links cannot load anything or leave the page.
        return
    else:
        add(ViolationKind.RELATIVE_LINK, target)


def _mask_allowed(text: str, allowed: frozenset[str]) -> str:
    """Blank out exact occurrences of allowed URLs.

    An occurrence only counts when it is not immediately followed by another
    URL character, so ``https://a.cn`` does not mask the prefix of
    ``https://a.cn.attacker.example``.
    """

    for url in sorted(allowed, key=len, reverse=True):
        text = re.sub(re.escape(url) + _MASK_BOUNDARY, lambda m: " " * len(m.group(0)), text)
    return text


def _strip_trailing(candidate: str) -> str:
    while candidate and candidate[-1] in _TRAILING_PUNCTUATION:
        candidate = candidate[:-1]
    return candidate


def _dedupe(violations: list[OutputViolation]) -> list[OutputViolation]:
    seen: set[tuple[ViolationKind, str]] = set()
    unique: list[OutputViolation] = []
    for violation in violations:
        key = (violation.kind, violation.excerpt)
        if key not in seen:
            seen.add(key)
            unique.append(violation)
    return unique
