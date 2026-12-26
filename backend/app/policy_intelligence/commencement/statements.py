"""What a document can say about a commencement."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from app.policy_intelligence.commencement.tokens import Mention
from app.policy_intelligence.models import Evidence


class Says(StrEnum):
    DAY = "day"  # it applies from this day
    ORIGINAL = "original"  # it applies from the day first set, which is not repeated
    KEPT = "kept"  # the day stays as it is
    MOVED = "moved"  # changed or suspended; another sentence may give the day
    OPEN = "open"  # changed or suspended, and it is said that no exact day is known
    REPORTED = "reported"  # said to have been changed, by a text that does not change it
    CITED = "cited"  # a notice about it is mentioned; ``act`` is its title
    PART = "part"  # only some provisions are concerned
    UNREAD = "unread"  # it concerns the commencement but is not understood


class Tie(StrEnum):
    TOGETHER = "together"  # both take effect on the same day
    FOLLOWS = "follows"  # the first depends on the second
    FROM_DAY_OF = "from_day_of"  # 自《B》施行之日起: the second sets the day of the first


@dataclass(frozen=True, slots=True)
class Statement:
    about: Mention
    says: Says
    evidence: tuple[Evidence, ...]
    day: date | None = None
    former: date | None = None  # the day it replaces, when the text names it
    plain: bool = False  # only "《A》自D起施行": says when, and not that this is a change
    bare: bool = False  # "延期至D" without 施行: may also be the end of a term
    act: str = ""
    again: bool = False  # it says that this is not the first change
    unaffected: bool = False  # 不受《B》延期影响
    withdraws: bool = False  # the sentence withdraws a notice about the policy
    by: Mention | None = None  # the day is the one that this other document gives
    if_notice: bool = False  # only when ``about`` turns out to be a notice of the corpus
    articles: tuple[str, ...] = ()  # PART: the articles that are named
    now: bool = False  # 现决定: what an earlier sentence tells was before
    unexplained: bool = False  # not understood; counts when ``former`` is the day that holds
    denies: bool = False  # KEPT: says that the day is the same, not only that it may not move


@dataclass(frozen=True, slots=True)
class Link:
    first: Mention
    second: Mention
    tie: Tie
    evidence: Evidence


@dataclass(frozen=True, slots=True)
class Reading:
    statements: tuple[Statement, ...] = ()
    links: tuple[Link, ...] = ()
    repealed: tuple[Statement, ...] = ()  # ``if_notice``: no statement on a commencement yet
    reports: bool = False  # 解读, 问答, 新闻: a text about notices, not a notice
    notice: bool = False  # its title says that it is a notice about a commencement
    signed: date | None = None  # the day in its signature
    signer: str = ""  # the line above that day
    own: str = ""  # the policy whose text it is; empty when it is about one
    policy: bool = False  # it is itself a policy: "本办法自D起施行"
    issued: bool = False  # it is a notice, decision, ... of whatever subject
    proposed: tuple[Mention, ...] = ()  # whose commencement it only proposes to change
