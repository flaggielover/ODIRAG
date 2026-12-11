"""Leakage-free split assignment.

Items are grouped into connected components that share a source document, a
template family or a variant family, or whose questions are near-duplicates;
a whole component goes to one split, so none of those can leak across splits.
Items whose provenance is not independent (synthetic, LLM-generated, legacy)
are never assigned to ``test``: a component containing any such item is
restricted to train/dev.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Mapping, Sequence
from itertools import combinations

from app.benchmark.schema import (
    FREEFORM_TEMPLATE,
    NON_INDEPENDENT_PROVENANCE,
    BenchmarkItem,
    ItemStatus,
    Split,
    annotations_disagree,
)
from app.benchmark.text import jaccard, shingles

DEFAULT_RATIOS: Mapping[Split, float] = {Split.TRAIN: 0.6, Split.DEV: 0.2, Split.TEST: 0.2}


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


def leakage_groups(
    items: Sequence[BenchmarkItem], near_duplicate_threshold: float = 0.85
) -> dict[str, list[BenchmarkItem]]:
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
        for document_id in item.source_document_ids:
            link(f"doc:{document_id}", item.item_id)
        if item.template_family != FREEFORM_TEMPLATE:
            link(f"template:{item.template_family}", item.item_id)
        if item.variant_of is not None and item.variant_of in known:
            union.union(item.variant_of, item.item_id)
    shingled = [(item.item_id, shingles(item.question)) for item in items]
    for (left, left_set), (right, right_set) in combinations(shingled, 2):
        if jaccard(left_set, right_set) >= near_duplicate_threshold:
            union.union(left, right)
    groups: dict[str, list[BenchmarkItem]] = defaultdict(list)
    for item in items:
        groups[union.find(item.item_id)].append(item)
    return dict(groups)


def assign_splits(
    items: Sequence[BenchmarkItem],
    *,
    seed: str,
    ratios: Mapping[Split, float] = DEFAULT_RATIOS,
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
    groups = leakage_groups(items)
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
            key=lambda split: (targets[split] - filled[split], -list(Split).index(split)),
        )
        filled[chosen] += len(members)
        for member in members:
            assignment[member.item_id] = chosen
    # Re-validate so the schema's split rules are enforced on the result.
    return [
        BenchmarkItem.model_validate(
            {**item.model_dump(mode="json"), "split": assignment[item.item_id].value}
        )
        for item in items
    ]


def _test_eligible(item: BenchmarkItem) -> bool:
    if item.provenance in NON_INDEPENDENT_PROVENANCE or item.status is not ItemStatus.ACCEPTED:
        return False
    if len({annotation.annotator_id for annotation in item.annotations}) < 2:
        return False
    return not annotations_disagree(item.annotations) or item.adjudication is not None
