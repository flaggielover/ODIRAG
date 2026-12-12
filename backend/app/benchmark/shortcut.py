"""Question-only shortcut baselines and surface-leakage measurements.

If a model that sees *only the question text* can predict an item's label
(should_refuse, category) well above the majority rate, the benchmark rewards
wording cues instead of evidence use. This is the hypothesis-only / question-only
artifact test (Gururangan et al., 2018; Poliak et al., 2018), applied here to
benchmark items.

The classifier is a multinomial naive Bayes over character 1-2-grams: weak on
purpose. A weak model that still predicts the label is strong evidence of a
shortcut; a weak model that fails proves nothing about stronger ones (stated in
every report).

Cross-validation is *grouped*: an item's fold is decided by its group, so
items in one group never sit on both sides.

Inference (review finding B6-04). Items in one group are not independent, so:

* ``accuracy_wilson95`` is a *per-item descriptive* interval. It assumes
  independent items and is reported only as a description.
* ``accuracy_cluster_bootstrap95`` resamples whole groups. It is the
  correlation-aware interval, conditional on the cross-validated predictions.
* The permutation test permutes labels *between exchangeable groups*: whole
  label vectors move between groups of equal size, never single items. With
  few groups this allows few distinct permutations, and the p-value is
  marked ``exploratory``. With no two exchangeable groups that differ in
  labels it is ``not_testable`` and no p-value is given. Its floor is
  1 / (1 + permutations) in any case. The p-value is valid only for the
  grouping it was computed under. The full leakage component is the unit
  that respects every known dependency.
  The original item-level permutation (``permutation="item"``) is kept only
  to reproduce the 1.0.0 results. It breaks the within-group correlation, so
  it understates p.

The strongest grouping is the full leakage component (``leakage_groups``):
items sharing any document, chunk, family, template or variant, or a
near-duplicate question.
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Mapping, Sequence
from typing import Any

from app.benchmark.schema import FREEFORM_TEMPLATE, BenchmarkItem
from app.benchmark.splits import leakage_groups
from app.benchmark.text import question_skeleton
from app.evaluation.statistics import wilson_interval

_KEEP = re.compile(r"[一-鿿A-Za-z0-9<>《》〔〕]")
_TITLE = re.compile(r"《[^《》]*》")


def char_ngrams(text: str, orders: Sequence[int] = (1, 2)) -> list[str]:
    chars = "".join(_KEEP.findall(text))
    grams: list[str] = []
    for order in orders:
        grams.extend(chars[index : index + order] for index in range(len(chars) - order + 1))
    return grams


class NaiveBayes:
    """Multinomial NB with add-``alpha`` smoothing (deterministic)."""

    def __init__(self, alpha: float = 1.0) -> None:
        self.alpha = alpha
        self.priors: dict[Hashable, float] = {}
        self.counts: dict[Hashable, Counter[str]] = {}
        self.totals: dict[Hashable, int] = {}
        self.vocabulary: set[str] = set()

    def fit(self, documents: Sequence[list[str]], labels: Sequence[Hashable]) -> NaiveBayes:
        label_counts = Counter(labels)
        total = len(labels)
        self.priors = {label: math.log(count / total) for label, count in label_counts.items()}
        self.counts = defaultdict(Counter)
        for grams, label in zip(documents, labels, strict=True):
            self.counts[label].update(grams)
            self.vocabulary.update(grams)
        self.totals = {label: sum(counter.values()) for label, counter in self.counts.items()}
        return self

    def predict(self, grams: list[str]) -> Hashable:
        size = len(self.vocabulary) or 1
        best: tuple[float, str] | None = None
        best_label: Hashable = None
        for label in sorted(self.priors, key=str):
            denominator = math.log(self.totals.get(label, 0) + self.alpha * size)
            counter = self.counts.get(label, Counter())
            score = self.priors[label] + sum(
                math.log(counter.get(gram, 0) + self.alpha) - denominator for gram in grams
            )
            if best is None or score > best[0]:
                best, best_label = (score, str(label)), label
        return best_label


def grouped_folds(groups: Sequence[Hashable], folds: int, seed: int) -> list[list[int]]:
    """Assign whole groups to ``folds`` folds (seeded); returns index lists."""

    distinct = sorted({str(group) for group in groups})
    rng = random.Random(seed)
    rng.shuffle(distinct)
    fold_of = {group: index % folds for index, group in enumerate(distinct)}
    result: list[list[int]] = [[] for _ in range(folds)]
    for index, group in enumerate(groups):
        result[fold_of[str(group)]].append(index)
    return [fold for fold in result if fold]


def cross_validated_predictions(
    features: Sequence[list[str]],
    labels: Sequence[Hashable],
    groups: Sequence[Hashable],
    *,
    folds: int = 5,
    seed: int = 20261211,
) -> list[Hashable | None]:
    """Out-of-fold prediction for every item (None when a fold has no training data)."""

    predictions: list[Hashable | None] = [None] * len(labels)
    for test_indices in grouped_folds(groups, folds, seed):
        held = set(test_indices)
        train = [index for index in range(len(labels)) if index not in held]
        if not train:
            continue
        model = NaiveBayes().fit([features[i] for i in train], [labels[i] for i in train])
        for index in test_indices:
            predictions[index] = model.predict(features[index])
    return predictions


def cross_validated_accuracy(
    features: Sequence[list[str]],
    labels: Sequence[Hashable],
    groups: Sequence[Hashable],
    *,
    folds: int = 5,
    seed: int = 20261211,
) -> float:
    predictions = cross_validated_predictions(features, labels, groups, folds=folds, seed=seed)
    correct = sum(p == label for p, label in zip(predictions, labels, strict=True))
    return correct / len(labels) if labels else 0.0


def cv_majority_accuracy(
    labels: Sequence[Hashable], groups: Sequence[Hashable], *, folds: int = 5, seed: int = 20261211
) -> float:
    """Accuracy of predicting each fold with the *training folds'* majority label."""

    correct = 0
    for test_indices in grouped_folds(groups, folds, seed):
        held = set(test_indices)
        train = [labels[index] for index in range(len(labels)) if index not in held]
        if not train:
            continue
        majority = sorted(Counter(train).most_common(), key=lambda kv: (-kv[1], str(kv[0])))[0][0]
        correct += sum(labels[index] == majority for index in test_indices)
    return correct / len(labels) if labels else 0.0


