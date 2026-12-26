"""Explicit offline only. Each synthetic issuer and link is provided independently."""

from dataclasses import replace
from datetime import date
from itertools import product

import pytest
from sqlalchemy import select

from app.models import Attachment, Chunk, Document, Source
from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.notice_relations import EventOwner, conflict
from app.retrieval import RetrievalHit

from .notice_identity_probe import Docket, Issuer, Observed, Record, Register, _event, audit
from .qualified_policy_probe import qualified
from .replay_policy_identity import FIELDS, FOREIGN, HEADINGS, NUMBER, TITLE, _index

YUN = Issuer("云岚市人力资源和社会保障局", "云人社", "yun.example.gov")
JIN = Issuer("金梧市人力资源和社会保障局", "金人社", "jin.example.gov")
OWNER = Record("a", 1, TITLE, NUMBER, YUN, date(2021, 5, 1), FIELDS["start"][0])
# This additional external instrument and its reviewed link were absent from d5ab955.
OTHER = Record(
    "external-36",
    3,
    "金梧市创业场租补贴办法",
    FOREIGN,
    JIN,
    date(2021, 3, 1),
    "本办法自2023年5月1日起施行。",
)
NOTICE = Record(
    "n", 1, "关于修订创业场租补贴的通知", None, JIN, date(2025, 5, 1), FOREIGN + FIELDS["start"][1]
)
LINK = Docket(OWNER, NOTICE, OTHER, date(2026, 1, 1))
ROWS = (Observed(OWNER, 1, "ca"), Observed(NOTICE, 2, "cn"))


REGISTRY = Register((OWNER, OTHER), ((NOTICE, OTHER),))


def diagnose(docket, rows, hits):
    return audit(REGISTRY, docket, rows, hits)


def _hit(row):
    d = row.record
    return RetrievalHit(
        row.chunk_id,
        d.doc_id,
        d.body,
        d.title,
        d.url,
        1.0,
        metadata={
            "source_id": row.source_id,
            "issuing_authority": d.issuer.authority,
            "official_status": "official",
            "document_number": d.number,
            "document_version": d.version,
            "publish_date": d.published.isoformat(),
            "chunk_index": 0,
        },
    )


HITS = tuple(map(_hit, ROWS))


