"""POL-2: from which day a policy applies once later notices are considered.

The author's own checks are in ``pol2_author_checks_v1.json``. Each of the batches 1 to 29 was
written before the rules were changed for it; 30 to 33 are samples of the generated matrices
(titles with a wrong character, what follows another policy, wordings, layouts). 34 to 43 were
added after the first sealed set was opened: 34 varies its three causes, 35 and 36 are about
policies that are themselves called 关于…的通知, 37 to 43 are wordings and layouts. 44 to 72
followed the review of f95bae2: changes that are only proposed, denied or spoken of, changes of
a part, and plain changes, each sentence under four titles. They are development data, not an
independent set. A case with a ``limit`` is one that still fails.
"""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import json
import random
import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from app.policy_intelligence.commencement import network, reading, wording
from app.policy_intelligence.commencement.network import nearly
from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.models import PolicyRecord
from app.policy_intelligence.temporal import PolicyKnowledgeBase, TemporalStatus

REPO = Path(__file__).resolve().parents[3]
DATA = REPO / "data/evaluation/v2/policy_intelligence"
DEV_SET = DATA / "pol2_dev_v1.jsonl"
# Codex's first sealed set, opened after 35ddcbb failed on it (120 of 128); a regression set now
OPENED = DATA / "pol2_codex_a.jsonl"
OPENED_DIGEST = "0b168034375c2c464d57cacd8ebe53633ec986b255494f8713d00ffba9fc3e36"
# written by the reviewer against 7e045b9, which answered 32 of the 74
OPEN_WORDS = DATA / "pol2_codex_open_v1.jsonl"
OPEN_WORDS_DIGEST = "764b89deb2d13d0753830cbd8dcdcd2eb0bebc4e625faab98f7172a3314c6c2f"
# and against f39d1c7, which answered 62 of the 80
SCOPES = DATA / "pol2_codex_open_v2.jsonl"
SCOPES_DIGEST = "4590b72e3a7d19e0991054f9cfa8f11a408bd782fbf73f8a7f0ee3b8d94a3619"
CHECKS = json.loads((DATA / "pol2_author_checks_v1.json").read_text("utf-8"))
IN_FORCE = {TemporalStatus.EFFECTIVE_NO_END_STATED, TemporalStatus.WITHIN_STATED_VALIDITY}
NEVER_SAID = ("未改期", "没有改期", "未曾改期", "未延期", "没有延期")
BY_BATCH = {
    batch: list(cases)
    for batch, cases in itertools.groupby(CHECKS["cases"], key=lambda case: case["id"][:3])
}
Documents = list[tuple[str, str]]


@cache
def extracted(document_id: str, title: str, text: str) -> PolicyRecord:
    return PolicyFactExtractor().extract(document_id, text, title=title)


def base_of(documents: Documents) -> PolicyKnowledgeBase:
    return PolicyKnowledgeBase(
        [extracted(f"d{index}", title, text) for index, (title, text) in enumerate(documents)]
    )


def documents_of(case: dict[str, Any]) -> Documents:
    return [(title, text) for title, text in map(CHECKS["documents"].get, case["documents"])]


def own_day(case: dict[str, Any]) -> date | None:
    """The day the text of the policy itself gives."""

    for title, text in documents_of(case):
        if title == case["title"]:
            found = extracted("own", title, text).value("effective_on")
            return found if isinstance(found, date) else None
    return None


def faults(case: dict[str, Any]) -> list[str]:
    documents = documents_of(case)
    base = base_of(documents)
    found = base.commencement_of(case["title"]).as_dict()
    day = found["effective_on"]
    wrong = [] if day in case["effective_on"] else [f"got {day}, not {case['effective_on']}"]
    orders = list(itertools.permutations(base.records))
    for order in random.Random(0).sample(orders, min(len(orders), 5)):
        if PolicyKnowledgeBase(list(order)).commencement_of(case["title"]).as_dict() != found:
            wrong.append("depends on the order of the documents")
    for quote in found["evidence"]:
        text = documents[int(quote["document_id"][1:])][1]
        if not quote["quote"] or text[quote["start"] : quote["end"]] != quote["quote"]:
            wrong.append(f"evidence is not in the text: {quote}")
    if day is not None and not found["evidence"]:
        wrong.append("a day without evidence")
    wrong.extend(status_faults(case, base, day))
    notes = "".join(found["notes"])
    if not notes or any(phrase in notes for phrase in NEVER_SAID):
        wrong.append(f"notes: {notes}")
    return [f"{case['id']}: {item}" for item in wrong]


def status_faults(case: dict[str, Any], base: PolicyKnowledgeBase, day: str | None) -> list[str]:
    """``status_as_of`` has to agree with the day, or with there being none."""

    if day is None:
        first = own_day(case)
        asked = [] if first is None else [first, first + timedelta(days=400)]
        found = [base.status_as_of(case["title"], as_of).status for as_of in asked]
        return [f"in force without a day: {item}" for item in found if item in IN_FORCE]
    start = date.fromisoformat(day)
    before = base.status_as_of(case["title"], start - timedelta(days=1)).status
    after = base.status_as_of(case["title"], start).status
    return [
        *([f"in force the day before: {before}"] if before in IN_FORCE else []),
        *([f"not in force on the day: {after}"] if after not in IN_FORCE else []),
    ]


# --- the frozen public set and the author's checks ------------------------------------ #
@pytest.mark.parametrize(
    ("path", "size"), [(DEV_SET, 145), (OPENED, 128), (OPEN_WORDS, 74), (SCOPES, 80)]
)
def test_the_public_sets_have_no_error_of_any_kind(path: Path, size: int) -> None:
    results = _scored(path)
    assert [item for item in results if not item["pass"]] == []
    assert len(results) == size


@pytest.mark.parametrize(
    ("path", "digest"),
    [(OPENED, OPENED_DIGEST), (OPEN_WORDS, OPEN_WORDS_DIGEST), (SCOPES, SCOPES_DIGEST)],
)
def test_the_sets_of_the_reviewer_are_as_they_were_written(path: Path, digest: str) -> None:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == digest


def _scored(cases: Path) -> list[dict[str, Any]]:
    path = REPO / "scripts/eval/policy_commencement_score.py"
    spec = importlib.util.spec_from_file_location("policy_commencement_score", path)
    assert spec is not None and spec.loader is not None
    scorer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scorer)
    return [scorer.score_case(case) for case in scorer.load_cases(cases)]


@pytest.mark.parametrize("batch", sorted(BY_BATCH))
def test_the_checks_of_the_author(batch: str) -> None:
    checked = [case for case in BY_BATCH[batch] if not {"limit", "defect"} & set(case)]
    assert [fault for case in checked for fault in faults(case)] == []


