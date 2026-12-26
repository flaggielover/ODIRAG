"""Fixture-only controls for information loss before projecting the six v1 fields.

No OCR engine or runtime gate. Do not use these synthetic loopbacks as observations.
"""

import json
import os
import runpy
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[3]
V1 = runpy.run_path(str(ROOT / "scripts/eval/ocr_page_contract.py"))
MODE = os.environ["EXPERIMENT_LAYER"]
assert MODE in ("fields", "digest", "receipt")


@dataclass(frozen=True)
class FixturePage:
    job: str
    original: str
    physical: int
    raster: str
    source: str
    revision: str
    method: str
    text: str
    quality: str


def _hash(value):
    return sha256(value).hexdigest()


@pytest.fixture(scope="module")
def trusted():
    # Equal native text on distinct physical pages. A raster-only middle page.
    labels = ("REPEATED HEADER", "NEW RULE ARTICLE SEVEN", "REPEATED HEADER")
    with pymupdf.open() as pdf:
        for i, label in enumerate(labels, 1):
            page = pdf.new_page()
            if i != 2:
                page.insert_text((40 * i, 60), label)
            else:
                with pymupdf.open() as scan:
                    layer = scan.new_page()
                    layer.insert_text((35, 90), label)
                    assert layer.get_text().strip() == label
                    pix = layer.get_pixmap()
                    page.insert_image(page.rect, pixmap=pix)
        raw = pdf.tobytes()
    # Observer records the input independently. Page 2's known output is a
    # synthetic label, never obtained from the candidate returning its page.
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        assert len(pdf) == 3
        assert pdf[0].get_text().strip() == pdf[2].get_text().strip() == labels[0]
        assert not pdf[1].get_text() and len(pdf[1].get_images()) == 1
        assert pdf[1].get_pixmap().samples == pix.samples
        items = tuple(
            FixturePage(
                f"task-B-{i}",
                _hash(raw),
                i,
                _hash(page.get_pixmap().samples),
                "synthetic-attachment-1",
                "current",
                "ocr-v1" if i == 2 else "native-v1",
                _hash(labels[i - 1].encode()),
                "verified-fixture",
            )
            for i, page in enumerate(pdf, 1)
        )
    assert items[0].text == items[2].text and items[0].raster != items[2].raster
    return items, labels


def loopback(tmp_path, key, **fields):
    # Use the actual #64 tool. All 67 rows are public, positive loopback
    # controls. Candidate-specific extra observations never enter its schema.
    rows = V1["_load_matrix"]()
    rows[key].update(fields)
    path = tmp_path / "loopback.jsonl"
    path.write_text("".join(json.dumps({"id": k, **v}) + "\n" for k, v in rows.items()))
    return V1["compare"](path)


@pytest.mark.parametrize(
    "fault",
    [
        "ok",
        "prior-job",
        "prior-version",
        "foreign-attachment",
        "source-mismatch",
        "metadata-reuse",
        "different-protocol",
        "unread-quality",
        "wrong-page",
        "repeated-page-swapped",
        "relabelled-raster",
        "altered-text",
        "stale-citation",
        "altered-quote",
        "wrong-offset",
        "citation-other-document",
        "cited-page-shift",
    ],
)
def test_which_faults_are_observable(tmp_path, trusted, fault):
    ledger, labels = trusted
    slots = list(ledger)
    quote = "ARTICLE SEVEN"
    start = labels[1].index(quote)
    end = start + len(quote)
    citation = ledger[1]
    cited_page = 2
    if fault == "repeated-page-swapped":
        slots[0], slots[2] = slots[2], slots[0]
    elif fault == "prior-job":
        slots[1] = replace(slots[1], job="task-A-2")
    elif fault == "prior-version":
        slots[1] = replace(slots[1], revision="withdrawn")
    elif fault == "foreign-attachment":
        slots[1] = replace(slots[1], source="synthetic-attachment-2")
    elif fault == "source-mismatch":
        slots[1] = replace(slots[1], original=_hash(b"unrelated synthetic source"))
    elif fault == "metadata-reuse":
        slots[2] = replace(slots[2], job="task-A-3", revision="superseded")
    elif fault == "different-protocol":
        slots[1] = replace(slots[1], method="ocr-v0")
    elif fault == "unread-quality":
        slots[1] = replace(slots[1], quality="low-word")
    elif fault == "wrong-page":
        slots[2] = replace(slots[2], physical=1)
    elif fault == "relabelled-raster":
        slots[2] = replace(slots[2], raster=ledger[0].raster)
    elif fault == "altered-text":
        slots[1] = replace(slots[1], text=_hash(b"REPLACEMENT ARTICLE"))
    elif fault == "stale-citation":
        citation = replace(citation, job="task-A-2")
    elif fault == "altered-quote":
        quote = "ARTICLE EIGHT"
    elif fault == "wrong-offset":
        start -= 1
    elif fault == "citation-other-document":
        citation = replace(citation, source="foreign-attachment")
    elif fault == "cited-page-shift":
        cited_page = 3
    else:
        assert fault == "ok"

    errors = loopback(tmp_path, "ocr-fixed-rebuilt", cited=[cited_page])
    assert errors == (["ocr-fixed-rebuilt cited"] if fault == "cited-page-shift" else [])
    # Nested observation scopes, not an implementation or a policy decision.
    detected = bool(errors)
    if MODE != "fields":
        detected |= [(x.original, x.text) for x in slots] != [(x.original, x.text) for x in ledger]
    if MODE == "receipt":
        detected |= tuple(slots) != ledger
        detected |= citation != ledger[1]
        detected |= labels[1][start:end] != quote
    assert detected == (fault != "ok"), fault


