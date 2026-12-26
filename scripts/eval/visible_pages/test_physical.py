"""Only synthetic public fixtures. No scores influence the classifier."""

import math
from dataclasses import replace
from itertools import permutations, product

import physical as run
import pymupdf as pdf
import pytest
from matrix import different, source
from physical import contract, decide, inspect, stamp

VALUE = "5800"
STALE = "3800"
LABEL = "RESEARCH GRANT AMOUNT "
LINE = LABEL + VALUE
PREV = LABEL + STALE
TICKET = b"local-synthetic"
OFF = len(LABEL)


def build(path, mode):
    if mode in ("native", "scan", "stale", "transparent", "overlay", "ghost", "white"):
        source(path, mode, LINE, PREV)
        return path.read_bytes()
    return different(path, mode, LINE, PREV)


def assemble(path, order, extra=None):
    with pdf.open() as doc:
        for label in order:
            with pdf.open(stream=build(path, label)) as src:
                if label == "native" and extra:
                    src[1].insert_text((20, 200), extra, fontsize=14)
                doc.insert_pdf(src, from_page=1, to_page=1)
        return doc.tobytes()


@pytest.mark.parametrize(
    "order", list(permutations(("native", "stale", "empty-image")))
)
def test_three_pages_two_missing(tmp_path, order):
    raw = assemble(tmp_path / "x.pdf", order)
    with pytest.raises(ValueError, match="density"):
        inspect(raw, 3, ticket=TICKET)
    raw = assemble(
        tmp_path / "long.pdf", order, "FUNDING DECISIONS FOR THE NORTH COAST DISTRICT"
    )
    record = inspect(raw, 3, ticket=TICKET)
    n = order.index("native") + 1
    missing = tuple(i for i in (1, 2, 3) if i != n)
    check = decide(record, n, OFF, VALUE)
    assert check.audit.status == "partial" and check.audit.decision == "excerpt"
    assert check.visible.citation == contract.Quote(
        record.source.receipt, n, OFF, VALUE
    )
    assert check.visible.missing == missing
    assert (
        check.visible.text
        == f"附件不完整，第{missing[0]}、{missing[1]}页未核实。仅摘录第{n}页原文，不能确认现行结论。{VALUE}"
    )
    assert not check.release_authorized
    for denied in missing:
        assert record.report.pages[denied - 1].text == ""
        assert not decide(record, denied, OFF, STALE).visible.citation
    for change in [
        {"trial": False},
        {"can_warn": False},
        {"intent": "amount"},
        {"intent": "negative"},
        {"intent": "cross-page"},
    ]:
        denied = decide(record, n, OFF, VALUE, **change)
        assert denied.audit.decision == "refuse" and not denied.visible.citation
        assert VALUE not in denied.visible.text and STALE not in denied.visible.text


@pytest.mark.parametrize(
    "mode,rotate",
    list(
        product(
            ("native", "white", "stale", "overlay", "ghost", "transparent"),
            (0, 90, 180, 270),
        )
    ),
)
def test_rotated_fields(tmp_path, mode, rotate):
    raw = build(tmp_path / "x.pdf", mode)
    with pdf.open(stream=raw) as doc:
        doc[1].set_rotation(rotate)
        payload = doc.tobytes()
    record = inspect(payload, 3, ticket=TICKET)
    target = record.report.pages[1]
    assert target.state == ("native" if mode == "native" else "unread")
    assert STALE not in target.text
    assert not decide(record, 2, OFF, STALE).visible.citation
    assert bool(decide(record, 2, OFF, VALUE).visible.citation) == (mode == "native")


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    path = tmp_path_factory.mktemp("recovered") / "x.pdf"
    return [
        inspect(build(path, mode), 3, ticket=TICKET) for mode in ("white", "native")
    ]