def test_what_is_not_solved_never_gives_a_wrong_day() -> None:
    """The known limits: no answer, or the right day while the status stays in doubt."""

    limits = [case for case in CHECKS["cases"] if "limit" in case]
    assert limits and all(faults(case) for case in limits)
    for case in limits:
        found = base_of(documents_of(case)).commencement_of(case["title"]).as_dict()
        assert found["effective_on"] in (None, *case["effective_on"]), case["id"]


# --- what must not matter ----------------------------------------------------------------- #
def _notice(text: str) -> bool:
    return re.search(r"\n第[一二三四五六七八九十]+[条章]", text) is None


def _body(change: Callable[[list[str]], list[str]]) -> Callable[[str], str]:
    def apply(text: str) -> str:
        lines = text.split("\n")
        first = next((i for i, x in enumerate(lines[:4]) if x.endswith("：")), 0) + 1
        return "\n".join([*lines[:first], *change(lines[first:-2]), *lines[-2:]])

    return apply


def _words(*pairs: tuple[str, str]) -> Callable[[str], str]:
    """Replace words outside of titles."""

    def plain(part: str) -> str:
        for old, new in pairs:
            part = part.replace(old, new)
        return part

    def line(text: str) -> str:
        parts = re.split(r"(《[^》]*(?:〈[^〉]*〉[^》]*)?》)", text)
        return "".join(x if x.startswith("《") else plain(x) for x in parts)

    return _body(lambda lines: [line(item) for item in lines])


SAME_MEANING = {
    "a request after it": _body(lambda x: [*x, "请各单位结合实际，认真做好相关工作。"]),
    "another policy after it": _body(lambda x: [*x, "《砂石码头规定》推迟至2030年1月1日起施行。"]),
    "another deadline after it": _body(lambda x: [*x, "申报截止时间延长至2030年1月1日。"]),
    "an introduction": _body(lambda x: ["经局长办公会研究同意，现将有关事项通知如下。", *x]),
    "another policy before it": _body(lambda x: ["《砂石码头规定》施行日期不变。", *x]),
    "to be applied": _words(("施行", "实施")),
    "to be in force": _words(("起施行", "起生效")),
    "postponed": _words(("推迟", "延期")),
    "put off": _words(("推迟", "延后"), ("延期", "延后")),
    "narrow punctuation": _words(("，", ","), ("：", ":"), ("；", ";")),
    "semicolons": _words(("。", "；")),
    "formally": _words(("起施行", "起正式施行")),
}


@pytest.mark.parametrize("name", sorted(SAME_MEANING))
def test_a_change_that_keeps_the_meaning_keeps_the_answer(name: str) -> None:
    changed = []
    # batches 4 to 14 share one layout, which the changes rely on
    for case in CHECKS["cases"][:: 2 if name.startswith(("a", "to")) else 1]:
        if not "b04" <= case["id"] < "b15":
            continue
        documents = [
            (title, SAME_MEANING[name](text) if _notice(text) else text)
            for title, text in documents_of(case)
        ]
        found = base_of(documents).commencement_of(case["title"]).as_dict()["effective_on"]
        if found not in case["effective_on"]:
            changed.append((case["id"], found, case["effective_on"]))
    assert changed == []


# --- the rest of the knowledge base --------------------------------------------------------- #
def policy(title: str, day: str = "2024年1月1日", extra: str = "") -> tuple[str, str]:
    signed = "市水务局\n2023年11月1日"
    return title, f"《{title}》\n第一条 制定本办法。\n第十条 本办法自{day}起施行。{extra}\n{signed}"


def notice(
    body: str, day: str = "2023年12月1日", title: str = "关于施行日期的通知"
) -> tuple[str, str]:
    return title, f"{title}\n各有关单位：\n{body}\n市水务局\n{day}"


A, B = "青禾灌溉办法", "碧湖水价办法"
MOVED = notice(f"《{A}》延期至2024年7月1日起施行。")


def test_the_day_is_quoted_from_the_notice_and_the_reason_is_given() -> None:
    found = base_of([policy(A), MOVED]).commencement_of(A)
    assert found.effective_on == date(2024, 7, 1)
    assert [item.document_id for item in found.evidence] == ["d1"]
    assert "2024年7月1日" in found.evidence[0].quote


def test_without_a_notice_the_answer_says_what_the_corpus_cannot_show() -> None:
    found = base_of([policy(A)]).commencement_of(A)
    assert found.effective_on == date(2024, 1, 1)
    assert any("本库未见改期声明" in note and "语料并不完整" in note for note in found.notes)


def test_a_policy_that_is_not_in_the_corpus_has_no_day() -> None:
    found = base_of([policy(A)]).commencement_of("云岭林权规定")
    assert found.effective_on is None
    assert found.evidence == ()


def test_a_comparison_uses_the_day_that_applies() -> None:
    base = base_of([policy(A), policy(B, "2024年3月1日"), MOVED])
    result = base.compare([A, B], "effective_on")
    values = {row.subject: row.fact.value for row in result.rows if row.fact is not None}
    assert values == {A: date(2024, 7, 1), B: date(2024, 3, 1)}
    suspended = base_of([policy(A), policy(B), notice(f"《{A}》暂缓施行。")])
    rows = {row.subject: row for row in suspended.compare([A, B], "effective_on").rows}
    assert rows[A].fact is None and rows[A].conflict is not None


def test_a_repeal_waits_for_the_policy_that_declares_it() -> None:
    repeals = f"\n第十一条 《{B}》自本办法施行之日起废止。"
    documents = [policy(A, extra=repeals), policy(B, "2020年1月1日")]
    in_march = date(2024, 3, 1)
    assert (
        base_of(documents).status_as_of(B, in_march).status is TemporalStatus.REPEALED_PER_STATEMENT
    )
    moved = base_of([*documents, MOVED])
    assert moved.status_as_of(B, in_march).status is not TemporalStatus.REPEALED_PER_STATEMENT
    assert moved.status_as_of(B, date(2024, 7, 1)).status is TemporalStatus.REPEALED_PER_STATEMENT


def test_a_validity_counted_from_the_commencement_moves_with_it() -> None:
    text = policy(A, extra="有效期两年。")
    base = base_of([text, MOVED])
    assert base.status_as_of(A, date(2026, 3, 1)).status in IN_FORCE
    assert base_of([text]).status_as_of(A, date(2026, 3, 1)).status not in IN_FORCE


def test_a_document_added_later_is_read() -> None:
    base = base_of([policy(A)])
    assert base.commencement_of(A).effective_on == date(2024, 1, 1)
    base.add(extracted("later", *MOVED))
    assert base.commencement_of(A).effective_on == date(2024, 7, 1)


