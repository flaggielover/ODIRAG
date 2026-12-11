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


def leakage_groups(
    items: Sequence[BenchmarkItem],
    near_duplicate_threshold: float = 0.85,
    *,
    isolate_by: Sequence[str] = (),
) -> dict[str, list[BenchmarkItem]]:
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
        for document_id in item.source_document_ids:
            link(f"doc:{document_id}", item.item_id)
        if item.template_family != FREEFORM_TEMPLATE:
            link(f"template:{item.template_family}", item.item_id)
        if item.variant_of is not None and item.variant_of in known:
            union.union(item.variant_of, item.item_id)
        for key in isolate_by:
            value = getattr(item, key)
            if value:
                link(f"{key}:{value}", item.item_id)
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
    isolate_by: Sequence[str] = (),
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
    groups = leakage_groups(items, isolate_by=isolate_by)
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


def assign_temporal_splits(
    items: Sequence[BenchmarkItem],
    *,
    seed: str,
    cutoff: str,
    isolate_by: Sequence[str] = (),
) -> tuple[list[BenchmarkItem], dict[str, list[str]]]:
    """Temporal hold-out: documents published on/after ``cutoff`` are test-only.

    A system tuned on train/dev then never sees a policy published after the
    cutoff, which is the realistic deployment condition for new policies.

    * Components whose every item is dated before ``cutoff`` are split between
      train and dev (seeded, leakage-free).
    * Components whose every item is dated on/after ``cutoff`` go to ``test``
      when every member is test-eligible; otherwise they are *excluded*, not
      moved to train/dev, because that would leak the future into tuning.
    * Components with an undated item, or mixing dates across the cutoff, are
      excluded too: their side of the cutoff cannot be established.

    Returns the assigned items and the excluded item ids by reason. The caller
    must report the exclusions.
    """

    if len(cutoff) != 10 or cutoff[4] != "-" or cutoff[7] != "-":
        raise ValueError("cutoff must be YYYY-MM-DD")
    groups = leakage_groups(items, isolate_by=isolate_by)
    before: list[BenchmarkItem] = []
    test: list[BenchmarkItem] = []
    excluded: dict[str, list[str]] = {
        "undated": [],
        "straddles_cutoff": [],
        "not_test_eligible": [],
    }
    for members in groups.values():
        dates = [member.published_on for member in members]
        ids = sorted(member.item_id for member in members)
        if any(date is None for date in dates):
            excluded["undated"].extend(ids)
            continue
        late = [str(date) >= cutoff for date in dates]
        if all(late):
            if all(_test_eligible(member) for member in members):
                test.extend(members)
            else:
                excluded["not_test_eligible"].extend(ids)
        elif any(late):
            excluded["straddles_cutoff"].extend(ids)
        else:
            before.extend(members)
    assigned_before = assign_splits(
        before,
        seed=seed,
        ratios={Split.TRAIN: 0.75, Split.DEV: 0.25},
        isolate_by=isolate_by,
    )
    assigned_test = [
        BenchmarkItem.model_validate({**item.model_dump(mode="json"), "split": Split.TEST.value})
        for item in test
    ]
    order = {item.item_id: index for index, item in enumerate(items)}
    assigned = sorted([*assigned_before, *assigned_test], key=lambda item: order[item.item_id])
    return assigned, {key: sorted(value) for key, value in excluded.items()}
