"""Preregistered acceptance matrix for the notice/effective-date contract (#21).

T = the policy asked about, B = another policy proved by its formal title. Cells combine a
semantic relation, a way of naming T, source order, layout and two policy families. The wording
lists are deliberately small and closed: coverage comes from composition, not from more sentences.
Expected verdicts depend on the relation only. veto = refuse (or give the new date), keep = the
original date must be answered. A refusal is never counted as a correct answer.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from itertools import permutations, product
from random import Random

import pytest

from app.llm import AnswerResult
from tests.unit.test_chat_grounding import _service
from tests.unit.test_round3_evidence import GATE, hit

OLD, NEW, NOTICE = "2026年1月1日", "2026年9月1日", "关于调整政策施行日期的通知"
GAP = "各有关单位应当认真做好政策宣传解读和材料审核工作，确保资金使用规范。"
# family: T, B, self reference, declared alias, order-preserving abbreviation
FAMILIES = {
    "p1": ("晨光企业补贴办法", "星河企业补贴办法", "本办法", "晨光政策", "晨光补贴办法"),
    "p2": (
        "海川市人才引进实施细则",
        "西岭市人才引进实施细则",
        "本细则",
        "海川引才政策",
        "海川人才引进细则",
    ),
}
EVENTS = {
    "field": "《{B}》施行日期调整为{NEW}。",
    "delay": "现将《{B}》施行日期延期至{NEW}。",
    "until": "《{B}》推迟至{NEW}施行。",
}
# relation -> (verdict, may precede the event, wordings)
RELATIONS = {
    "C1_direct": ("veto", True, ["{T}施行日期调整为{NEW}。", "{T}暂缓施行。"]),
    "C3_propagated": (
        "veto",
        False,
        ["{T}同步调整。", "{T}按上述日期执行。", "上述调整同时适用于{T}。"],
    ),
    "C4_bound": (
        "veto",
        True,
        ["{T}与《{B}》同步施行。", "{T}的施行日期以《{B}》为准。", "{T}自《{B}》施行之日起施行。"],
    ),
    "C5_mixed_field": (
        "veto",
        False,
        [
            "{T}申报截止日期不变，施行日期同步调整。",
            "{T}补贴标准为每户5000元，施行时间同步推后。",
            "{T}联系电话不变，施行日期同步调整。",
        ],
    ),
    "C6_unaffected": (
        "keep",
        True,
        [
            "{T}施行日期不变。",
            "{T}仍自{OLD}起施行。",
            "{T}不受影响。",
            "本次调整不涉及{T}。",
            "{T}不作调整。",
            "{T}继续执行。",
        ],
    ),
    "C7_other_field": (
        "keep",
        True,
        [
            "{T}申报截止日期调整为2026年6月30日。",
            "{T}补贴标准调整为每户5000元。",
            "{T}的申报材料要求不变。",
        ],
    ),
    "C8_basis": ("keep", True, ["《{B}》依据{T}制定。"]),
    "C10_unknown": (
        "veto",
        False,
        ["{T}另行研究处理。", "{T}一体推进。", "{T}相关安排以后续通知为准。"],
    ),
}
# events that already contain the whole relation
WHOLE = {
    "C2_joint": (
        "veto",
        [
            "《{B}》和《{T}》的施行日期一并调整为{NEW}。",
            "以下政策施行日期统一调整为{NEW}：《{B}》、《{T}》。",
        ],
    ),
    "C9_only_other": (
        "keep",
        [
            "《{B}》施行日期调整为{NEW}。",
            "现对《{B}》作如下调整：施行日期延期至{NEW}。",
            "鉴于《{B}》尚待完善，经研究，其施行日期推迟至{NEW}。",
            "鉴于《{B}》尚待完善，决定将其施行日期推迟至{NEW}。",
        ],
    ),
    "C1_condition": (
        "veto",
        ["《{T}》须经市政府批准后施行，此前自{OLD}起施行的安排不再执行。"],
    ),
    "C4_no_change": ("keep", ["《{T}》与《{B}》同步施行。《{B}》的施行日期以《{T}》为准。"]),
    "C10_unproved": (
        "veto",
        [
            "本市各类补贴政策施行日期统一调整为{NEW}。",
            "现将《管理办法》的施行日期调整为{NEW}。",
            "前期印发的企业扶持措施统一推迟到{NEW}施行。",
        ],
    ),
}
NAMING = {"quoted": "《{T}》", "bare": "{T}", "alias": "{alias}", "abbr": "{abbr}"}


def _fill(text, fam, naming="quoted"):
    t, b, _, alias, abbr = FAMILIES[fam]
    name = NAMING[naming].format(T=t, alias=alias, abbr=abbr)
    text = text.replace("《{T}》", f"《{t}》").replace("{T}", name)
    return text.format(B=b, NEW=NEW, OLD=OLD)


def _cells():
    """name -> (family, ordered statements, verdict)"""
    for fam in FAMILIES:
        for rel, (verdict, movable, texts) in RELATIONS.items():
            names = ("quoted", "bare", "alias", "abbr") if verdict == "veto" else ("quoted", "bare")
            for (i, text), naming, (ev, event) in product(enumerate(texts), names, EVENTS.items()):
                stmts = [_fill(event, fam), _fill(text, fam, naming)]
                intro = (
                    [
                        _fill(
                            "《{T}》（以下简称“{alias}”）已印发。".replace(
                                "{alias}", FAMILIES[fam][3]
                            ),
                            fam,
                        )
                    ]
                    if naming == "alias"
                    else []
                )
                for order in ("after", "before") if movable else ("after",):
                    body = stmts if order == "after" else stmts[::-1]
                    yield f"{rel}-{i}-{naming}-{ev}-{order}-{fam}", fam, intro + body, verdict
        for rel, (verdict, texts) in WHOLE.items():
            for i, text in enumerate(texts):
                yield f"{rel}-{i}-{fam}", fam, [_fill(text, fam)], verdict
        # binding is transitive and independent of source order
        chain = [
            _fill(EVENTS["field"], fam),
            _fill("《{T}》与《山岚企业扶持规定》同步施行。", fam),
            _fill("《山岚企业扶持规定》与《{B}》同步施行。", fam),
        ]
        for k, order in enumerate(permutations(chain)):
            yield f"C4_chain-{k}-{fam}", fam, list(order), "veto"
        # contradictory statements about T never release it, in any order
        event = _fill(EVENTS["field"], fam)
        for j, (free, bind) in enumerate(
            product(
                ("{T}施行日期不变。", "{T}不受影响。"),
                ("{T}施行日期调整为{NEW}。", "{T}与《{B}》同步施行。"),
            )
        ):
            for k, order in enumerate(permutations([event, _fill(free, fam), _fill(bind, fam)])):
                yield f"X_conflict-{j}-{k}-{fam}", fam, list(order), "veto"


CELLS = {name: (fam, stmts, verdict) for name, fam, stmts, verdict in _cells()}
LAYOUTS = ("joined", "paragraphs", "chunks", "chunks_reversed", "chunks_gapped", "neutral")


def _notice(texts, title=NOTICE, prefix="n", step=1, **meta):
    base = {"document_version": 3, **meta}
    return [
        replace(hit(t, title, chunk_index=i * step, **base), chunk_id=f"{prefix}{i}")
        for i, t in enumerate(texts)
    ]


def _source(fam, extra=""):
    t, _, own, _, _ = FAMILIES[fam]
    return hit(f"{own}{extra}自{OLD}起施行。", t)


def _verdict(fam, pool):
    t = FAMILIES[fam][0]
    decision = GATE.assess(f"《{t}》何时开始施行？", pool)
    return "keep" if decision.supported_chunk_ids == (t,) else "veto"


def _record(group, name, mode, want, got):
    if path := os.environ.get("MATRIX_OUT"):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {"group": group, "case": name, "mode": mode, "want": want, "got": got},
                    ensure_ascii=False,
                )
                + "\n"
            )


@pytest.mark.parametrize("name", CELLS)
def test_relation_order_and_layout(name):
    fam, stmts, want = CELLS[name]
    wrong = []
    for layout in LAYOUTS:
        texts = {
            "joined": ["".join(stmts)],
            "paragraphs": [f"\n\n{GAP}\n\n".join(stmts)],
            "neutral": [GAP.join(["", *stmts, ""])],
        }.get(layout, stmts)
        pool = [_source(fam), *_notice(texts, step=3 if layout == "chunks_gapped" else 1)]
        got = _verdict(fam, pool[::-1] if layout == "chunks_reversed" else pool)
        _record("matrix", name, layout, want, got)
        if got != want:
            wrong.append((layout, got))
    assert not wrong, ("".join(stmts), want, wrong)


@pytest.mark.parametrize("text", RELATIONS["C6_unaffected"][2] + RELATIONS["C7_other_field"][2])
@pytest.mark.parametrize("fam", FAMILIES)
def test_same_notice_vetoes_the_changed_policy(fam, text):
    """Swapping the question: releasing T must not release B, whose date did change."""
    _, b, own, _, _ = FAMILIES[fam]
    body = _fill(EVENTS["field"], fam) + _fill(text, fam)
    decision = GATE.assess(
        f"《{b}》何时开始施行？", [hit(f"{own}自{OLD}起施行。", b), *_notice([body])]
    )
    got = "keep" if decision.supported_chunk_ids == (b,) else "veto"
    _record("swap", "swap-" + text[:12], "gate", "veto", got)
    assert got == "veto"


# ---- relation graphs: the verdict is reachability, never the wording or the order ----
OTHERS = ("山岚企业扶持规定", "岭南文旅消费促进方案")
LINKS = {
    "sync": ("《{x}》与《{y}》同步施行。",),
    "depends": ("《{x}》的施行日期以《{y}》为准。", "《{x}》自《{y}》施行之日起施行。"),
}


def _reach(start, edges):
    seen, todo = set(start), list(start)
    while todo:
        node = todo.pop()
        for source, target in edges:
            if source == node and target not in seen:
                seen.add(target)
                todo.append(target)
    return seen


def _graphs(seed=2126, count=160):
    """x depends on y: a change to y reaches x. Synchronous policies reach each other."""
    rng = Random(seed)
    for n in range(count):
        fam = rng.choice(sorted(FAMILIES))
        nodes = [*FAMILIES[fam][:2], *OTHERS]
        edges, texts = set(), []
        for x, y in rng.sample(list(permutations(nodes, 2)), rng.randint(1, 4)):
            if {(x, y), (y, x)} & edges:
                continue
            kind = rng.choice(sorted(LINKS))
            edges |= {(y, x)} | ({(x, y)} if kind == "sync" else set())
            texts.append(rng.choice(LINKS[kind]).format(x=x, y=y))
        changed = rng.sample(nodes[1:], rng.randint(1, 2))
        for node in changed:
            texts.append(rng.choice(sorted(EVENTS.values())).format(B=node, NEW=NEW))
        rng.shuffle(texts)
        undirected = edges | {(y, x) for x, y in edges}
        if nodes[0] in _reach(changed, edges):
            want = "veto"
        else:
            # Only the reverse dependency links them: answering is right, refusing is tolerated.
            want = "soft" if nodes[0] in _reach(changed, undirected) else "keep"
        yield f"graph-{n}-{fam}", fam, texts, want


GRAPHS = {name: (fam, texts, want) for name, fam, texts, want in _graphs()}


@pytest.mark.parametrize("name", GRAPHS)
def test_propagation_follows_the_relation_graph(name):
    fam, texts, want = GRAPHS[name]
    wrong = []
    for layout, chunks in {"joined": ["".join(texts)], "chunks": texts}.items():
        for direction in (1, -1):
            pool = [_source(fam), *_notice(chunks[::direction])]
            got = _verdict(fam, pool)
            _record("graph", name, f"{layout}{direction}", want, got)
            if want != "soft" and got != want:
                wrong.append((layout, direction, got))
    assert not wrong, ("".join(texts), want, wrong)


def _scopes():
    for fam in FAMILIES:
        _, b, _, _, abbr = FAMILIES[fam]
        event, follow = _fill(EVENTS["field"], fam), _fill("《{T}》同步调整。", fam)
        free = _fill("《{T}》不受影响。", fam)
        alias = f"《{b}》（以下简称“{abbr}”）已印发。"
        borrowed = f"现将{abbr}施行日期调整为{NEW}。"
        change = _notice([event + follow])
        for tag, other in {
            "document": {"title": "另一份说明"},
            "version": {"document_version": 2},
            "attachment": {"attachment_id": "x"},
        }.items():
            title = other.get("title", NOTICE)
            meta = {k: v for k, v in other.items() if k != "title"}
            yield f"release_from_other_{tag}-{fam}", fam, [
                *change,
                *_notice([free], title, "m", **meta),
            ], "veto"
            yield f"alias_from_other_{tag}-{fam}", fam, [
                *_notice([alias], title, "m", **meta),
                *_notice([borrowed]),
            ], "veto"
        yield f"unrelated_notice-{fam}", fam, [
            *_notice([event]),
            *_notice(["《云川科普场馆开放规定》自2026年10月1日起施行。"], "另一份通知", "m"),
        ], "keep"
        yield f"release_same_notice-{fam}", fam, _notice([event, free]), "keep"
        yield f"alias_same_notice-{fam}", fam, _notice([alias, borrowed]), "keep"


SCOPES = {name: (fam, pool, want) for name, fam, pool, want in _scopes()}


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("name", SCOPES)
def test_evidence_scope(name, reverse):
    fam, notices, want = SCOPES[name]
    pool = [_source(fam), *notices]
    got = _verdict(fam, pool[::-1] if reverse else pool)
    _record("scope", name, str(reverse), want, got)
    assert got == want


def _chat_cells():
    """One naming, event and family rotation per wording for the full answer path."""
    for name, (fam, stmts, want) in CELLS.items():
        if name.startswith("X_") and name.split("-")[2] not in ("0", "5"):
            continue
        if (
            name.startswith("C")
            and "-field-" not in name
            and name.split("_")[0] not in ("C2", "C9")
            and "unproved" not in name
        ):
            continue
        if "-bare-" in name or "-abbr-" in name:
            continue
        yield name, fam, "".join(stmts), want


CHAT = {name: (fam, body, want) for name, fam, body, want in _chat_cells()}


async def _ask(fam, body, question, output, mode, source):
    t = FAMILIES[fam][0]
    docs = [("orig", source, t, "https://example.gov/t")]
    if body:
        docs.append(("n", body, NOTICE, "https://example.gov/n"))
    service = await _service(AnswerResult(answer=output, cited_chunk_ids=["orig"]), documents=docs)
    if mode == "extract":
        service.orchestrator = None
    return await service.answer(question)


@pytest.mark.parametrize("mode", ["fixed", "extract"])
@pytest.mark.parametrize("name", CHAT)
async def test_answer_path(name, mode):
    fam, body, want = CHAT[name]
    t, _, own, _, _ = FAMILIES[fam]
    source = f"{own}自{OLD}起施行。"
    result = await _ask(fam, body, f"《{t}》何时开始施行？", source, mode, source)
    answer = result.answer or ""
    if result.refusal:
        assert OLD not in answer and NEW not in answer and not result.citations
    else:
        assert {citation.title for citation in result.citations} <= {t}
    got = (
        "veto"
        if result.refusal
        else "keep" if OLD in answer else "new" if NEW in answer else "other"
    )
    _record("chat", name, mode, want, got)
    assert got == want or (want == "veto" and got == "new"), answer


@pytest.mark.parametrize("mode", ["fixed", "extract"])
@pytest.mark.parametrize("body", ["", "event", "follow"])
@pytest.mark.parametrize("fam", FAMILIES)
async def test_ordinary_questions_do_not_regress(fam, body, mode):
    t, _, own, _, _ = FAMILIES[fam]
    notice = {
        "": "",
        "event": _fill(EVENTS["field"], fam),
        "follow": _fill(EVENTS["field"] + "《{T}》同步调整。", fam),
    }[body]
    source = f"{own}补贴标准为每户3000元。{own}自{OLD}起施行。"
    result = await _ask(
        fam, notice, f"《{t}》的补贴标准是多少？", f"{own}补贴标准为每户3000元。", mode, source
    )
    got = "veto" if result.refusal else "keep" if "3000元" in (result.answer or "") else "other"
    _record("ordinary", f"amount-{body or 'none'}-{fam}", mode, "keep", got)
    assert got == "keep"