def exchangeable_group_permutation(
    labels: Sequence[Hashable], groups: Sequence[Hashable], rng: random.Random
) -> list[Hashable]:
    """Move whole label vectors between groups of the same size.

    Under the null "labels carry no information the question text predicts,
    beyond group membership", groups of equal size are exchangeable. Items
    inside a group keep their joint labelling, so within-group correlation
    is preserved.
    """

    members: dict[str, list[int]] = defaultdict(list)
    for index, group in enumerate(groups):
        members[str(group)].append(index)
    by_size: dict[int, list[str]] = defaultdict(list)
    for group, indices in sorted(members.items()):
        by_size[len(indices)].append(group)
    permuted = list(labels)
    for _size, names in sorted(by_size.items()):
        targets = list(names)
        rng.shuffle(targets)
        for source, target in zip(names, targets, strict=True):
            for source_index, target_index in zip(members[source], members[target], strict=True):
                permuted[target_index] = labels[source_index]
    return permuted


def cluster_bootstrap_interval(
    correct: Sequence[bool],
    groups: Sequence[Hashable],
    *,
    resamples: int = 2000,
    seed: int = 20261211,
) -> list[float]:
    """Percentile 95% interval of accuracy, resampling whole groups."""

    members: dict[str, list[bool]] = defaultdict(list)
    for hit, group in zip(correct, groups, strict=True):
        members[str(group)].append(bool(hit))
    names = sorted(members)
    if not names:
        return [0.0, 1.0]
    rng = random.Random(seed)
    estimates = []
    for _ in range(resamples):
        drawn = [members[rng.choice(names)] for _ in names]
        total = sum(len(group) for group in drawn)
        estimates.append(sum(sum(group) for group in drawn) / total)
    estimates.sort()
    low = estimates[int(0.025 * (resamples - 1))]
    high = estimates[int(0.975 * (resamples - 1))]
    return [round(low, 4), round(high, 4)]


