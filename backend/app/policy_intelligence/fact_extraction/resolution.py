"""Several statements of one thing: one value when they agree, else a conflict.

Never picks between disagreeing statements (contract 3 of
docs/v2/POLICY_REFACTORING_PLAN.md): the conflict is UNKNOWN and cites them all.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.policy_intelligence.fact_extraction.candidates import (
    Candidate,
    DatedStatement,
    DerivedDate,
)
from app.policy_intelligence.models import EffectModality, FactStatus


def settle(
    name: str,
    found: Sequence[DatedStatement],
    note: str | None = None,
    *,
    unresolved: Sequence[DatedStatement] = (),
) -> Candidate | None:
    """One value from all of the subject's statements of ``name``, or none.

    Agreeing statements give the value (with the first one's evidence);
    statements that disagree give ``{name}_conflict`` and no value, so no
    date is silently picked (round 7). ``unresolved`` statements can contradict
    the value but never supply it.
    """

    if not found:
        return None
    dates = {item.value for item in (*found, *unresolved)}
    if len(dates) == 1:
        first = found[0]
        return Candidate(name, first.value, (first.evidence,), first.rule, note, first.attributes)
    return Candidate(
        f"{name}_conflict",
        sorted(value.isoformat() for value in dates),
        tuple(item.evidence for item in (*found, *unresolved)),
        "statements_disagree",
        note or f"the subject's statements of {name} give different dates; none is chosen",
        status=FactStatus.UNKNOWN,
    )


def settle_effective_on(
    definite: Sequence[DatedStatement], derived: Sequence[DerivedDate]
) -> Candidate | None:
    """The effective date from definite statements and from dated events.

    A stated date outranks a derived one only when both give the same day; when
    the subject's definite statements give different dates, none is chosen.
    """

    dates = {item.value for item in definite} | {item.value for item in derived}
    if len(dates) > 1:
        return Candidate(
            "effective_on_conflict",
            sorted(value.isoformat() for value in dates),
            (
                *(item.evidence for item in definite),
                *(premise for item in derived for premise in item.evidence),
            ),
            "effective_statements_disagree",
            "the subject's own effect statements give different dates; none is chosen",
            status=FactStatus.UNKNOWN,
        )
    if definite:
        stated = definite[0]
        return Candidate(
            "effective_on",
            stated.value,
            (stated.evidence,),
            stated.rule,
            attributes=stated.attributes,
        )
    if derived:
        first = derived[0]
        return Candidate(
            "effective_on",
            first.value,
            first.evidence,
            "effective_on_event_date",
            f"自{first.event}之日起施行: effective date = the stated {first.event} date",
            {"modality": EffectModality.DEFINITE.value, "event": first.event},
            FactStatus.DERIVED,
        )
    return None
