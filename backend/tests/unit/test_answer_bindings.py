"""Generated answer checks use source-bound examples, independent of retrieval order."""

import pytest

from app.rag import EvidenceSufficiencyGate
from app.retrieval import RetrievalHit


def hit(title: str, content: str) -> RetrievalHit:
    return RetrievalHit(title, title, content, title, "https://example.gov", 1)


A = "春季申报管理办法"
B = "秋季申报管理办法"


@pytest.mark.parametrize(
    ("metric", "first", "second"),
    [
        ("最高补贴金额", "30万元", "40万元"),
        ("最高补贴比例", "25%", "50%"),
        ("施行日期", "2025年3月1日", "2026年1月1日"),
    ],
)
def test_attribution(metric, first, second):
    def provision(value):
        return f"自{value}起施行" if metric == "施行日期" else f"{metric}为{value}"

    hits = [hit(A, provision(first)), hit(B, provision(second))]
    gate = EvidenceSufficiencyGate()

    def valid(text, refs=hits):
        return gate.validate_answer(
            query=f"《{A}》与{B}的{metric}分别是什么？", answer=text, cited_hits=refs
        ).sufficient

    full = f"{A}{provision(first)}；{B}{provision(second)}。"
    assert valid(full)
    assert not valid(full, hits[:1])
    assert not valid(f"{A}{provision(first)}。")
    assert not valid(f"{A}{provision(second)}；{B}{provision(first)}。")
    assert not valid(f"{A}{provision(first)}；{B}{provision(first)}。")


def test_relative_limit_must_survive():
    gate = EvidenceSufficiencyGate()
    rule = "自发布之日起30日后施行"

    def valid(text):
        return gate.validate_answer(
            query=f"《{A}》何时施行？", answer=A + text, cited_hits=[hit(A, rule)]
        ).sufficient

    assert valid(rule)
    assert not valid("自发布之日起施行")
    assert not valid(rule + "即2026年1月1日")


def test_scope_cannot_omit_material_conditions():
    rule = "符合下列条件的企业可以申请：本市注册且经营满一年。金融机构除外。"
    gate = EvidenceSufficiencyGate()

    def valid(text):
        return gate.validate_answer(
            query=f"{A}支持对象是什么？", answer=text, cited_hits=[hit(A, rule)]
        ).sufficient

    assert valid(rule)
    assert not valid(rule.split("。")[0])
    assert not valid("企业可以申请。")


def test_separate_notice_invalidates_date_in_same_document():
    from dataclasses import replace

    first = hit(A, "本办法自2026年3月1日起施行。")
    other = replace(first, chunk_id="amendment", content="本办法暂缓施行。")
    assert not EvidenceSufficiencyGate().assess(f"《{A}》何时施行？", [first, other]).sufficient


def test_comparison_with_two_entities_in_one_chunk():
    gate = EvidenceSufficiencyGate()
    content = "小微企业补贴比例为30%，科研机构补贴比例为45%。"
    query = "小微企业和科研机构的补贴比例分别是多少？"
    hits = [hit("创新项目办法", content)]
    assert gate.validate_answer(query=query, answer=content, cited_hits=hits).sufficient
    assert not gate.validate_answer(
        query=query, answer="科研机构补贴比例为30%，小微企业补贴比例为45%。", cited_hits=hits
    ).sufficient
    assert not gate.assess(
        query, [hit("创新项目办法", "小微企业和科研机构补贴比例另定。其他企业比例为30%。")]
    ).sufficient


def test_each_separately_named_question_needs_an_answer():
    gate = EvidenceSufficiencyGate()
    query = f"《{A}》的补贴金额是多少？《{B}》的补贴金额是多少？"
    hits = [hit(A, "补贴金额为30万元。"), hit(B, "补贴金额为80万元。")]
    assert not gate.validate_answer(
        query=query, answer=f"{A}的补贴金额为30万元。", cited_hits=hits
    ).sufficient


def test_date_cannot_be_reassigned_to_a_different_event():
    gate = EvidenceSufficiencyGate()
    assert not gate.validate_answer(
        query=f"《{A}》何时施行？",
        answer=f"{A}的项目自2026年1月1日起实施。",
        cited_hits=[hit(A, "本办法自2026年1月1日起施行。")],
    ).sufficient
