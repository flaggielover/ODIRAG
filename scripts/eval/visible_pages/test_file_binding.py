"""Synthetic dispatch and replacement replay. No real data, OCR or model calls."""

from dataclasses import dataclass, replace
from itertools import permutations

import pymupdf as pdf
import pytest
from file_binding import Dispatch, Read, register, replay
from physical import Record, contract, stamp

LINE = "  LOCATION {}  TERMS APPLY TO ONE FAMILY"
MISSING = "UNREAD"
VALUE = "5800"
FULL = ("NORTH", "WEST", "SOUTH")
MIXED = ("NORTH", MISSING, "SOUTH")
ASK = contract.Request(1, "quote", True, True)


def make(pages=MIXED, value=VALUE, *, width=520, numbered=False):
    with pdf.open() as doc:
        for i, tag in enumerate(pages, 1):
            section = f"  {i}" if numbered else ""
            page = doc.new_page(width=width, height=220)
            if tag != "BLANK":
                page.insert_text(
                    (20, 80), "GRANT " + value + LINE.format(tag) + section, fontsize=13
                )
            if tag == MISSING:
                page.insert_text((20, 140), "GRANT 3800", render_mode=3, fontsize=13)
        return doc.tobytes(no_new_id=True)


def key_for(raw, **changes):
    return replace(
        Dispatch(1, "甲平台", "doc", 1, 42, "通知.pdf", 7, stamp(raw), 3, False),
        **changes,
    )


@dataclass(frozen=True)
class Case:
    key: Dispatch
    raw: bytes
    candidate: Record
    read: Read
    request: contract.Request
    quote: contract.Quote

    def run(self):
        return replay(
            self.key, self.raw, self.candidate, self.read, self.request, self.quote
        )


def sample(pages=MIXED, value=VALUE, page=1, *, width=520, numbered=False, **changes):
    raw = make(pages, value, width=width, numbered=numbered)
    key = key_for(raw, count=len(pages), **changes)
    active, candidate = register(key, raw)
    trust = Read(active, active.receipt, active.receipt, True, True)
    return Case(
        key,
        raw,
        candidate,
        trust,
        replace(ASK, page=page),
        contract.Quote(active.receipt, page, 6, value),
    )


@pytest.fixture(scope="module")
def partial():
    return sample()


@pytest.fixture(scope="module")
def restored():
    return sample(FULL, generation=8)


KEYS = (
    ("source_id", 2),
    ("source_name", "乙平台"),
    ("document_id", "doc2"),
    ("version", 2),
    ("attachment_id", 43),
    ("filename", "异名.pdf"),
    ("generation", 8),
    ("canonical", True),
)


@pytest.mark.parametrize("field,changed", KEYS)
def test_same_bytes_never_reuse_a_different_assignment(partial, field, changed):
    key = replace(partial.key, **{field: changed})
    active, other = register(key, partial.raw)
    assert active.receipt != partial.read.current.receipt
    assert other.pixels == partial.candidate.pixels
    assert replace(partial, key=key).run() is None
    assert replace(partial, candidate=other).run() is None
    assert replace(partial, read=replace(partial.read, current=active)).run() is None
    # Both channel readers and the requested quote may agree on a stale record.
    assert (
        replace(
            partial,
            key=key,
            candidate=other,
            read=replace(partial.read, current=active),
        ).run()
        is None
    )


@pytest.mark.parametrize(
    "field,bad",
    [
        ("source_id", True),
        ("source_id", 1.0),
        ("document_id", ""),
        ("filename", " \n"),
        ("version", True),
        ("attachment_id", 42.0),
        ("generation", 7.0),
        ("count", 3.0),
        ("count", 0),
        ("count", 51),
        ("canonical", 0),
        ("original", "0" * 64),
        ("source_name", "甲平台 "),
    ],
)
def test_type_aliases_or_bad_dispatch_fields(partial, field, bad):
    key = replace(partial.key, **{field: bad})
    with pytest.raises(ValueError, match="dispatch"):
        register(key, partial.raw)
    assert replace(partial, key=key).run() is None
    fake = replace(partial.read.current, identity=key)
    assert replace(partial, read=replace(partial.read, current=fake)).run() is None


@pytest.mark.parametrize(
    "pages",
    [
        ("SOUTH", MISSING, "NORTH"),
        ("NORTH", "SOUTH"),
        ("NORTH", MISSING, MISSING, "SOUTH"),
        ("NORTH", MISSING, "NORTH"),
        ("NORTH", "BLANK", "SOUTH"),
        ("NORTH", MISSING, "EAST"),
        ("NORTH", "WEST", "SOUTH"),
    ],
)
def test_unchanged_cited_value_does_not_bind_new_file(partial, pages):
    if pages == ("NORTH", MISSING, "NORTH"):
        # The identical repeated line disappears in cleaning. It cannot
        # establish density or support a new quote, even if the old one matches.
        duplicate = make(pages)
        assert replace(partial, raw=duplicate).run() is None
        with pytest.raises(ValueError, match="verified density"):
            register(key_for(duplicate), duplicate)
        fresh = sample(pages, numbered=True)
    else:
        fresh = sample(pages)
    assert fresh.run().citation.text == VALUE and partial.run().citation.text == VALUE
    assert fresh.key.original != partial.key.original
    assert replace(partial, raw=fresh.raw).run() is None
    assert replace(partial, raw=fresh.raw, key=fresh.key).run() is None
    assert replace(fresh, candidate=partial.candidate).run() is None
    assert replace(fresh, quote=partial.quote).run() is None
    assert replace(fresh, read=partial.read).run() is None


