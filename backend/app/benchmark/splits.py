"""Leakage-free split assignment.

Items are grouped into connected components that share any source or evidence
document, an evidence chunk, a registry document family, a template family or
a variant family, or whose questions are near-duplicates;
a whole component goes to one split, so none of those can leak across splits.
Items whose provenance is not independent (synthetic, LLM-generated, legacy)
are never assigned to ``test``: a component containing any such item is
restricted to train/dev.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from enum import StrEnum
from itertools import combinations

from app.benchmark.corpus import DateStatus, SourceDocument
from app.benchmark.schema import (
    FREEFORM_TEMPLATE,
    BenchmarkItem,
    Split,
    checked_batch,
    checked_results,
    item_rule_errors,
    parse_iso_date,
)
from app.benchmark.text import jaccard, shingles

DEFAULT_RATIOS: Mapping[Split, float] = {Split.TRAIN: 0.6, Split.DEV: 0.2, Split.TEST: 0.2}
# Optional isolation keys (benchmark-v2.1). ``document_family`` links the
# versions, revisions and interpretations of one policy; ``topic`` keeps a
# whole policy area out of the other splits (a stricter, topic-level
# generalisation test). Both are opt-in for the splitter.
ISOLATION_KEYS = ("document_family", "topic")


class _UnionFind:
    def __init__(self, keys: Sequence[str]) -> None:
        self.parent = {key: key for key in keys}

    def find(self, key: str) -> str:
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def union(self, left: str, right: str) -> None:
        root_left, root_right = self.find(left), self.find(right)
        if root_left != root_right:
            self.parent[max(root_left, root_right)] = min(root_left, root_right)


def item_document_ids(item: BenchmarkItem) -> list[str]:
    """Every document an item depends on: its sources and its evidence spans."""

    ids = set(item.source_document_ids)
    ids.update(span.document_id for span in item.evidence_spans or ())
    return sorted(ids)


def leakage_groups(
    items: Sequence[BenchmarkItem],
    near_duplicate_threshold: float = 0.85,
    *,
    isolate_by: Sequence[str] = (),
    documents: Mapping[str, SourceDocument] | None = None,
) -> dict[str, list[BenchmarkItem]]:
    """Connected components of items that must stay in one split.

    Items are linked when they share any source or evidence document (not only
    the first one), an evidence chunk, a template family or a variant family,
    or when their questions are near-duplicates. With a document registry the
    registry's ``document_family`` of every cited document links items too, so
    versions and interpretations of one policy stay together even when the
    items themselves carry no family label. ``isolate_by`` adds item-level keys.
    """

    unknown = set(isolate_by) - set(ISOLATION_KEYS)
    if unknown:
        raise ValueError(f"unknown isolation keys: {sorted(unknown)}")
    ids = [item.item_id for item in items]
    union = _UnionFind(ids)
    by_key: dict[str, str] = {}

    def link(key: str, item_id: str) -> None:
        if key in by_key:
            union.union(by_key[key], item_id)
        else:
            by_key[key] = item_id

    known = set(ids)
    for item in items:
        for document_id in item_document_ids(item):
            link(f"doc:{document_id}", item.item_id)
            registered = None if documents is None else documents.get(document_id)
            if registered is not None and registered.document_family:
                link(f"family:{registered.document_family}", item.item_id)
        for chunk_id in item.evidence_chunk_ids:
            link(f"chunk:{chunk_id}", item.item_id)
        if item.template_family != FREEFORM_TEMPLATE:
            link(f"template:{item.template_family}", item.item_id)
        if item.variant_of is not None and item.variant_of in known:
            union.union(item.variant_of, item.item_id)
        for key in isolate_by:
            value = getattr(item, key)
            if value:
                prefix = "family" if key == "document_family" else key
                link(f"{prefix}:{value}", item.item_id)
    shingled = [(item.item_id, shingles(item.question)) for item in items]
    for (left, left_set), (right, right_set) in combinations(shingled, 2):
        if jaccard(left_set, right_set) >= near_duplicate_threshold:
            union.union(left, right)
    groups: dict[str, list[BenchmarkItem]] = defaultdict(list)
    for item in items:
        groups[union.find(item.item_id)].append(item)
    return dict(groups)


def family_mismatches(
    items: Sequence[BenchmarkItem], documents: Mapping[str, SourceDocument]
) -> list[dict[str, object]]:
    """Items whose ``document_family`` label disagrees with the registry."""

    problems: list[dict[str, object]] = []
    for item in items:
        registered = {
            documents[doc].document_family
            for doc in item_document_ids(item)
            if doc in documents and documents[doc].document_family
        }
        if item.document_family and registered and item.document_family not in registered:
            problems.append(
                {
                    "item_id": item.item_id,
                    "item_family": item.document_family,
                    "registry_families": sorted(str(f) for f in registered),
                }
            )
    return problems


def assign_splits(
    items: Sequence[BenchmarkItem],
    *,
    seed: str,
    ratios: Mapping[Split, float] = DEFAULT_RATIOS,
    isolate_by: Sequence[str] = (),
    documents: Mapping[str, SourceDocument] | None = None,
) -> list[BenchmarkItem]:
    """Return copies of ``items`` with leakage-free, seeded split assignments.

    Components are ordered by a seeded hash and filled greedily toward the
    target ratios, so the assignment is reproducible from ``seed`` alone.
    Test is filled only from components that are entirely independent and
    accepted; it may therefore come out smaller than requested, which the
    caller must report rather than paper over.
    """

    total = sum(ratios.values())
    if total <= 0:
        raise ValueError("ratios must sum to a positive value")
    # The batch contract (round 7): valid, unique inputs; re-validated copies out.
    order, by_id = checked_batch(items, operation="assign_splits")
    items = [by_id[item_id] for item_id in order]
    groups = leakage_groups(items, isolate_by=isolate_by, documents=documents)
    ordered = sorted(
        groups.items(),
        key=lambda entry: hashlib.sha256(f"{seed}:{entry[0]}".encode()).hexdigest(),
    )
    targets = {split: ratios.get(split, 0.0) / total * len(items) for split in Split}
    filled = dict.fromkeys(Split, 0)
    assignment: dict[str, Split] = {}
    for _root, members in ordered:
        test_eligible = all(_test_eligible(member) for member in members)
        candidates = [split for split in Split if split is not Split.TEST or test_eligible]
        chosen = max(
            candidates,
            key=lambda split: (
                targets[split] - filled[split],
                -list(Split).index(split),
            ),
        )
        filled[chosen] += len(members)
        for member in members:
            assignment[member.item_id] = chosen
    # Re-validate so the schema's split rules are enforced on the result.
    for item in items:
        item.split = assignment[item.item_id]
    return checked_results(order, by_id, operation="assign_splits")


def _test_eligible(item: BenchmarkItem) -> bool:
    """The item could be validated as an accepted ``test`` item."""

    candidate = item.model_copy(update={"split": Split.TEST})
    return not item_rule_errors(candidate)


class TemporalSide(StrEnum):
    BEFORE = "before"  # every document dated before the cutoff
    AFTER = "after"  # every document dated on/after the cutoff
    STRADDLES = "straddles_cutoff"  # documents on both sides
    UNDATED = "undated"  # at least one document has no date
    UNCERTAIN = "uncertain_date"  # at least one date is marked uncertain
    UNREGISTERED = "unregistered_document"  # a cited document is not in the registry
    UNVERIFIABLE = "multi_document_dates_unknown"  # several documents, no registry


_EXCLUSION_ORDER = (
    TemporalSide.UNREGISTERED,
    TemporalSide.UNDATED,
    TemporalSide.UNCERTAIN,
    TemporalSide.UNVERIFIABLE,
    TemporalSide.STRADDLES,
)


def temporal_side(
    item: BenchmarkItem,
    cutoff: date,
    documents: Mapping[str, SourceDocument] | None = None,
) -> TemporalSide:
    """Side of ``cutoff`` on which *all* of an item's evidence lies.

    With a registry, the date of every source and evidence document is used,
    so an item that combines an old document with a document published after
    the cutoff straddles it (it carries future information) instead of being
    dated by its earliest document. Without a registry only single-document
    items can be placed, from their own ``published_on``.
    """

    document_ids = item_document_ids(item)
    dates: list[date] = []
    if documents is None:
        if len(document_ids) > 1:
            return TemporalSide.UNVERIFIABLE
        if item.published_on is None:
            return TemporalSide.UNDATED
        dates.append(parse_iso_date(item.published_on, what=f"{item.item_id}: published_on"))
    else:
        if not document_ids:
            return TemporalSide.UNDATED
        for document_id in document_ids:
            document = documents.get(document_id)
            if document is None:
                return TemporalSide.UNREGISTERED
            if document.published_on is None:
                return TemporalSide.UNDATED
            if document.published_on_status is DateStatus.UNCERTAIN:
                return TemporalSide.UNCERTAIN
            dates.append(parse_iso_date(document.published_on, what=document_id))
    late = [day >= cutoff for day in dates]
    if all(late):
        return TemporalSide.AFTER
    if any(late):
        return TemporalSide.STRADDLES
    return TemporalSide.BEFORE


def assign_temporal_splits(
    items: Sequence[BenchmarkItem],
    *,
    seed: str,
    cutoff: str,
    isolate_by: Sequence[str] = (),
    documents: Mapping[str, SourceDocument] | None = None,
) -> tuple[list[BenchmarkItem], dict[str, list[str]]]:
    """Temporal hold-out: evidence published on/after ``cutoff`` is test-only.

    A system tuned on train/dev then never sees a policy published after the
    cutoff, which is the realistic deployment condition for new policies.

    * Every item is placed by the dates of *all* its source and evidence
      documents (``temporal_side``); pass the document registry to make that
      possible for multi-document items.
    * A leakage component (shared documents, chunks, families, templates,
      variants, near-duplicates) goes to train/dev only if every member lies
      before the cutoff, and to ``test`` only if every member lies after it
      and is test-eligible.
    * Any other component is *excluded*, never moved into train/dev: that would
      leak the future into tuning. Exclusions are returned by reason, and the
      caller must report them.
    """

    cutoff_day = parse_iso_date(cutoff, what="cutoff")
    # The batch precondition (round 7); every returned item is re-validated below.
    checked_order, by_id = checked_batch(items, operation="assign_temporal_splits")
    items = [by_id[item_id] for item_id in checked_order]
    groups = leakage_groups(items, isolate_by=isolate_by, documents=documents)
    before: list[BenchmarkItem] = []
    test: list[BenchmarkItem] = []
    excluded: dict[str, list[str]] = {side.value: [] for side in _EXCLUSION_ORDER}
    excluded["not_test_eligible"] = []
    for members in groups.values():
        sides = {temporal_side(member, cutoff_day, documents) for member in members}
        ids = sorted(member.item_id for member in members)
        reason = next((side for side in _EXCLUSION_ORDER if side in sides), None)
        if reason is None and sides == {TemporalSide.BEFORE}:
            before.extend(members)
        elif reason is None and sides == {TemporalSide.AFTER}:
            if all(_test_eligible(member) for member in members):
                test.extend(members)
            else:
                excluded["not_test_eligible"].extend(ids)
        else:
            excluded[(reason or TemporalSide.STRADDLES).value].extend(ids)
    assigned_before = assign_splits(
        before,
        seed=seed,
        ratios={Split.TRAIN: 0.75, Split.DEV: 0.25},
        isolate_by=isolate_by,
        documents=documents,
    )
    assigned_test = [
        BenchmarkItem.model_validate({**item.model_dump(mode="json"), "split": Split.TEST.value})
        for item in test
    ]
    order = {item.item_id: index for index, item in enumerate(items)}
    assigned = sorted([*assigned_before, *assigned_test], key=lambda item: order[item.item_id])
    return assigned, {key: sorted(value) for key, value in excluded.items() if value}