@pytest.mark.parametrize(
    "fault",
    [
        "withdraw",
        "vector",
        "lexical",
        "old",
        "current",
        "missing",
        "receipt",
        "moved",
        "source",
        "sibling",
        "denied",
        "trial",
        "label",
        "page",
        "offset",
        "hidden",
        "job",
        "wrong-version",
    ],
)
def test_unchanged_sibling_is_not_a_stale_bypass(pair, fault):
    before, after = pair
    assert before.source.receipt != after.source.receipt
    ref = contract.Quote(before.source.receipt, 1, 7, "TRANSPORT PLAN")
    req = contract.Request(1, "quote", True, True)
    src, report, trust = before.source, before.report, before.trust
    assert contract.decide(src, report, trust, req, ref).visible.citation == ref
    if fault == "withdraw":
        trust = replace(trust, authorized=False)
    if fault == "vector":
        trust = replace(trust, vector=after.source.receipt)
    if fault == "lexical":
        trust = replace(trust, lexical=after.source.receipt)
    if fault == "old":
        src, report, trust = after.source, after.report, after.trust
    if fault == "current":
        trust = after.trust
    if fault == "missing":
        trust = None
    if fault == "receipt":
        src = replace(src, receipt=after.source.receipt)
    if fault == "moved":
        report = replace(report, pages=report.pages[::-1])
    if fault == "source":
        src = replace(src, original=after.source.original)
    if fault == "sibling":
        report = replace(report, pages=after.report.pages)
    if fault == "denied":
        trust = replace(trust, evidence_ok=False)
    if fault == "trial":
        req = replace(req, trial=False)
    if fault == "label":
        ref = replace(ref, text="PUBLIC")
    if fault == "page":
        ref = replace(ref, page=3)
    if fault == "offset":
        ref = replace(ref, start=8)
    if fault == "hidden":
        req = replace(req, can_warn=False)
    if fault == "job":
        src = replace(src, job=stamp(b"other"))
    if fault == "wrong-version":
        report = replace(report, version=stamp(b"future"))
    result = contract.decide(src, report, trust, req, ref)
    assert (
        not result.visible.citation
        and ref.text not in result.visible.text
        and not result.release_authorized
    )
    if fault in (
        "withdraw",
        "vector",
        "lexical",
        "old",
        "current",
        "missing",
        "receipt",
        "moved",
        "source",
        "sibling",
    ):
        assert not result.visible.missing and "第" not in result.visible.text


@pytest.mark.parametrize(
    "mean,word,fields,valid",
    [
        (0.85, 0.85, True, True),
        (0.84, 0.84, True, False),
        (0.94, 0.849999, True, False),
        (0.94, 0.92, False, False),
        (0.85, 0.95, True, False),
        (0.90, math.nan, True, False),
        (math.inf, 0.90, True, False),
    ],
)
def test_contract_quality_only(pair, mean, word, fields, valid):
    previous, _ = pair
    first, missing, last = previous.report.pages
    ocr = contract.Page(1, "ocr", first.text, mean, word, fields)
    report = replace(previous.report, pages=(ocr, missing, last))
    receipt = (
        contract.fingerprint(report)
        if math.isfinite(mean + word)
        else previous.source.receipt
    )
    trial = replace(
        previous,
        report=report,
        source=replace(previous.source, receipt=receipt),
        trust=contract.Trust(receipt, receipt, receipt, True, True),
    )
    result = decide(trial, 1, 7, "TRANSPORT PLAN")
    assert bool(result.visible.citation) == valid
    assert not result.release_authorized
    if not valid:
        assert result.audit.status == "invalid"


@pytest.mark.parametrize("fault", ["over", "count", "budget", "boolean", "limit"])
def test_fail_before_any_render(monkeypatch, fault):
    with pdf.open() as doc:
        count = {"limit": 51, "budget": 6}.get(fault, 1)
        for _ in range(count):
            doc.new_page(width=3000 if fault == "over" else 900, height=900)
        raw = doc.tobytes()

    def unexpected(*args, **kwargs):
        raise AssertionError("early render")

    monkeypatch.setattr(pdf.Page, "get_pixmap", unexpected)
    with pytest.raises(ValueError):
        inspect(raw, {"count": 2, "boolean": True}.get(fault, count), ticket=TICKET)


def test_whole_document_density_checked():
    with pdf.open() as doc:
        doc.new_page().insert_text((20, 20), "sparse")
        raw = doc.tobytes()
    with pytest.raises(ValueError, match="density"):
        inspect(raw, 1, ticket=TICKET)


def test_repaired_container(tmp_path):
    raw = build(tmp_path / "x.pdf", "native")
    with pytest.raises(ValueError):
        inspect(raw[: raw.rfind(b"xref")], 3, ticket=TICKET)


@pytest.mark.parametrize(
    "order", list(permutations(("native", "stale", "empty-image")))
)
def test_hidden_content_must_not_subsidize_density(tmp_path, order):
    raw = assemble(tmp_path / "x.pdf", order, "LOCAL GRANT")
    parsed = run.PdfParser().parse(raw)
    assert sum(map(len, parsed.pages)) >= 60
    with pytest.raises(ValueError, match="density"):
        inspect(raw, 3, ticket=TICKET)
