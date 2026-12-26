"""RP-6: indexed SQL date baseline for slot visibility, no legal decisions."""

import sqlite3
from bisect import bisect_right
from contextlib import closing, contextmanager

from model import Event, Log, Query

_VISIBLE = """
SELECT idx FROM (
    SELECT idx, policy, article, rule_name,
           row_number() OVER (
               PARTITION BY policy, article, rule_name ORDER BY batch_rank DESC
           ) AS position
    FROM versions
    WHERE region = ? AND claim = ? AND valid_from <= ? AND valid_until > ?
          AND batch_rank <= ?
)
WHERE position = 1 ORDER BY policy, article, rule_name
"""


@contextmanager
def date_filter(log: Log):
    """Build once per frozen history. The selector is valid inside the context."""
    # Recorded batches may be sparse or exceed SQLite's signed integer range.
    ticks = sorted({event.recorded for event in log.events})
    rank = {value: i for i, value in enumerate(ticks, start=1)}
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(
            """
            CREATE TABLE versions (
                idx INTEGER PRIMARY KEY, region TEXT, claim TEXT,
                policy TEXT, article TEXT, rule_name TEXT, batch_rank INTEGER,
                valid_from INTEGER, valid_until INTEGER
            );
            CREATE INDEX by_slot ON versions
                (region, claim, policy, article, rule_name, batch_rank DESC);
            """
        )
        db.executemany(
            "INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    i,
                    e.region,
                    e.claim,
                    *e.slot,
                    rank[e.recorded],
                    e.start.toordinal(),
                    e.end.toordinal(),
                )
                for i, e in enumerate(log.events)
            ),
        )
        db.commit()

        def select(q: Query, cutoff: int) -> tuple[Event, ...]:
            if type(cutoff) is not int or not 0 <= cutoff <= (
                ticks[-1] if ticks else 0
            ):
                raise ValueError("unpublished knowledge snapshot")
            day = q.valid.toordinal()
            params = q.region, q.claim, day, day, bisect_right(ticks, cutoff)
            return tuple(log.events[idx] for (idx,) in db.execute(_VISIBLE, params))

        yield select