def test_reading_commencements_does_not_change_a_record() -> None:
    record = PolicyFactExtractor().extract("a", policy(A)[1], title=A)
    before = json.dumps(record.as_dict(), ensure_ascii=False, default=str)
    PolicyKnowledgeBase([record]).commencement_of(A)
    assert json.dumps(record.as_dict(), ensure_ascii=False, default=str) == before
    assert record == PolicyFactExtractor().extract("a", policy(A)[1], title=A)


TO_JULY = "2024年7月1日"
LATE = date(2024, 7, 1)
OWN = date(2024, 1, 1)
CITING = notice(
    f"按照《关于调整〈{A}〉施行日期的通知》要求，开展准备工作。",
    "2023年12月5日",
    "关于准备工作的通知",
)


def restating(day: str) -> tuple[str, str]:
    return notice(f"《{A}》自2024年1月1日起施行。", day, "关于学习的通知")


@pytest.mark.parametrize(
    ("documents", "expected", "said"),
    [
        # why there is no day is told apart
        (
            [notice(f"《关于延期施行〈{A}〉的通知》予以撤销。", title="通报")],
            None,
            "《通报》撤销了有关本文件施行日期的通知",
        ),
        ([CITING], None, "该通知不在本库中"),
        ([notice(f"据报道，《{A}》已推迟至{TO_JULY}起施行。")], None, "（2024-07-01），但本库没有"),
        ([notice(f"《{A}》暂缓施行。")], None, "未给出可用的新日期"),
        ([notice(f"《{A}》施行日期已改，原自2024年1月1日起施行。")], None, "未据此判断"),
        # a notice that is only cited may be the last one, unless a later one is known
        ([CITING, notice(f"《{A}》延期至{TO_JULY}起施行。", "2023年12月20日")], LATE, "为准"),
        ([CITING, notice(f"《{A}》延期至{TO_JULY}起施行。", "2023年12月2日")], None, "已被后来的"),
        # the only day that is mentioned beside a change is the one that was changed
        (
            [notice(f"《{A}》的施行日期已作调整。《{A}》自2024年1月1日起施行。")],
            None,
            "未给出可用的新日期",
        ),
        # the original day once more: after a change it contradicts, otherwise it is older news
        ([MOVED, restating("2023年12月9日")], None, "无法确认以哪一份为准"),
        ([MOVED, restating("2023年12月1日")], LATE, "为准"),
        ([MOVED, restating("")], LATE, "为准"),
        # another policy that mentions a day does not change it
        (
            [policy(B, extra=f"\n第十一条 《{A}》自{TO_JULY}起施行。")],
            OWN,
            "并未说明日期有变更，未采用",
        ),
    ],
)
def test_what_is_said_about_each_kind_of_notice(
    documents: Documents, expected: date | None, said: str
) -> None:
    found = base_of([policy(A), *documents]).commencement_of(A)
    assert found.effective_on == expected
    assert said in "".join(found.notes)


def test_a_document_that_only_cites_a_notice_is_not_called_superseded() -> None:
    later = notice(f"《{A}》延期至{TO_JULY}起施行。", "2023年12月20日")
    notes = "".join(base_of([policy(A), CITING, later]).commencement_of(A).notes)
    assert "关于准备工作的通知" not in notes


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (f"《{A}》按照调整后的施行日期执行。", None),
        (f"《{A}》推迟至{TO_JULY}起施行，其他河段自2024年9月1日起施行。", None),
        (f"东城区自{TO_JULY}起施行《{A}》。", None),
        (f"《{A}》原则上推迟至{TO_JULY}起施行。", None),
        (f"《{A}》推迟至{TO_JULY}起施行，《关于培训工作的通知》自2024年9月1日起废止。", LATE),
        (f"《{A}》自2024年1月1日起施行。\n青水发〔2023〕8号\n延期至{TO_JULY}。", LATE),
        (f"《{A}》、《{B}》已经印发。上述办法延期至{TO_JULY}起施行。", LATE),
    ],
)
def test_the_limits_of_a_change_are_read(body: str, expected: date | None) -> None:
    assert base_of([policy(A), notice(body)]).commencement_of(A).effective_on == expected


def test_a_later_sentence_about_a_part_is_mentioned() -> None:
    said = notice(f"《{A}》自2024年1月1日起施行。\n第八条延期至{TO_JULY}起施行。")
    found = base_of([policy(A), said]).commencement_of(A)
    assert found.effective_on == OWN
    assert "部分内容" in "".join(found.notes)


def test_notices_without_a_title_are_still_notices() -> None:
    untitled = [("", MOVED[1]), ("", MOVED[1].replace("各有关单位", "各相关单位"))]
    assert base_of([policy(A), *untitled]).commencement_of(A).effective_on == LATE


def test_a_policy_that_follows_another_one() -> None:
    text = f"《{A}》\n第一条 制定本办法。\n第十条 本办法自《{B}》施行之日起施行。\n市水务局"
    follows = (A, f"{text}\n2023年11月1日")
    without_day = (B, f"《{B}》\n第一条 制定本办法。\n市水务局\n2023年11月1日")
    unchanged = base_of([follows, policy(B)]).commencement_of(A)
    assert unchanged.effective_on == OWN
    assert "本库未见改期声明" in "".join(unchanged.notes)
    third = "云岭林权规定"
    tied = notice(f"《{A}》与《{third}》同步施行。", "2023年11月9日", "关于衔接的通知")
    found = base_of([follows, without_day, policy(third), tied]).commencement_of(A)
    assert found.effective_on is None


def test_a_day_changed_in_an_article_needs_that_article() -> None:
    changed = notice(f"将《{A}》第十条中的“2024年1月1日”改为“{TO_JULY}”。")
    assert base_of([policy(A), changed]).commencement_of(A).effective_on == LATE
    title, text = policy(A)
    unnumbered = (title, text.replace("第十条 ", "").replace("第一条 ", ""))
    assert base_of([unnumbered, changed]).commencement_of(A).effective_on is None


def test_an_explanation_does_not_give_the_original_day_of_a_policy() -> None:
    explains = (
        f"《{A}》解读",
        f"《{A}》解读\n一、出台背景\n为规范灌溉管理，市水务局制定了《{A}》。\n"
        f"二、施行时间\n《{A}》自{TO_JULY}起施行。\n2023年12月5日",
    )
    restored = notice(f"《{A}》恢复按原定日期施行。", "2023年12月20日")
    base = base_of([policy(A), MOVED, explains, restored])
    assert base.commencement_of(A).effective_on == OWN


