"""RP-6 public UK wage amendments. Explicit amounts, simulated knowledge order.

Contains public sector information licensed under the Open Government
Licence v3.0. See POLICY_PILOT.md for source and measurement boundaries.
"""

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from xml.etree import ElementTree

from app.policy_intelligence.models import (
    Evidence,
    FactStatus,
    PolicyFact,
    PolicyRecord,
)
from app.policy_intelligence.temporal import PolicyKnowledgeBase, TemporalStatus
from model import Event, Log, Query

CLAIM = "last-admitted-regulation-4-substitution-is-GBP-12.21"
STOP = date(2026, 4, 2)  # End of experiment, not an expiry date.
PARAGRAPHS = ("regulation-1-2", "regulation-1-3", "regulation-2-1", "regulation-2-2")


@dataclass(frozen=True)
class Amendment:
    instrument: str
    start: date
    old: str
    new: str
    xml_sha256: str

    @property
    def url(self):
        return f"https://www.legislation.gov.uk/uksi/{self.instrument}/made/data.xml"

    @property
    def lines(self):
        return (
            f"These Regulations come into force on 1st April {self.start.year}.",
            "These Regulations extend to England and Wales, Scotland and Northern Ireland.",
            "The National Minimum Wage Regulations 2015 are amended as follows.",
            f"In regulation 4 (the national living wage) for “£{self.old}” substitute “£{self.new}”.",
        )

    def check_source(self, raw: bytes):
        """Fail closed on source changes before parsing externally supplied XML."""
        if sha256(raw).hexdigest() != self.xml_sha256:
            raise ValueError(f"source changed, review required: {self.url}")
        root = ElementTree.fromstring(raw)
        for locator, line in zip(PARAGRAPHS, self.lines, strict=True):
            nodes = root.findall(f".//{{*}}P2[@id='{locator}']/{{*}}P2para/{{*}}Text")
            if len(nodes) != 1 or "".join(nodes[0].itertext()) != line:
                raise ValueError(f"source mismatch: {self.url}#{locator}")


SOURCES = (
    Amendment(
        "2024/432",
        date(2024, 4, 1),
        "10.42",
        "11.44",
        "2567f283df56d80ebdfc9c69cda17917a76bf5039adbf02501fffe75b562cf0b",
    ),
    Amendment(
        "2025/401",
        date(2025, 4, 1),
        "11.44",
        "12.21",
        "22616cc40a8bb8e57b9bb9086479b005a41ef455f0de2cd2f55239863339450a",
    ),
    Amendment(
        "2026/357",
        date(2026, 4, 1),
        "12.21",
        "12.71",
        "a148eac49104abb1bf04b732e1c26e1cf14636404f8716d00e684ab992bdde77",
    ),
)


def pilot() -> Log:
    log = Log()
    for tick, row in enumerate(SOURCES, 1):
        text = "\n".join(row.lines)
        event = Event(
            ("uksi/2015/621", "4", "living-wage"),
            "UK",
            CLAIM,
            tick,
            row.start,
            STOP,
            "support" if row.new == "12.21" else "oppose",
            0,
            f"uksi/{row.instrument}/made",
            text,
            Evidence(row.url, 0, len(text), text),
        )
        log = log.append(event)
    return log


def queries() -> tuple[Query, ...]:
    days = (
        date(2024, 3, 31),
        date(2024, 4, 1),
        date(2025, 3, 31),
        date(2025, 4, 1),
        date(2026, 3, 31),
        date(2026, 4, 1),
        STOP,
    )
    return tuple(
        Query("UK", CLAIM, day, (), "three-amendments/1(2)-1(3)-2(1)-2(2)", True)
        for day in days
    )


def commencement(day: date, cutoff: int) -> tuple[TemporalStatus, ...]:
    """Evaluate only instrument commencement. Prefix supplied outside ODIRAG."""
    if type(cutoff) is not int or not 0 <= cutoff <= len(SOURCES):
        raise ValueError("invalid simulated cutoff")
    kb = PolicyKnowledgeBase()
    for row in SOURCES[:cutoff]:
        quote = row.lines[0]
        fact = PolicyFact(
            "effective_on",
            row.start,
            FactStatus.STATED,
            (Evidence(row.url, 0, len(quote), quote),),
            "encoded-1(2)",
        )
        kb.add(PolicyRecord(row.url, row.instrument, {fact.field: fact}))
    return tuple(kb.status_as_of(row.instrument, day).status for row in SOURCES)