async def _seed(app, client, auth_headers, docket):
    async with app.state.database.session_factory() as session:
        for record in (docket.asked, docket.notice):
            issuer = record.issuer
            source = Source(
                source_key=issuer.host,
                domain=issuer.host,
                name=issuer.authority,
                homepage_url="https://" + issuer.host,
                official_status="official",
            )
            doc = Document(
                document_id=record.doc_id,
                source=source,
                title=record.title,
                source_url=record.url,
                publish_date=record.published,
                document_number=record.number,
                content=record.body,
                issuing_authority=issuer.authority,
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()


async def _inventory(app, docket):
    async with app.state.database.session_factory() as session:
        # SQLite test DB is isolated and quiescent; also count unindexed documents.
        docs = (await session.scalars(select(Document))).all()
        chunks = (await session.scalars(select(Chunk))).all()
        if (
            len(docs) != 2
            or len(chunks) != 2
            or (await session.scalar(select(Attachment.id))) is not None
        ):
            return ()
        rows = []
        for expected in [docket.asked, docket.notice]:
            doc = next((d for d in docs if d.document_id == expected.doc_id), None)
            if doc is None or doc.final_status != "approved" or doc.source_url != expected.url:
                return ()
            src = await session.get(Source, doc.source_id)
            if not src or not src.enabled or src.domain != expected.issuer.host:
                return ()
            if src.official_status != "official" or src.name != doc.issuing_authority:
                return ()
            chunk = next((c for c in chunks if c.document_id == doc.id), None)
            if not chunk or chunk.content != doc.content or chunk.chunk_index != 0:
                return ()
            if any(
                v is not None
                for v in (chunk.attachment_id, chunk.attachment_snapshot, chunk.page_number)
            ):
                return ()
            observed = Record(
                doc.document_id,
                doc.version,
                doc.title,
                doc.document_number,
                replace(expected.issuer, authority=doc.issuing_authority),
                doc.publish_date,
                doc.content,
            )
            rows.append(Observed(observed, doc.source_id, chunk.chunk_id))
        return tuple(rows)


@pytest.mark.parametrize(
    "heading,reviewed", product(("plain", "quoted", "prefix", "suffix"), [True, False])
)
async def test_diagnostic(app, client, auth_headers, heading, reviewed, monkeypatch):
    docket = replace(LINK, asked=replace(OWNER, title=HEADINGS[heading]))
    if reviewed:
        await _seed(app, client, auth_headers, docket)
    else:
        await _index(app, client, auth_headers, heading, "start", "foreign")
    rows = await _inventory(app, docket)
    assert bool(rows) is reviewed
    gate = EvidenceSufficiencyGate.assess
    seen = {}

    def observe(self, query, hits):
        actual = gate(self, query, hits)
        if query not in seen:
            seen[query] = tuple(hits)
        return actual

    monkeypatch.setattr(EvidenceSufficiencyGate, "assess", observe)
    for name in (TITLE, f"《{TITLE}》", f"《{TITLE}》（{NUMBER}）", f"文件（{NUMBER}）", NUMBER):
        query = name + "何时施行？"
        r = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        r.raise_for_status()
        hits = seen[query]
        assert {h.document_id for h in hits} == {"a", "n"}
        q, alt = qualified(query, hits)
        before = gate(EvidenceSufficiencyGate(), q, alt)
        assert not before.sufficient and before.reason == "conflicting_evidence"
        assert diagnose(None, rows, hits) is None
        for pool in [hits, hits[::-1]]:
            review = Register((docket.asked, OTHER), REGISTRY.links)
            proof = audit(review, docket, rows, pool)
            assert bool(proof) is reviewed
            if proof:
                by_id = {h.document_id: h for h in pool}
                event = _event(by_id["a"], by_id["n"])
                assert event.clause == proof.event and proof.identities[0] == (
                    OTHER.doc_id,
                    OTHER.url,
                )
                assert conflict([event], by_id["a"].title)
                hypothetical = replace(
                    event, owner=EventOwner.OTHER, subjects=(proof.identities[0][0],)
                )
                assert not conflict([hypothetical], by_id["a"].title)
        assert gate(EvidenceSufficiencyGate(), q, alt) == before
    assert len(seen) == 5
    print(
        "IDENTITY",
        heading,
        "augmented" if reviewed else "original",
        len(seen),
        "eligible" if reviewed else "unresolved",
    )


def test_typed_reachability_with_foreign_witness_cannot_cancel_another_event():
    target, notice = HITS
    bare = _event(target, notice)
    assert bare.owner is EventOwner.UNCERTAIN and conflict([bare], target.title)
    assert diagnose(LINK, ROWS, HITS).event == bare.clause
    # Isolate just the reachability effect, never pass the revised event into the API.
    other = replace(bare, owner=EventOwner.OTHER, subjects=(OTHER.doc_id,))
    assert not conflict([other], target.title)
    direct = _event(target, replace(notice, content=NUMBER + FIELDS["start"][1]))
    assert direct.owner is EventOwner.TARGET
    for ordering in ((other, direct), (direct, other)):
        assert conflict(ordering, target.title)


@pytest.mark.parametrize(
    "metadata",
    [
        {"document_version": 2},
        {"document_version": True},
        {"official_status": "unknown"},
        {"source_id": 1},
        {"source_id": 2.0},
        {"issuing_authority": YUN.authority},
        {"document_number": FOREIGN},
        {"attachment_id": 9},
        {"page_number": 1},
        {"chunk_index": 1},
        {"chunk_index": False},
        {"target_document_number": NUMBER},
        {"target_document_version": 2},
    ],
)
def test_forged_hit_cannot_supply_an_exclusion(metadata):
    a, n = HITS
    assert diagnose(LINK, ROWS, [a, replace(n, metadata={**n.metadata, **metadata})]) is None


@pytest.mark.parametrize(
    "change",
    [
        {"content": FOREIGN + "施行日期推迟至2026年1月1日"},
        {"source_url": OWNER.url},
        {"source_url": NOTICE.url + ".evil"},
        {"title": TITLE},
        {"chunk_id": "other"},
        {"document_id": "other"},
    ],
)
def test_wrong_or_truncated_hit(change):
    a, n = HITS
    assert diagnose(LINK, ROWS, [a, replace(n, **change)]) is None


@pytest.mark.parametrize(
    "content",
    [
        NUMBER + FIELDS["start"][1],
        FOREIGN + "和" + NUMBER + FIELDS["start"][1],
        FOREIGN + FIELDS["start"][1] + NUMBER + FIELDS["start"][1],
        FOREIGN + FIELDS["start"][1] + "上述调整同时适用于《" + TITLE + "》。",
        "依据" + FOREIGN + "，" + NUMBER + FIELDS["start"][1],
        "拟将" + FOREIGN + FIELDS["start"][1],
        "《" + TITLE + "》（" + FOREIGN + "）" + FIELDS["start"][1],
        FOREIGN + FIELDS["start"][1] + "此说法不实。",
        "东" + FOREIGN + FIELDS["start"][1],
        FOREIGN.replace("36", "3 6") + FIELDS["start"][1],
    ],
)
def test_scope_is_not_a_number_search_even_if_full_text_is_available(content):
    expanded = replace(NOTICE, body=content)
    revision = replace(LINK, notice=expanded)
    fresh = (ROWS[0], replace(ROWS[1], record=expanded))
    pool = tuple(map(_hit, fresh))
    assert diagnose(revision, fresh, pool) is None
    reviewed = Register((OWNER, OTHER), ((expanded, OTHER),))
    assert audit(reviewed, revision, fresh, pool) is None
    assert diagnose(LINK, fresh, HITS) is None


@pytest.mark.parametrize(
    "patch",
    [
        {"title": f"关于修订《{TITLE}》施行日期的通知"},
        {"title": f"关于修订{NUMBER}的通知"},
        {"title": "关于修订创业场租补贴的通知（征求意见稿）"},
        {"title": "关于修订创业场租补贴的通知（附件）"},
    ],
)
def test_heading_cannot_be_ignored(patch):
    doc = replace(NOTICE, **patch)
    rows = (ROWS[0], replace(ROWS[1], record=doc))
    assert diagnose(replace(LINK, notice=doc), rows, list(map(_hit, rows))) is None
    reviewed = Register((OWNER, OTHER), ((doc, OTHER),))
    assert audit(reviewed, replace(LINK, notice=doc), rows, list(map(_hit, rows))) is None


def test_extra_or_missing_records_stop_scope_even_if_not_retrieved():
    correction = replace(NOTICE, doc_id="c", body=NUMBER + FIELDS["start"][1])
    another = Observed(correction, 2, "cc")
    for rows, pool in (
        ((*ROWS, another), HITS),
        (ROWS, (*HITS, _hit(another))),
        ((*ROWS, another), (*HITS, _hit(another))),
        (ROWS[1:], HITS),
        (ROWS, HITS[:1]),
        ((ROWS[0], ROWS[0]), HITS),
        (ROWS, (HITS[1], HITS[1])),
    ):
        assert diagnose(LINK, rows, pool) is None


@pytest.mark.parametrize(
    "wrong",
    [
        replace(OTHER, number=NUMBER),
        replace(OTHER, number=None),
        replace(OTHER, issuer=YUN),
        replace(OTHER, issuer=replace(JIN, host=YUN.host)),
        replace(OTHER, issuer=replace(JIN, authority=YUN.authority)),
        replace(OTHER, published=NOTICE.published),
        replace(OTHER, doc_id=OWNER.doc_id),
        replace(OTHER, version=9),
        replace(OTHER, title=TITLE),
        replace(OTHER, body="未知"),
    ],
)
def test_unverified_foreign_instrument_cannot_exclude(wrong):
    assert diagnose(replace(LINK, amended=wrong), ROWS, HITS) is None


def test_ambiguity_and_repeated_numbers_do_not_imply_a_global_identity():
    assert audit(Register((OWNER,), REGISTRY.links), LINK, ROWS, HITS) is None
    assert audit(Register((OWNER, OTHER), ()), LINK, ROWS, HITS) is None
    duplicate = replace(OTHER, doc_id="not-reviewed", title="同号但无指向的文件")
    extra = replace(REGISTRY, instruments=(duplicate, OWNER, OTHER))
    assert audit(extra, LINK, ROWS, HITS) == diagnose(LINK, ROWS, HITS)
    assert audit(extra, replace(LINK, amended=duplicate), ROWS, HITS) is None
    assert (
        audit(replace(extra, links=(*extra.links, (NOTICE, duplicate))), LINK, ROWS, HITS) is None
    )
    newer = replace(OTHER, version=OTHER.version + 1)
    assert audit(replace(extra, instruments=(OWNER, newer)), LINK, ROWS, HITS) is None
    assert audit(replace(extra, instruments=(*extra.instruments, newer)), LINK, ROWS, HITS) is None


def test_unrelated_source_cannot_attest_the_target_issuer():
    reassigned = replace(NOTICE, issuer=YUN)
    altered = replace(LINK, notice=reassigned)
    register = replace(REGISTRY, links=((reassigned, OTHER),))
    rows = (ROWS[0], Observed(reassigned, 2, "cn"))
    assert audit(register, altered, rows, list(map(_hit, rows))) is None


@pytest.mark.parametrize(
    "fault",
    [
        "unindexed",
        "stale",
        "appendix",
        "truncated",
        "silent_change",
        "withdrawn",
        "disabled",
        "swapped_domain",
    ],
)
async def test_missing_or_unretrieved_material_is_not_a_complete_scope(
    app, client, auth_headers, fault
):
    await _seed(app, client, auth_headers, LINK)
    before = await _inventory(app, LINK)
    old_hits = tuple(map(_hit, before))
    assert diagnose(LINK, before, old_hits)
    correction = NUMBER + FIELDS["start"][1]
    async with app.state.database.session_factory() as session:
        doc = await session.scalar(select(Document).where(Document.document_id == "n"))
        source = await session.get(Source, doc.source_id)
        if fault == "unindexed":
            session.add(
                Document(
                    document_id="same-source-correction",
                    source_id=source.id,
                    title="补充更正通知",
                    content=correction,
                    source_url=NOTICE.url + "/revision",
                    final_status="approved",
                )
            )
        elif fault == "stale":
            doc.version += 1
        elif fault == "appendix":
            session.add(
                Attachment(
                    document_id=doc.id, attachment_name="附件", source_url=NOTICE.url + "/extra"
                )
            )
        elif fault == "truncated":
            doc.content += correction
        elif fault == "silent_change":
            doc.content += correction
            chunk = await session.scalar(select(Chunk).where(Chunk.document_id == doc.id))
            chunk.content = doc.content
        elif fault == "withdrawn":
            doc.final_status = "withdrawn"
        elif fault == "disabled":
            source.enabled = False
        else:
            source.domain = YUN.host
        await session.commit()
    assert diagnose(LINK, await _inventory(app, LINK), old_hits) is None


@pytest.mark.parametrize(
    "title",
    [
        f"关于修订{TITLE}的通知",
        f"关于修订{TITLE}及有关办法的通知",
        f"关于修订《{TITLE}》的通知",
        "关于修订创业场租补贴的通知（文号不详）",
    ],
)
def test_unquoted_heading_must_not_compete_with_the_registered_link(title):
    revised = replace(NOTICE, title=title)
    observed = replace(ROWS[1], record=revised)
    review = replace(REGISTRY, links=((revised, OTHER),))
    assert (
        audit(review, replace(LINK, notice=revised), (ROWS[0], observed), (HITS[0], _hit(observed)))
        is None
    )


@pytest.mark.parametrize("ref", ["asked", "amended"])
def test_disagreement_with_an_instrument_display_number_cannot_be_silently_stripped(ref):
    asked = replace(OWNER, title=HEADINGS["mismatch"]) if ref == "asked" else OWNER
    amended = replace(OTHER, title=f"《{OTHER.title}》（{NUMBER}）") if ref == "amended" else OTHER
    observed = replace(ROWS[0], record=asked)
    review = Register((asked, amended), ((NOTICE, amended),))
    assert (
        audit(
            review,
            replace(LINK, asked=asked, amended=amended),
            (observed, ROWS[1]),
            (_hit(observed), HITS[1]),
        )
        is None
    )
