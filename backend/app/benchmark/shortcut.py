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

Cross-validation is *grouped*: an item's fold is decided by its group (source
document, or question skeleton), so near-identical questions never sit on both
sides. Significance comes from a label-permutation test on the same CV.
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Sequence
from typing import Any

from app.benchmark.schema import BenchmarkItem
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


def cross_validated_accuracy(
    features: Sequence[list[str]],
    labels: Sequence[Hashable],
    groups: Sequence[Hashable],
    *,
    folds: int = 5,
    seed: int = 20261211,
) -> float:
    correct = 0
    for test_indices in grouped_folds(groups, folds, seed):
        held = set(test_indices)
        train = [index for index in range(len(labels)) if index not in held]
        if not train:
            continue
        model = NaiveBayes().fit([features[i] for i in train], [labels[i] for i in train])
        correct += sum(model.predict(features[i]) == labels[i] for i in test_indices)
    return correct / len(labels) if labels else 0.0


def shortcut_test(
    texts: Sequence[str],
    labels: Sequence[Hashable],
    groups: Sequence[Hashable],
    *,
    folds: int = 5,
    permutations: int = 200,
    seed: int = 20261211,
) -> dict[str, Any]:
    """Question-only accuracy vs the majority rate, with a permutation p-value.

    The majority rate is computed on the whole set (an upper bound for a
    constant predictor). ``p_value`` is (1 + #permuted >= observed) /
    (1 + permutations): the probability that a label-agnostic split of the
    same texts does as well.
    """

    if len(texts) != len(labels) or len(labels) != len(groups):
        raise ValueError("texts, labels and groups must align")
    features = [char_ngrams(text) for text in texts]
    observed = cross_validated_accuracy(features, labels, groups, folds=folds, seed=seed)
    majority_count = Counter(labels).most_common(1)[0][1] if labels else 0
    majority = majority_count / len(labels) if labels else 0.0
    rng = random.Random(seed + 1)
    at_least = 0
    shuffled = list(labels)
    for _ in range(permutations):
        rng.shuffle(shuffled)
        if cross_validated_accuracy(features, shuffled, groups, folds=folds, seed=seed) >= observed:
            at_least += 1
    correct = round(observed * len(labels))
    low, high = wilson_interval(correct, len(labels)) if labels else (0.0, 0.0)
    return {
        "n": len(labels),
        "groups": len({str(group) for group in groups}),
        "classes": len(set(labels)),
        "accuracy": observed,
        "accuracy_wilson95": [round(low, 4), round(high, 4)],
        "majority_rate": majority,
        "lift_over_majority": observed - majority,
        "permutations": permutations,
        "p_value": (1 + at_least) / (1 + permutations),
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
    """Share of questions that name the source document's title.

    A question that quotes the exact title lets lexical retrieval match the
    title instead of the content: retrieval scores then measure title lookup.
    """

    with_title = sum("《" in item.question for item in items)
    return {
        "items": len(items),
        "questions_with_book_title": with_title,
        "share": with_title / len(items) if items else 0.0,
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
    """Run the shortcut test under three groupings and two text views."""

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
                texts, labels, by_document, permutations=permutations, seed=seed
            ),
            # Unseen templates: every skeleton is held out as a whole.
            "grouped_by_skeleton": shortcut_test(
                texts, labels, by_skeleton, permutations=permutations, seed=seed
            ),
        }
    report["caveat"] = (
        "A weak question-only model that predicts the label shows a shortcut; one that fails "
        "does not show its absence for stronger models."
    )
    return report