EXPLORATORY_MIN_PERMUTATIONS = 100


def _unseen_test_labels(
    labels: Sequence[Hashable], groups: Sequence[Hashable], *, folds: int, seed: int
) -> int:
    unseen = 0
    for test_indices in grouped_folds(groups, folds, seed):
        held = set(test_indices)
        seen = {labels[index] for index in range(len(labels)) if index not in held}
        unseen += sum(labels[index] not in seen for index in test_indices)
    return unseen


def shortcut_test(
    texts: Sequence[str],
    labels: Sequence[Hashable],
    groups: Sequence[Hashable],
    *,
    folds: int = 5,
    permutations: int = 200,
    seed: int = 20261211,
    permutation: str = "group",
) -> dict[str, Any]:
    """Question-only accuracy vs majority baselines, with a permutation p-value.

    ``majority_rate`` is the whole-set majority share (an upper bound for a
    constant predictor); ``cv_majority_accuracy`` predicts each fold with the
    training folds' majority, the like-for-like baseline. ``p_value`` is
    (1 + #permuted >= observed) / (1 + permutations); see the module docstring
    for the permutation scheme and when the p-value is only exploratory.
    """

    if len(texts) != len(labels) or len(labels) != len(groups):
        raise ValueError("texts, labels and groups must align")
    if permutation not in {"group", "item"}:
        raise ValueError("permutation must be 'group' or 'item'")
    features = [char_ngrams(text) for text in texts]
    predictions = cross_validated_predictions(features, labels, groups, folds=folds, seed=seed)
    hits = [p == label for p, label in zip(predictions, labels, strict=True)]
    observed = sum(hits) / len(labels) if labels else 0.0
    majority_count = Counter(labels).most_common(1)[0][1] if labels else 0
    majority = majority_count / len(labels) if labels else 0.0
    rng = random.Random(seed + 1)
    at_least = 0
    distinct: set[tuple[str, ...]] = set()
    shuffled = list(labels)
    for _ in range(permutations):
        if permutation == "item":
            rng.shuffle(shuffled)
            candidate = shuffled
        else:
            candidate = exchangeable_group_permutation(labels, groups, rng)
        distinct.add(tuple(str(label) for label in candidate))
        if (
            cross_validated_accuracy(features, candidate, groups, folds=folds, seed=seed)
            >= observed
        ):
            at_least += 1
    correct = sum(hits)
    low, high = wilson_interval(correct, len(labels)) if labels else (0.0, 0.0)
    group_count = len({str(group) for group in groups})
    if len(distinct) < 2:
        status = "not_testable"  # no two exchangeable groups carry different labels
    elif permutation == "item" or len(distinct) < EXPLORATORY_MIN_PERMUTATIONS:
        status = "exploratory"
    else:
        status = "group_permutation"
    unseen = _unseen_test_labels(labels, groups, folds=folds, seed=seed)
    return {
        "n": len(labels),
        "groups": group_count,
        "classes": len(set(labels)),
        "correct": correct,
        "accuracy": observed,
        "accuracy_wilson95": [round(low, 4), round(high, 4)],
        "accuracy_wilson95_note": "per-item, assumes independent items (descriptive only)",
        "accuracy_cluster_bootstrap95": cluster_bootstrap_interval(hits, groups, seed=seed),
        "majority_rate": majority,
        "cv_majority_accuracy": cv_majority_accuracy(labels, groups, folds=folds, seed=seed),
        "lift_over_majority": observed - majority,
        "permutation": permutation,
        "permutations": permutations,
        "distinct_permutations": len(distinct),
        "p_value": None if status == "not_testable" else (1 + at_least) / (1 + permutations),
        "p_value_floor": 1 / (1 + permutations),
        "p_value_status": status,
        # Items whose label never occurs in their training folds cannot be
        # predicted by any classifier; when this is large the grouping and
        # the label are confounded (e.g. one category per template).
        "test_items_with_label_unseen_in_training": unseen,
        "folds": folds,
        "model": "multinomial naive Bayes, character 1-2-grams, question text only",
    }