def test_a_notice_that_issues_a_policy_gives_its_original_day() -> None:
    title = f"关于印发《{A}》的通知"
    text = f"{title}\n各有关单位：\n现将《{A}》印发给你们，本通知自2024年1月1日起施行。"
    issued = (title, f"{text}\n市水务局\n2023年11月1日")
    assert base_of([issued]).commencement_of(A).effective_on == OWN
    assert base_of([issued, MOVED]).commencement_of(A).effective_on == LATE


def test_a_number_of_another_policy_is_not_ignored() -> None:
    title, text = policy(B)
    numbered = (title, text.replace("》\n", "》\n（青水发〔2023〕9号）\n", 1))
    moved = notice(f"《{A}》（青水发〔2023〕9号）延期至{TO_JULY}起施行。")
    assert base_of([policy(A), numbered, moved]).commencement_of(A).effective_on == OWN


@pytest.mark.parametrize("before", ["海州市", "我市", "新版"])
def test_a_title_without_marks_is_found_behind_other_words(before: str) -> None:
    moved = notice(f"{before}{A}延期至{TO_JULY}起施行。")
    assert base_of([policy(A), moved]).commencement_of(A).effective_on == LATE
    tied = notice(f"{before}{A}与{before}{B}同步施行。", "2023年11月9日", "关于衔接的通知")
    other = notice(f"《{B}》延期至{TO_JULY}起施行。")
    assert base_of([policy(A), policy(B), tied, other]).commencement_of(A).effective_on is None


def test_a_record_without_its_text_answers_from_its_facts() -> None:
    record = replace(extracted("a", *policy(A)), context=None, commencements=None)
    assert PolicyKnowledgeBase([record]).commencement_of(A).effective_on == OWN
    read_too = PolicyKnowledgeBase([record, extracted("b", *MOVED)])
    assert read_too.commencement_of(A).effective_on == LATE


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        ("青禾灌慨办法", True),  # a wrong character
        ("青禾灌办法", True),  # one missing
        ("青禾灌溉溉办法", True),  # one repeated
        ("禾青灌溉办法", True),  # two exchanged
        ("青禾灌溉管理办法", True),
        ("青禾灌溉办法", False),  # the same
        ("碧湖水价办法", False),
        ("青禾灌溉细则", False),  # another kind of document
        ("", False),
    ],
)
def test_titles_that_are_nearly_the_same(other: str, expected: bool) -> None:
    assert nearly(A, other) is expected
    assert nearly(other, A) is expected


def test_an_exchange_and_a_wrong_character_are_two_mistakes() -> None:
    assert nearly("青禾片区农田灌溉办法", "青禾片区农田溉灌方法")
    assert nearly("青禾片区灌溉办法", "青禾片区溉灌办法")
    assert not nearly("青禾片区灌溉办法", "碧禾湖区排溉办法")


# --- G6: what grows with the corpus -------------------------------------------------------- #
def _corpus(notices: int, policies: int, wrong: str = "") -> tuple[Documents, list[str]]:
    signs = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉"
    names = [f"{signs[i // 20]}{signs[i % 20]}片区水务设施办法" for i in range(policies)]
    documents = [
        policy(name, extra=f"\n第十一条 本办法与《{names[i - 1]}》同步施行。" if i else "")
        for i, name in enumerate(names)
    ]
    for i in range(notices):
        name = names[i % policies].replace("设施", f"设{wrong}") if wrong else names[i % policies]
        body = f"《{name}》延期至2025年{i % 12 + 1}月1日起施行。"
        documents.append(notice(body, f"2024年{i % 12 + 1}月{i % 28 + 1}日", f"通知{i}"))
    return documents, names


@pytest.mark.parametrize("wrong", ["", "旋"])
def test_every_document_is_read_once_and_titles_are_compared_once(
    monkeypatch: pytest.MonkeyPatch, wrong: str
) -> None:
    documents, names = _corpus(100, 50, wrong)
    read: list[str] = []
    compared: list[tuple[str, str]] = []
    reads, compares = reading.read, network.nearly

    def counted_read(context: Any) -> Any:
        read.append(context.document_id)
        return reads(context)

    def counted_nearly(left: str, right: str) -> bool:
        compared.append((left, right))
        return compares(left, right)

    monkeypatch.setattr(network, "read", counted_read)
    monkeypatch.setattr(network, "nearly", counted_nearly)
    extractor = PolicyFactExtractor()
    base = PolicyKnowledgeBase(
        [extractor.extract(f"d{i}", x, title=t) for i, (t, x) in enumerate(documents)]
    )
    for name in names:
        base.commencement_of(name)
        base.status_as_of(name, date(2024, 6, 1))
    assert len(read) == len(set(read)) == len(documents)
    # every pair of a policy and a title that is not in the corpus at most a few times
    strays = 50 if wrong else 0
    assert len(compared) <= 3 * strays * len(names)


# --- one sentence of a notice ---------------------------------------------------------------- #
B = "河湾保护管理办法"
OWN_NUMBER = "海农规〔2023〕8号"
MISSPELT = "河湾保护管里办法"


def numbered_policy() -> tuple[str, str]:
    return B, (
        f"{B}\n{OWN_NUMBER}\n第十条 本办法自2024年1月1日起施行。\n海州市农业农村局\n2023年11月20日"
    )


def _said(body: str, *more: tuple[str, str], signer: str = "海州市农业农村局") -> date | None:
    title = "关于有关事项的通知"
    text = f"{title}\n各有关单位：\n{body}\n{signer}\n2023年12月20日"
    found = base_of([numbered_policy(), *more, (title, text)]).commencement_of(B)
    return found.effective_on


