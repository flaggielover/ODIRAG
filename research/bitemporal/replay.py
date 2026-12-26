"""Public version probes, not a legal opinion or a historical tax rate schedule."""

import json
from dataclasses import asdict
from datetime import date, timedelta

from app.policy_intelligence.models import Evidence
from model import Event, Log, Query
from reference import batch

DATES = (date(2005, 1, 1), date(2020, 1, 1))
CLAIM = "section-2-1-text-says-20-percent"
SOURCE = "https://www.legislation.gov.uk/ukpga/1994/23/section/2"
# Exact first Text node in section-2-1/P2para, itertext() joined without a separator.
TEXTS = (
    (
        "Subject to the following provisions[and to the provisions of section 29A] of this section "
        ". . ., VAT shall be charged at the rate of 17.5 per cent. and shall be charged—"
    ),
    (
        "Subject to the following provisions and to the provisions of section 29A of this section "
        ". . ., VAT shall be charged at the rate of  20 per cent  and shall be charged—"
    ),
)


def pilot():
    log = Log()
    for tick, (day, text) in enumerate(zip(DATES, TEXTS, strict=True), 1):
        log = log.append(
            Event(
                ("ukpga/1994/23", "2(1)", "stated-rate"),
                "UK",
                CLAIM,
                tick,
                day,
                day + timedelta(days=1),
                "oppose" if tick == 1 else "support",
                0,
                day.isoformat(),
                text,
                Evidence(SOURCE, 0, len(text), text),
            )
        )
    return log


def question(day):
    return Query("UK", CLAIM, day, (), "section-2-1/first-text", day in DATES)


def export(proof):
    data = asdict(proof)
    for row, step in zip(data["steps"], proof.steps, strict=True):
        row["rule"]["text_sha256"] = step.rule.digest
    return json.dumps(data, default=str, ensure_ascii=False, sort_keys=True)


if __name__ == "__main__":
    for v in DATES:
        for k in (1, 2):
            print(export(batch(pilot(), question(v), k)))
