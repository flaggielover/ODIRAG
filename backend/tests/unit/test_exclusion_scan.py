"""Rule scope and scan cost of exclusion clauses on uninterrupted evidence."""

from time import thread_time_ns

import pytest

from app.rag.verification.semantics import Exclusion, exceptions


@pytest.mark.parametrize(
    "source,expected",
    [
        ("单位可申请，但企业除外", [("企业", "单位可申请")]),
        (
            "本市可申请，但企业除外；外地可登记，但学校除外。",
            [("企业", "本市可申请"), ("学校", "外地可登记")],
        ),
        (
            "单位可申请，但企业除外，个人可登记，但学生除外",
            [("企业", "单位可申请"), ("学生", "个人可登记")],
        ),
        ("名单已公布。但企业除外；单位可申请, 但对学校除外", [("学校", "单位可申请")]),
        ("可申请，但不完整。另案处理；新办企业可登记，但学校除外", [("学校", "新办企业可登记")]),
        (
            "无关。单位可申请，但企业除外，但学校除外",
            [("企业", "单位可申请"), ("学校", "单位可申请，但企业除外")],
        ),
        (
            "不适用于学校。小微企业不适用；单位可登记，但学校除外",
            [("学校", "单位可登记"), ("小微企业", ""), ("学校", "")],
        ),
        ("甲" * 1024 + "，但企业除外", [("企业", "甲" * 1024)]),
    ],
)
def test_exclusion_keeps_original_predicate(source, expected):
    assert exceptions(source) == tuple(Exclusion(x, rule) for x, rule in expected)


@pytest.mark.parametrize("tail", ["", "，但尚不确定", "，有人主张除名"])
def test_uninterrupted_evidence_does_not_rescan_every_suffix(tail):
    def fastest(size):
        samples = []
        for marker in "甲乙丙":
            source = marker * size + tail
            exceptions.cache_clear()
            start = thread_time_ns()
            assert exceptions(source) == ()
            samples.append(thread_time_ns() - start)
        return min(samples)

    assert fastest(3072) < 9 * max(fastest(768), 500_000)


@pytest.mark.parametrize(
    "tail,patterns",
    [
        ("，有人主张除名", 0),
        ("，未见例外", 0),
        ("，但尚不确定", 0),
        ("，但企业除外", 2),
        ("，除学校以外", 1),
        ("，不适用于单位", 2),
        ("，企业不在此列", 1),
        ("，不包括企业", 1),
        ("，不含企业", 1),
    ],
)
def test_skip_impossible_exclusions(monkeypatch, tail, patterns):
    from app.rag.verification import semantics

    seen = []
    original = semantics._exclusion_matches

    def counted(pattern, text):
        seen.append(pattern)
        yield from original(pattern, text)

    monkeypatch.setattr(semantics, "_exclusion_matches", counted)
    semantics.exceptions.cache_clear()
    semantics.exceptions("甲" * 3072 + tail)
    assert len(seen) == patterns