@pytest.mark.parametrize(
    "body",
    [
        # a 文号 beside a title that is misspelt, in the ways it is written
        f"《{MISSPELT}》（见{OWN_NUMBER}）推迟至{TO_JULY}起施行。",
        f"《{MISSPELT}》即{OWN_NUMBER}文件，推迟至{TO_JULY}起施行。",
        f"《{MISSPELT}》（海农规(2023)8号）推迟至{TO_JULY}起施行。",
        f"（{OWN_NUMBER}）《{MISSPELT}》推迟至{TO_JULY}起施行。",
        f"{OWN_NUMBER}：《{MISSPELT}》，施行日期推迟至{TO_JULY}。",
        f"《海州市农业农村局关于印发{MISSPELT}的通知》（{OWN_NUMBER}）推迟至{TO_JULY}起施行。",
        # a 文号 without a title
        f"{OWN_NUMBER}印发的管理办法推迟至{TO_JULY}起施行。",
        f"{OWN_NUMBER}文原定自2024年1月1日起施行，经研究推迟到{TO_JULY}起施行。",
        # the clause that sets the day
        f"对《{B}》第十条予以修改，将施行日期改为{TO_JULY}。",
        f"将《{B}》中“四、本办法自2024年1月1日起施行”调整为“四、本办法自{TO_JULY}起施行”。",
        # days that are not the new one
        f"《{B}》施行日期，由原定的1月1日，推迟为{TO_JULY}。",
        f"《{B}》推迟到明年年中（{TO_JULY}）起施行。",
        f"《{B}》自{TO_JULY}起施行，较原定日期推迟六个月。",
        f"《{B}》施行日期推迟到{TO_JULY}后，今年各项工作按现行政策执行。",
        f"《{B}》施行日期顺延至{TO_JULY}，2024年1月1日至6月30日期间仍执行原办法。",
        f"《{B}》自2024年1月1日起暂缓施行，自{TO_JULY}起正式施行。",
        f"《{B}》自{TO_JULY}起施行；2024年1月1日施行的规定停止执行。",
        # who decides, and what follows
        f"县财政局来函建议推迟施行《{B}》。经研究，同意推迟至{TO_JULY}施行。",
        f"《{B}》施行日期改为{TO_JULY}，以此次通知为准。",
        f"《{B}》施行日期有变，改为{TO_JULY}，请相互转告。",
        f"《{B}》的施行日期由2024年1月1日推迟至{TO_JULY}，现予公告。",
        # a sentence that is wrapped over two lines
        f"经局党组会议研究，决定将《{B}》的施行日\n期推迟至{TO_JULY}。",
    ],
)
def test_the_new_day_is_read(body: str) -> None:
    assert _said(body) == LATE


@pytest.mark.parametrize(
    "body",
    [
        # words that no rule knows, and that move the commencement all the same
        f"凡《{B}》所涉施行安排悉数推迟至{TO_JULY}施行。",
        f"《{B}》乃今年重点，兹奉府令推迟至{TO_JULY}施行。",
        f"有鉴于斯，《{B}》之施行推迟至{TO_JULY}。",
        # a day that no longer holds, or is in doubt
        f"2024年1月1日《{B}》暂不施行。",
        f"《{B}》2024年1月1日的施行日期取消。",
        f"《{B}》2024年1月1日能否施行，尚待研究，具体时间另行通知。",
        f"《{B}》推迟到{TO_JULY}后施行。",
        # nearly the title, and nothing that tells which document is meant
        f"《{MISSPELT}》推迟至{TO_JULY}起施行。",
        f"《{MISSPELT}》施行日期取消。",
    ],
)
def test_without_a_day_that_is_sure_there_is_no_answer(body: str) -> None:
    assert _said(body) is None


@pytest.mark.parametrize(
    "body",
    [
        # another thing has the day
        f"普查因故推迟至{TO_JULY}，《{B}》施行日期不受影响。",
        f"《{B}》规定的申报时间由2024年1月1日延至{TO_JULY}。",
        f"《{B}》咨询时间自{TO_JULY}起变更。",
        f"《{B}》施行不久，申请材料较多，现将材料精简，自{TO_JULY}起执行新的材料清单。",
        f"《{B}》自2024年1月1日起施行。2023年度资金清算截止时间延长至{TO_JULY}。",
        f"《{B}》实施细则的施行日期推迟至{TO_JULY}。",
        # nothing was decided
        f"有单位申请将《{B}》推迟到{TO_JULY}施行，经研究未予批准。",
        f"部分乡镇希望将《{B}》推迟至{TO_JULY}施行，我局正在研究。",
        # another document
        f"《{MISSPELT}》（海农规〔2023〕18号）推迟至{TO_JULY}起施行。",
        f"滨江新区《{MISSPELT}》推迟至{TO_JULY}起施行。",
        f"青羊湖区农业农村局印发的《{MISSPELT}》推迟至{TO_JULY}起施行。",
        f"《临江市农业农村局关于印发〈{MISSPELT}〉的通知》施行日期调整为{TO_JULY}。",
    ],
)
def test_what_does_not_concern_the_policy_changes_nothing(body: str) -> None:
    assert _said(body) == OWN


def test_the_signer_and_the_header_line_tell_two_places_apart() -> None:
    body = f"《{MISSPELT}》推迟至{TO_JULY}起施行。"
    assert _said(body) is None
    assert _said(body, signer="临江市农业农村局") == OWN
    issued = f"（海州市农业农村局2023年11月20日印发 {OWN_NUMBER}）"
    header = f"{B}\n{issued}\n第十条 本办法自2024年1月1日起施行。"
    title = "关于有关事项的通知"
    text = f"{title}\n各有关单位：\n{body}\n临江市农业农村局\n2023年12月20日"
    assert base_of([(B, header), (title, text)]).commencement_of(B).effective_on == OWN


FIRST_CHANGE = (
    f"关于延期施行《{B}》的通知",
    f"关于延期施行《{B}》的通知\n海农发〔2023〕30号\n各有关单位：\n《{B}》延期至2024年4月1日起施行。\n"
    "海州市农业农村局\n2023年12月20日",
)
ACT = f"《关于延期施行〈{B}〉的通知》"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("对海农发〔2023〕30号文件作如下修改：将“2024年4月1日”修改为“2024年7月1日”。", LATE),
        (f"{ACT}中“延期至2024年4月1日起施行”修改为“延期至{TO_JULY}起施行”。", LATE),
        (f"{ACT}规定的延期施行期限延长，《{B}》自{TO_JULY}起施行。", LATE),
        (f"{ACT}要求暂缓施行《{B}》。现条件已具备，决定自{TO_JULY}起施行。", LATE),
        (f"《{B}》原定2024年1月1日施行，后调整为2024年4月1日，现再调整为{TO_JULY}。", LATE),
        (f"《{B}》此前已两次推迟施行，现确定自{TO_JULY}起施行。", LATE),
        (
            f"《{B}》原定2024年1月1日施行，后延期至2024年4月1日。经研究，决定《{B}》自{TO_JULY}起施行。",
            LATE,
        ),
        (
            f"《{B}》施行日期已由{ACT}调整为2024年4月1日，不再另行调整。",
            date(2024, 4, 1),
        ),
        (f"海农发〔2023〕30号文件作废，《{B}》施行日期待定。", None),
    ],
)
def test_a_notice_about_an_earlier_notice(body: str, expected: date | None) -> None:
    title = "关于有关事项的补充通知"
    text = f"{title}\n海农发〔2024〕6号\n各有关单位：\n{body}\n海州市农业农村局\n2024年3月10日"
    documents = [numbered_policy(), FIRST_CHANGE, (title, text)]
    for order in itertools.permutations(documents):
        assert base_of(list(order)).commencement_of(B).effective_on == expected


