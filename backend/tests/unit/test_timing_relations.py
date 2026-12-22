"""Graph invariants independent of the notice parser and policy vocabulary."""

from dataclasses import replace
from itertools import permutations, product

from app.rag.notice_relations import Event, EventKind, EventOwner, Relation, conflict
from tests.unit.test_notice_exclusion import FOREIGN, NUMBER
from tests.unit.test_round3_evidence import GATE, START, A, B, Q, hit


def _change(key):
    return Event("n", "revision", EventKind.CHANGE, EventOwner.OTHER, (key,), commencement=True)


def _link(anchor, dependent, symmetric=False):
    edge = Relation(anchor, dependent, symmetric)
    return Event("n", "association", EventKind.LINK, None, (), (edge,))


def test_cycle_transmits_only_in_the_direction_of_dependency():
    graph = [_link("b", "c", True), _link("c", "d"), _link("d", "b"), _link("d", "a")]
    for order in permutations(graph):
        assert not conflict(order, "a")
        for start in "bcd":
            assert conflict([_change(start), *order], "a")
            assert conflict([*order, _change(start)], "a")
        assert not conflict([*order, _change("a")], "c")
        assert not conflict([*order, _change("x")], "a")


def test_local_exemptions_cannot_remove_an_independent_path():
    for kind in (EventKind.EXCLUDED, EventKind.REAFFIRMED, EventKind.OTHER_FIELD, EventKind.BASIS):
        local = Event("n", "context", kind, EventOwner.TARGET, ("a",))
        for order in permutations([local, _change("c"), _link("b", "a")]):
            assert not conflict(order, "a")
            assert conflict([*order, _link("c", "b")], "a")
            assert conflict([_change("b"), *order], "a")


def test_unresolved_relationship_is_not_order_sensitive():
    unknown = Event("n", "unclassified", EventKind.REFERENCE, EventOwner.UNCERTAIN, ("a",))
    for order in permutations([_change("b"), unknown]):
        assert conflict(order, "a")
    assert not conflict([unknown], "a")


def test_equivalent_relation_survives_every_adjacent_cut_and_rank():
    source = hit("本办法" + START + "。")
    for connector, change in product(
        [f"《{A}》与《{B}》同步施行。", f"《{A}》自《{B}》施行之日起施行。"],
        [f"《{B}》施行日期推迟至2027年2月1日。", f"《{B}》暂缓施行。"],
    ):
        for body in (connector + change, change + connector):
            for cut in range(1, len(body)):
                chunks = [
                    replace(hit(s, "通知", chunk_index=i), chunk_id=str(i))
                    for i, s in enumerate((body[:cut], body[cut:]))
                ]
                for ranked in (chunks, chunks[::-1]):
                    assert GATE.assess(Q, [source, *ranked]).reason == "conflicting_evidence", (
                        body,
                        cut,
                    )


def test_same_title_different_verified_number_is_a_different_node():
    source = hit("本办法" + START + "。", document_number=NUMBER)
    for number in (NUMBER, FOREIGN):
        notice = hit(f"《{A}》（{number}）施行日期调整为2027年2月1日。", "通知")
        assert GATE.assess(Q, [source, notice]).sufficient == (number == FOREIGN)