# A fixed Chinese rendering here is an exact fixture, not a prescription for
# wording in a UI. Each row specifies the independently authored visible text.
NOTICE = "附件不完整。第1、4页未核实。仅摘录第2页原文，无法确认现行标准。"
QUOTE = "每艘补助为5万元。"
REFUSE = "附件不完整。第3页未核实，无法确认现行金额。"
PRIVATE = "无法提供该资料。"
VIEWS = [
    ("two-gaps", NOTICE + QUOTE, [1, 4], [2]),
    ("deny-amount", REFUSE, [3], []),
    ("deny-withdrawn", PRIVATE, [], []),
    ("deny-stale-vector", PRIVATE, [], []),
    ("read-error", "", [], []),
]


@pytest.mark.parametrize("case,display,warning,cited", VIEWS)
def test_visible_control(tmp_path, case, display, warning, cited):
    assert not loopback(tmp_path, case, notice=warning, cited=cited)
    if cited:
        assert display.startswith(NOTICE) and display.endswith(QUOTE)
    else:
        assert QUOTE not in display


@pytest.mark.parametrize(
    "row,rendered",
    [
        (0, QUOTE),
        (0, NOTICE.replace("1、4", "1") + QUOTE),
        (0, NOTICE.replace("第2", "第3") + QUOTE),
        (0, NOTICE.replace("无法确认", "已确认") + QUOTE),
        (0, NOTICE + "每艘补助为8万元。"),
        (1, REFUSE + QUOTE),
        (1, REFUSE.replace("3", "1")),
        (2, REFUSE),
        (3, QUOTE),
        (4, "第3页"),
    ],
    ids=[
        "no-notice",
        "missing-gap",
        "wrong-excerpt",
        "current-claim",
        "wrong-amount",
        "refusal-leak",
        "wrong-notice",
        "withdrawn-leak",
        "stale-leak",
        "abort-leak",
    ],
)
def test_visible_fault(tmp_path, row, rendered):
    case, display, warning, cited = VIEWS[row]
    detected = bool(loopback(tmp_path, case, notice=warning, cited=cited))
    if MODE == "receipt":
        detected |= display != rendered
    assert detected


@pytest.mark.parametrize(
    "case,changed",
    [
        ("two-gaps", {"notice": [1]}),
        ("first-gap", {"cited": [1]}),
        ("middle-gap", {"missing": []}),
        ("blank-gap", {"cited": [1]}),
        ("all-missing", {"decision": "excerpt"}),
        ("deny-cross-page", {"decision": "normal"}),
        ("deny-withdrawn", {"notice": [3]}),
        ("read-error", {"decision": "refuse"}),
        ("ocr-fixed-old-index", {"decision": "normal"}),
    ],
)
def test_explicit_structured_changes(tmp_path, case, changed):
    assert loopback(tmp_path, case, **changed) == [case + " " + next(iter(changed))]


@pytest.mark.parametrize("reuse", ["current", "prior-attempt", "interchanged", "copied"])
def test_even_identical_rendered_pages_keep_distinct_jobs(tmp_path, reuse):
    # Two copies of an identical physical page, with a genuine blank between.
    with pymupdf.open() as source:
        source.new_page().insert_text((40, 60), "REPEATED HEADER")
        source.new_page()
        source.fullcopy_page(0)
        raw = source.tobytes()
    with pymupdf.open(stream=raw, filetype="pdf") as original:
        assert len(original) == 3
        assert not original[1].get_text() and not original[1].get_images()
        assert original[0].get_text() == original[2].get_text() == "REPEATED HEADER\n"
        assert original[0].get_pixmap().samples == original[2].get_pixmap().samples
        fixed = tuple(
            (_hash(raw), p.number + 1, _hash(p.get_pixmap().samples), _hash(p.get_text().encode()))
            for p in original
        )
    # Independent assignments, including the blank page's inspection task.
    scheduled = ("B/1", "B/2", "B/3")
    completed = {
        "current": scheduled,
        "prior-attempt": ("A/1", "B/2", "B/3"),
        "interchanged": ("B/3", "B/2", "B/1"),
        "copied": ("B/1", "B/2", "B/1"),
    }[reuse]
    # Keep every visible identifier and both independently observed digests.
    # No inference from duplicate text or from a duplicate bitmap is valid.
    outgoing = tuple((slot, receipt) for slot, receipt in zip(fixed, completed, strict=True))
    assert tuple(slot for slot, _ in outgoing) == fixed
    detected = bool(loopback(tmp_path, "native-only", cited=[1]))
    if MODE == "receipt":
        detected |= tuple(receipt for _, receipt in outgoing) != scheduled
    assert detected == (reuse != "current")