@pytest.mark.parametrize(
    "body",
    [
        f"《{B}》原施行日期取消，新施行日期为{TO_JULY}。",
        f"《海州市农业农村局关于印发〈{B}〉的通知》（{OWN_NUMBER}）缓期施行至{TO_JULY}。",
    ],
)
def test_a_day_that_is_cancelled_is_no_repeal(body: str) -> None:
    title = "关于有关事项的通知"
    text = f"{title}\n各有关单位：\n{body}\n海州市农业农村局\n2023年12月20日"
    base = base_of([numbered_policy(), (title, text)])
    assert base.commencement_of(B).effective_on == LATE
    assert base.status_as_of(B, LATE).status in IN_FORCE
    assert base.status_as_of(B, LATE - timedelta(days=1)).status not in IN_FORCE


# --- after the first sealed set ------------------------------------------------------------- #
@pytest.mark.parametrize(
    "body",
    [
        f"《{A}》不再于2024年1月1日施行，改于{TO_JULY}施行。",
        f"《{A}》施行时间延后六个月（至{TO_JULY}）。",
        f"《{A}》中“2024年1月1日”应为“{TO_JULY}”。",
        f"《{A}》施行日期变更情况：变更前2024年1月1日，变更后{TO_JULY}。",
        f"《{A}》设六个月过渡期，过渡期满后自{TO_JULY}起施行。",
        f"《{A}》{TO_JULY}起方可施行。",
        f"《{A}》施行日期有误，正确日期为{TO_JULY}。",
        f"《{A}》暂定2024年1月1日施行，现确定于{TO_JULY}施行。",
        f"请注意，《{A}》施行日期已改，请以{TO_JULY}为施行日期。",
        f"将《{B}》和《{A}》的施行日期分别调整为2024年9月1日和{TO_JULY}。",
        f"会议讨论了《{A}》是否推迟的问题，决定推迟至{TO_JULY}施行。",
        f"《{A}》第十条施行日期修改为{TO_JULY}。",
        f"原文“本办法自2024年1月1日起施行”改为“本办法自{TO_JULY}起施行”，涉及文件为《{A}》。",
    ],
)
def test_other_ways_to_give_the_new_day(body: str) -> None:
    said = notice(body, title="关于有关工作的通知")
    assert base_of([policy(A), policy(B), said]).commencement_of(A).effective_on == LATE


@pytest.mark.parametrize(
    "body",
    [
        f"请各单位暂缓组织施行《{A}》。",
        f"经研究，不再于2024年1月1日施行《{A}》。",
        f"《{A}》无法于2024年1月1日如期施行。",
        f"《{A}》将晚于原定日期施行。",
        f"《{A}》推迟施行，施行日期不早于{TO_JULY}。",
        f"请各单位先不要施行《{A}》。",
        # no rule reads these: the day in the policy is in doubt all the same
        f"我局正在研究调整《{A}》的施行日期，在新的日期公布前暂不施行。",
        f"《{A}》的施行日期打了问号，市水务局将重新研究。",
        f"《{A}》施行时间已不作数，请勿引用。",
        f"对《{A}》的施行，市政府要求缓一缓。",
        f"《{A}》先放一放，施行时间再议。",
        f"《{A}》何日施行，以市政府批复为准。",
    ],
)
def test_a_commencement_in_doubt_has_no_day(body: str) -> None:
    said = notice(body, title="关于有关工作的通知")
    found = base_of([policy(A), said]).commencement_of(A)
    assert found.effective_on is None
    assert any(quote.quote in said[1] for quote in found.evidence)
    # the document explains it itself
    explained = notice(f"{body}\n《{A}》施行日期推迟至{TO_JULY}。", title="关于有关工作的通知")
    assert base_of([policy(A), explained]).commencement_of(A).effective_on in {None, LATE}


@pytest.mark.parametrize(
    "body",
    [
        f"《{A}》施行日期临近，请做好准备。",
        f"《{A}》施行后，用水户数量将有所变化。",
        f"《{A}》施行工作由水资源科负责，联系人变更为李某。",
        f"请更新《{A}》施行宣传栏内容。",
        f"原定5月召开的《{A}》施行动员会改在6月召开。",
        f"《{A}》的补贴停止执行，时间待定。",
        f"目前未收到《{A}》延期施行的通知。",
        f"我局从未发布推迟施行《{A}》的通知。",
        f"关于《{A}》推迟施行的报道与事实不符。",
        f"请不要擅自推迟施行《{A}》。",
        f"《{A}》施行日期如有调整，将另行通知。",
        f"会议讨论了《{A}》是否推迟至{TO_JULY}施行的问题，决定维持原定日期。",
    ],
)
def test_what_puts_nothing_in_doubt(body: str) -> None:
    said = notice(body, title="关于有关工作的通知")
    assert base_of([policy(A), said]).commencement_of(A).effective_on == OWN


GENERAL = "近期工作安排通知"
FIRST = notice(f"《{A}》推迟至{TO_JULY}起施行。\n请于2023年12月30日前报送名单。", title=GENERAL)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (f"《{GENERAL}》确定的施行日期再次推迟至2024年9月1日。", date(2024, 9, 1)),
        (f"《{GENERAL}》中的“{TO_JULY}”改为“2024年9月1日”。", date(2024, 9, 1)),
        # another day of the same notice
        (f"《{GENERAL}》中的“2023年12月30日”改为“2024年1月6日”。", LATE),
        (f"《{A}》施行日期以《{GENERAL}》为准。", LATE),
        (f"《{A}》施行日期以《另一通知》为准。", None),
    ],
)
def test_a_notice_known_by_what_it_says(body: str, expected: date | None) -> None:
    later = notice(body, "2024年2月10日", "关于有关事项的补充通知")
    for order in itertools.permutations([policy(A), FIRST, later]):
        assert base_of(list(order)).commencement_of(A).effective_on == expected


def test_a_notice_withdrawn_by_another_that_gives_the_day() -> None:
    body = f"撤销《{GENERAL}》，《{A}》自2024年9月1日起施行。"
    later = notice(body, "2024年2月10日", "关于有关事项的补充通知")
    base = base_of([policy(A), FIRST, later])
    assert base.commencement_of(A).effective_on == date(2024, 9, 1)
    assert base.status_as_of(A, date(2024, 9, 1)).status in IN_FORCE


def test_a_policy_that_is_repealed_stays_repealed() -> None:
    repeal = notice(f"废止《{A}》。", "2024年3月10日", "关于废止有关文件的决定")
    for documents in ([policy(A), repeal], [policy(A), MOVED, repeal]):
        status = base_of(documents).status_as_of(A, date(2025, 1, 1)).status
        assert status not in IN_FORCE