@pytest.mark.parametrize("lane", ["current", "lexical", "vector"])
def test_recovery_requires_current_file_and_both_generations(partial, restored, lane):
    stale = replace(restored.read, **{lane: getattr(partial.read, lane)})
    assert replace(restored, read=stale).run() is None
    assert replace(
        restored, request=replace(ASK, intent="amount")
    ).run() == contract.Visible(VALUE, (), restored.quote)
    assert (
        replace(partial, request=replace(ASK, intent="amount")).run().citation is None
    )


@pytest.mark.parametrize("field", ["pixels", "reasons", "baseline_ocr"])
def test_unchanged_page_receipt_does_not_clear_changed_diagnostics(partial, field):
    old = getattr(partial.candidate, field)
    changed = not old if field == "baseline_ocr" else (old[1], old[0], *old[2:])
    assert old != changed
    altered = replace(partial.candidate, **{field: changed})
    assert replace(partial, candidate=altered).run() is None


@pytest.mark.parametrize(
    "malformed", ["reorder", "renumber", "omit", "insert", "replace", "job", "protocol"]
)
def test_repinning_a_local_report_never_updates_authority(partial, malformed):
    old = partial.candidate
    first, middle, last = old.report.pages
    alternate = {
        "reorder": (last, middle, first),
        "renumber": (replace(last, number=1), middle, replace(first, number=3)),
        "omit": (first, last),
        "insert": (first, middle, middle, last),
        "replace": (first, replace(first, number=2), last),
    }
    report = replace(old.report, pages=alternate.get(malformed, old.report.pages))
    if malformed == "job":
        report = replace(report, job=stamp(b"other-task"))
    if malformed == "protocol":
        report = replace(report, version=stamp(b"other-version"))
    pin = contract.fingerprint(report)
    assert pin != old.source.receipt
    fake = replace(
        old,
        report=report,
        source=replace(old.source, receipt=pin, job=report.job),
        trust=contract.Trust(pin, pin, pin, True, True),
    )
    assert (
        replace(
            partial, candidate=fake, quote=replace(partial.quote, snapshot=pin)
        ).run()
        is None
    )
    # Keeping the external receipt while changing the candidate also fails.
    shown = replace(partial, candidate=replace(old, report=report)).run()
    assert shown is None or (
        not shown.citation and not shown.missing and VALUE not in shown.text
    )


@pytest.mark.parametrize("page", [1, 2, 3])
@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("value", [VALUE, "2025-08-16"])
def test_two_missing_are_reported_in_physical_order(page, canonical, value):
    order = [MISSING, MISSING]
    order.insert(page - 1, "NORTH")
    # Enough text for the unchanged 20 characters per physical page.
    order[page - 1] = "NORTH COAST DISTRICT"
    # Long lines clipped at width 520 cannot support a readable page.
    with pytest.raises(ValueError, match="verified density"):
        sample(order, value, page, canonical=canonical)
    target = sample(order, value, page, width=720, canonical=canonical)
    missing = tuple(p for p in range(1, 4) if p != page)
    displayed = target.run()
    warning = f"附件不完整，第{missing[0]}、{missing[1]}页未核实。"
    assert displayed == contract.Visible(
        warning + f"仅摘录第{page}页原文，不能确认现行结论。{value}",
        missing,
        target.quote,
    )
    for intent in contract.INTENTS - {"quote"}:
        shown = replace(target, request=replace(target.request, intent=intent)).run()
        assert shown == contract.Visible(
            warning + "无法提供已核实的答复。", missing, None
        )
    for n in missing:
        assert target.candidate.report.pages[n - 1].text == ""
        shown = replace(
            target,
            request=replace(target.request, page=n),
            quote=replace(target.quote, page=n),
        ).run()
        assert (
            shown.missing == missing
            and shown.citation is None
            and value not in shown.text
        )


@pytest.mark.parametrize("order", list(permutations(MIXED)))
def test_one_missing_and_identical_value_on_both_siblings(order):
    n = order.index("NORTH") + 1
    trial = sample(order, page=n)
    assert trial.run().missing == (order.index(MISSING) + 1,)
    assert trial.run().citation.page == n
    other = order.index("SOUTH") + 1
    assert replace(trial, quote=replace(trial.quote, page=other)).run().citation is None
    assert replace(trial, quote=replace(trial.quote, start=7)).run().citation is None


def test_permissions_and_independent_decisions(partial):
    with pytest.raises(LookupError):
        replace(partial, read=None).run()
    for ok in (False, 1, None):
        assert replace(partial, read=replace(partial.read, authorized=ok)).run() is None
    denied = replace(partial, read=replace(partial.read, evidence_ok=False)).run()
    assert not denied.citation and denied.missing == (2,) and VALUE not in denied.text
    for req in [replace(ASK, trial=False), replace(ASK, can_warn=False)]:
        rejected = replace(partial, request=req).run()
        assert (
            not rejected.citation
            and not rejected.missing
            and VALUE not in rejected.text
        )


@pytest.mark.parametrize("field", ["reasons", "pixels", "slot", "scale"])
def test_no_mutable_diagnostic_slots(field):
    trial = sample()
    old = trial.candidate
    if field == "reasons":
        bad = replace(old, reasons=list(old.reasons))
    elif field == "pixels":
        bad = replace(old, pixels=list(old.pixels))
    elif field == "slot":
        bad = replace(old, pixels=(list(old.pixels[0]), *old.pixels[1:]))
    else:
        first = (list(old.pixels[0][0]), *old.pixels[0][1:])
        bad = replace(old, pixels=(first, *old.pixels[1:]))
    assert replace(trial, candidate=bad).run() is None