def mask_titles(question: str) -> str:
    """Replace book titles (and nested ones) with a placeholder."""

    masked = question
    while True:
        # The placeholder has no book-title brackets, so an outer title
        # collapses on the next pass instead of re-matching the placeholder.
        collapsed = _TITLE.sub("<T>", masked)
        if collapsed == masked:
            return masked
        masked = collapsed


def title_mentions(items: Sequence[BenchmarkItem]) -> dict[str, Any]:
    """Share of questions containing a book-title mark (《...》).

    This counts the *marks* only. A question can name the policy without
    marks, and marks can enclose something other than the source document's
    title. ``policy_name_mentions`` measures real policy-name occurrences.
    """

    with_title = sum("《" in item.question for item in items)
    return {
        "items": len(items),
        "questions_with_book_title": with_title,
        "share": with_title / len(items) if items else 0.0,
        "measures": "presence of a 《 mark, not of the source document's name",
    }


_TITLE_WRAPPER = re.compile(
    r"^.*?关于(?:印发|转发|公布)?\s*《(?P<inner>.+)》\s*的(?:通知|公告|函)$"
)
_NOISE = re.compile(r"[\s《》〈〉“”\"'（）()·|｜]")


def core_title(title: str) -> str:
    """The policy name inside a title: "关于印发《X》的通知" -> "X", marks and spaces dropped."""

    match = _TITLE_WRAPPER.match(title.strip())
    core = match.group("inner") if match else title
    for prefix in ("文字解读", "视频解读", "图解", "政策解读", "解读"):
        core = core.replace(prefix, "")
    return _NOISE.sub("", core)


def _longest_common_substring(left: str, right: str) -> int:
    best = 0
    previous = [0] * (len(right) + 1)
    for char in left:
        current = [0] * (len(right) + 1)
        for index, other in enumerate(right, start=1):
            if char == other:
                current[index] = previous[index - 1] + 1
                best = max(best, current[index])
        previous = current
    return best


POLICY_NAME_MIN_CHARS = 8


def policy_name_mentions(
    items: Sequence[BenchmarkItem],
    titles: Mapping[str, str | None],
    *,
    min_chars: int = POLICY_NAME_MIN_CHARS,
) -> dict[str, Any]:
    """How many questions name their source document's policy, with or without 《》.

    A question names the policy when it contains the document's core title, or
    shares a run of at least ``min_chars`` characters with it (shorter titles
    must appear whole). ``titles`` maps document ids to registered titles;
    items whose documents have no registered title are counted as unknown.
    """

    named, unknown, named_without_marks = 0, 0, 0
    examples: list[str] = []
    for item in items:
        cores = [
            core_title(title)
            for document_id in item.source_document_ids
            if (title := titles.get(document_id))
        ]
        if not cores:
            unknown += 1
            continue
        question = _NOISE.sub("", item.question)
        hit = any(
            core
            and (
                core in question
                or _longest_common_substring(core, question) >= min(min_chars, len(core))
            )
            for core in cores
        )
        if hit:
            named += 1
            if "《" not in item.question:
                named_without_marks += 1
                if len(examples) < 5:
                    examples.append(item.item_id)
    known = len(items) - unknown
    return {
        "items": len(items),
        "items_with_registered_title": known,
        "questions_naming_source_policy": named,
        "share_of_titled": named / known if known else None,
        "named_without_book_title_marks": named_without_marks,
        "examples_without_marks": examples,
        "rule": (
            f"core title contained in the question, or a common run of >= {min_chars} chars "
            "(whole title when shorter); spaces and quotation/title marks ignored"
        ),
    }