@pytest.mark.parametrize(
    ("title", "own"),
    [
        ("关于加强灌溉用水管理的通知", "本通知"),
        ("关于划定禁止取水区域的通告", "本通告"),
        ("关于实施分区计量的决定", "本决定"),
    ],
)
def test_a_policy_that_is_itself_a_notice(title: str, own: str) -> None:
    text = f"{title}\n一、落实责任。\n二、{own}自2024年1月1日起施行。\n市水务局\n2023年11月1日"
    moved = notice(f"《{title}》推迟至{TO_JULY}起施行。", title="关于有关工作的通知")
    base = base_of([(title, text), moved])
    assert base.commencement_of(title).effective_on == LATE
    kept = notice(f"按照《{title}》，申报截止日期推迟至{TO_JULY}。", title="关于有关工作的通知")
    assert base_of([(title, text), kept]).commencement_of(title).effective_on == OWN


def test_another_day_of_the_article_on_commencement_is_not_the_commencement() -> None:
    title, text = policy(A)
    two = (title, text.replace("起施行。", "起施行，2024年3月1日前完成登记。"))
    changed = notice(f"将《{A}》第十条中的“2024年3月1日”改为“{TO_JULY}”。")
    assert base_of([two, changed]).commencement_of(A).effective_on == OWN


def test_what_is_not_understood_is_said() -> None:
    said = notice(f"《{A}》先放一放，施行时间再议。", title="关于有关工作的通知")
    notes = "".join(base_of([policy(A), said]).commencement_of(A).notes)
    assert "无法确认其含义" in notes


def test_a_number_cited_on_a_line_of_the_text_is_not_that_of_the_document() -> None:
    title, text = policy(A)
    cites = (title, text.replace("第十条", "第二条 下列文件继续有效。\n青水发〔2023〕9号\n第十条"))
    moved = notice(f"青水发〔2023〕9号文件延期至{TO_JULY}起施行。", title="关于有关工作的通知")
    assert base_of([cites, moved]).commencement_of(A).effective_on == OWN


# --- a new day counts only when every word around it is understood ------------------------- #
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # behind the change: only what is known to be harmless leaves it as it is
        (f"《{A}》推迟至{TO_JULY}起施行，请做好宣传工作。", LATE),
        (f"《{A}》推迟至{TO_JULY}起施行，有效期五年。", LATE),
        (f"《{A}》推迟至{TO_JULY}起施行，坊间对此津津乐道。", None),
        (f"《{A}》推迟至{TO_JULY}起施行，司法局提出反对。", None),
        (f"《{A}》推迟至{TO_JULY}起施行，等县政府批复后再正式公布。", None),
        (f"《{A}》推迟至{TO_JULY}起施行，须取得县政府同意。", None),
        # in front of it, and between the name and the change
        (f"坊间津津乐道《{A}》推迟至{TO_JULY}起施行。", None),
        (f"《{A}》貌似推迟至{TO_JULY}起施行。", None),
        # in the next sentence
        (f"《{A}》推迟至{TO_JULY}起施行。上述内容系误传。", OWN),
        (f"《{A}》推迟至{TO_JULY}起施行。该方案最终落选。", OWN),
        (f"《{A}》推迟至{TO_JULY}起施行。上述安排请遵照执行。", LATE),
        # it stays as it was
        (f"曾考虑将《{A}》推迟至{TO_JULY}起施行，现决定仍按原日期施行。", OWN),
        (f"《{A}》推迟至{TO_JULY}起施行，仅为初步设想。", OWN),
        # only the new day is still to be approved
        (f"《{A}》推迟施行，待县政府批准新的日期后公布。", None),
    ],
)
def test_a_new_day_needs_every_word_to_be_understood(body: str, expected: date | None) -> None:
    for title in ("关于有关工作的通知", f"关于推迟施行《{A}》的通知"):
        base = base_of([policy(A), notice(body, title=title)])
        assert base.commencement_of(A).effective_on == expected, title


@pytest.mark.parametrize(
    ("title", "body", "expected"),
    [
        (f"关于印发《{A}》实施细则的通知", f"本细则自{TO_JULY}起施行。", OWN),
        (f"关于印发《{A}》实施细则的通知", f"自{TO_JULY}起施行。", OWN),
        (f"关于《{A}》宣传活动调整的通知", f"自{TO_JULY}起施行。", OWN),
        (f"关于做好《{A}》贯彻工作的通知", f"《{A}》自{TO_JULY}起施行。", None),
        (f"关于《{A}》的补充通知", f"《{A}》自{TO_JULY}起施行。", LATE),
        ("关于有关工作的通知", f"建议《{A}》推迟至{TO_JULY}施行，县政府同意征求意见。", OWN),
        ("关于有关工作的通知", f"拟将《{A}》推迟至{TO_JULY}施行。推迟至{TO_JULY}施行。", OWN),
        (
            "关于有关工作的通知",
            f"建议推迟施行《{A}》，现征求意见。\n《{A}》推迟至{TO_JULY}施行。",
            None,
        ),
    ],
)
def test_whose_day_it_is_and_whether_it_is_decided(
    title: str, body: str, expected: date | None
) -> None:
    said = notice(body, title=title)
    assert base_of([policy(A), said]).commencement_of(A).effective_on == expected


CHANGED = f"《{A}》推迟至{TO_JULY}施行。"


@pytest.mark.parametrize("gap", ["", "\n", "请各单位做好准备。\n"])
@pytest.mark.parametrize(
    ("said", "expected"),
    [
        # the change was not made
        ("该提案已撤回。", OWN),
        ("以上为待审议事项。", OWN),
        ("本次会议未就该提议形成决议。", OWN),
        ("经核实，该说法不实。", OWN),
        ("上述调整须经县政府批准后生效。", OWN),
        ("最终县政府维持了原来的安排。", OWN),
        ("妥否，请批示。", OWN),
        ("该提案已撤回，新的日期尚未确定。", OWN),
        ("市水务局声明：上述调整并未获批。", OWN),
        ("上述日期是座谈会提出的意见，尚待县政府审定。", OWN),
        ("有关推迟施行的请示，县政府批复不同意。", OWN),
        ("改造方案获得通过，推迟施行的方案未获通过。", OWN),
        # it is taken up in words that no rule can read
        ("对此县政府没有松口。", None),
        ("关于推迟施行的建议，县政府认为没有必要。", None),
        ("该段文字摘自企业来信。", None),
        ("这个主意大家觉得不妥。", None),
        ("上述决定已被县政府撤销。", None),
        ("该方案征求意见已结束。", None),
        ("该念头没有实施。", None),
        # it was made
        ("该方案一度被搁置，后经县政府批准实施。", LATE),
        ("这是县政府综合考虑实际作出的决定。", LATE),
        ("上述推迟不等于放松监管。", LATE),
        ("该日期已经批准，原定培训方案已经撤销。", LATE),
        ("该日期已经县政府审定，配套办法尚在起草。", LATE),
        ("该日期不变，冷库项目暂缓。", LATE),
        ("县政府批准了上述调整，但没有批准摊位费调整方案。", LATE),
        ("该施行日期已获批准，此前的征求意见稿作废。", LATE),
        ("这是县政府听取各方意见后的决定。", LATE),
        ("夜市方案获得通过，其余未获通过。", LATE),
        ("对该标准尚未批准。", LATE),
        ("会议讨论了停车收费问题。该问题未形成决议。", LATE),
        ("各市场要加强防火安排。该安排未获批准。", LATE),
        ("各市场上报了改造方案。该方案未获批准。", LATE),
        ("市场收费情况已经公布。该情况不属实。", LATE),
        # it is on another matter
        ("关于减免租金的申请，县政府作出不予同意的批复。", LATE),
        ("该县未就收费标准形成决议。", LATE),
        ("会议没有采纳增设夜市的建议。", LATE),
        ("有代表建议修改第五条。该建议未被采纳。", LATE),
        ("该项目资金没有到位。", LATE),
        ("县政府曾未予批准。", LATE),
        ("这些措施尚未落实的，限期落实。", LATE),
        ("对这一变更，各单位应当在显著位置公示。", LATE),
    ],
)
def test_what_a_later_sentence_says_of_a_change(gap: str, said: str, expected: date | None) -> None:
    base = base_of([policy(A), notice(f"{CHANGED}{gap}{said}", title="关于有关工作的通知")])
    assert base.commencement_of(A).effective_on == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            f"《{A}》推迟至2024年5月1日施行。该提案已撤回。\n现决定《{A}》推迟至{TO_JULY}施行。",
            LATE,
        ),
        (
            f"《{A}》推迟至2024年5月1日施行，该方案未获通过。\n县政府决定《{A}》自{TO_JULY}起施行。",
            LATE,
        ),
        (f"《{A}》推迟至{TO_JULY}施行（该方案未获批准）。", OWN),
        (f"《{A}》推迟至{TO_JULY}施行（建议稿）。", OWN),
        (f"《{A}》推迟至{TO_JULY}施行（县政府第5次常务会议通过）。", LATE),
        (f"有代表提出，将《{A}》推迟至{TO_JULY}施行。", OWN),
        (f"县政府提出，将《{A}》推迟至{TO_JULY}施行。", LATE),
        (f"有代表提出，将《{A}》推迟至{TO_JULY}施行，县政府已同意。", LATE),
        (f"{CHANGED}\n此前印发的征求意见稿作废。", LATE),
    ],
)
def test_the_last_decision_is_the_one_that_holds(body: str, expected: date) -> None:
    base = base_of([policy(A), notice(body, title="关于有关工作的通知")])
    assert base.commencement_of(A).effective_on == expected


@pytest.mark.parametrize(
    ("said", "of_a", "of_b"),
    [
        ("该提案未获批准。", LATE, OWN),
        ("以上调整均未获批准。", OWN, OWN),
        ("以上调整已经县政府批准。", LATE, LATE),
        ("《乙县灌溉办法》的上述调整未获批准。", LATE, OWN),
    ],
)
def test_which_of_two_changes_is_meant(said: str, of_a: date, of_b: date) -> None:
    other = "乙县灌溉办法"
    body = f"{CHANGED}\n《{other}》推迟至{TO_JULY}施行。\n{said}"
    base = base_of([policy(A), policy(other), notice(body, title="关于有关工作的通知")])
    assert base.commencement_of(A).effective_on == of_a
    assert base.commencement_of(other).effective_on == of_b


def test_a_policy_called_a_scheme_and_what_was_proposed_are_not_told_apart() -> None:
    """该方案尚待批准 is said of 《…方案》 or of its change: no day is given."""

    title, text = "青禾灌溉方案", policy(A)[1].replace(A, "青禾灌溉方案")
    said = notice(f"《{title}》推迟至{TO_JULY}起施行。该方案尚待县政府批准。")
    assert base_of([(title, text), said]).commencement_of(title).effective_on is None


def test_the_known_defects_are_listed() -> None:
    """NEW-16 stays open: later sentences in open words that are still not understood.

    A case that is solved has to lose its mark, and no other may be added to them.
    """

    defects = [case for case in CHECKS["cases"] if "defect" in case]
    assert len(defects) == 9 and all(faults(case) for case in defects)


def test_the_rules_made_under_a_policy_do_not_date_it() -> None:
    title = f"关于印发《{A}》实施细则的通知"
    alone = base_of([notice(f"本细则自{TO_JULY}起施行。", title=title)])
    assert alone.commencement_of(A).effective_on is None


def test_a_policy_called_a_scheme_is_not_what_was_said_before() -> None:
    title, text = "青禾灌溉方案", policy(A)[1].replace(A, "青禾灌溉方案")
    said = notice(f"《{title}》推迟至{TO_JULY}起施行。该方案适用于全市灌区。")
    assert base_of([(title, text), said]).commencement_of(title).effective_on == LATE


@pytest.mark.parametrize("word", ["根据", "依据", "按照", "经"])
def test_the_authority_that_is_cited_is_not_the_issuer(word: str) -> None:
    """根据县政府D的批复 was read as an issuer of another region, and the notice was dropped."""

    body = f"{word}县政府2023年12月5日的批复，《{A}》推迟至{TO_JULY}起施行。"
    assert base_of([policy(A), notice(body)]).commencement_of(A).effective_on == LATE


def test_a_suspension_that_was_only_considered_leaves_the_status_alone() -> None:
    said = notice(f"原来考虑将《{A}》暂缓至{TO_JULY}实施，现决定仍按原日期实施。")
    base = base_of([policy(A), said])
    assert base.commencement_of(A).effective_on == OWN
    assert base.status_as_of(A, LATE).status in IN_FORCE


def test_no_word_list_replaces_another_one() -> None:
    """A second constant of the same name would silently take the place of the first."""

    folder = Path(network.__file__).parent
    for path in sorted(folder.glob("*.py")):
        names = re.findall(r"^(?:def |class )?(\w+)(?: = |\(|:)", path.read_text("utf-8"), re.M)
        twice = {name for name in names if names.count(name) > 1}
        assert twice == set(), path.name


def test_a_long_list_of_bodies_is_read_in_time() -> None:
    """A nested repetition took seconds for 24 characters, and twice as long for each more."""

    started = time.perf_counter()
    assert wording.leads_in("局" * 400)
    assert not wording.leads_in("局" * 400 + "甲乙丙丁")
    assert time.perf_counter() - started < 2
    for lead, known in (("市政府会议决定将", True), ("会议", True), ("有单位宣称", False)):
        assert wording.leads_in(lead) is known, lead