def answer_overlap(items: Sequence[BenchmarkItem]) -> dict[str, Any]:
    """How much of each expected answer already appears in its question.

    Character-bigram recall of the answer points by the question. High values
    mean the question gives the answer away (or the answer restates the
    question), so string overlap metrics over-reward echoing.
    """

    values: list[float] = []
    for item in items:
        if item.should_refuse or not item.expected_answer_points:
            continue
        answer = "".join(item.expected_answer_points)
        answer_grams = set(char_ngrams(answer, (2,)))
        if not answer_grams:
            continue
        question_grams = set(char_ngrams(item.question, (2,)))
        values.append(len(answer_grams & question_grams) / len(answer_grams))
    values.sort()
    if not values:
        return {"items": 0}
    return {
        "items": len(values),
        "mean": sum(values) / len(values),
        "median": values[len(values) // 2],
        "share_above_0_5": sum(value > 0.5 for value in values) / len(values),
    }


def legacy_shortcut_report(
    items: Sequence[BenchmarkItem],
    *,
    label_of: Callable[[BenchmarkItem], Hashable],
    label_name: str,
    permutations: int = 200,
    seed: int = 20261211,
) -> dict[str, Any]:
    """The 1.0.0 report (two groupings, item-level permutation), kept for history.

    It reproduces ``docs/research/phase2/results/legacy_audit_v1.json``. Its
    p-values understate uncertainty (B6-04). Use ``shortcut_report`` for new
    analyses.
    """

    labels = [label_of(item) for item in items]
    by_document = [
        item.source_document_ids[0] if item.source_document_ids else item.item_id for item in items
    ]
    by_skeleton = [question_skeleton(item.question) for item in items]
    report: dict[str, Any] = {"label": label_name}
    for view, texts in (
        ("question", [item.question for item in items]),
        ("question_titles_masked", [mask_titles(item.question) for item in items]),
    ):
        report[view] = {
            "grouped_by_document": shortcut_test(
                texts,
                labels,
                by_document,
                permutations=permutations,
                seed=seed,
                permutation="item",
            ),
            # Unseen templates: every skeleton is held out as a whole.
            "grouped_by_skeleton": shortcut_test(
                texts,
                labels,
                by_skeleton,
                permutations=permutations,
                seed=seed,
                permutation="item",
            ),
        }
    report["caveat"] = (
        "A weak question-only model that predicts the label shows a shortcut; one that fails "
        "does not show its absence for stronger models."
    )
    return report


def shortcut_report(
    items: Sequence[BenchmarkItem],
    *,
    label_of: Callable[[BenchmarkItem], Hashable],
    label_name: str,
    permutations: int = 200,
    seed: int = 20261211,
) -> dict[str, Any]:
    """The B6-04 report: grouped by full leakage component and by template.

    Groupings, from weakest to strongest:

    * ``first_document``: the 1.0.0 grouping, kept for comparison;
    * ``template_holdout``: whole template families held out (freeform items
      are their own group);
    * ``skeleton_holdout``: whole question skeletons held out;
    * ``full_component``: ``leakage_groups`` components.

    Every test uses the exchangeable group permutation.
    """

    labels = [label_of(item) for item in items]
    component_of: dict[str, str] = {}
    for root, members in leakage_groups(items).items():
        for member in members:
            component_of[member.item_id] = root
    groupings = {
        "first_document": [
            item.source_document_ids[0] if item.source_document_ids else item.item_id
            for item in items
        ],
        "template_holdout": [
            item.item_id if item.template_family == FREEFORM_TEMPLATE else item.template_family
            for item in items
        ],
        "skeleton_holdout": [question_skeleton(item.question) for item in items],
        "full_component": [component_of[item.item_id] for item in items],
    }
    report: dict[str, Any] = {"label": label_name, "label_counts": dict(Counter(map(str, labels)))}
    for view, texts in (
        ("question", [item.question for item in items]),
        ("question_titles_masked", [mask_titles(item.question) for item in items]),
    ):
        report[view] = {
            name: shortcut_test(texts, labels, groups, permutations=permutations, seed=seed)
            for name, groups in groupings.items()
        }
    report["caveat"] = (
        "A weak question-only model that predicts the label shows a shortcut. One that fails "
        "does not show that no shortcut exists for stronger models. Accuracy below the "
        "majority rate is not evidence against a shortcut either. Wilson intervals are "
        "per-item descriptions. Use the cluster bootstrap interval and the group "
        "permutation p-value, and read the p-value as exploratory when it is marked so."
    )
    return report
