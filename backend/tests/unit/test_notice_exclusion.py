"""An exclusion needs both independently checkable identity and event evidence."""

from dataclasses import replace
from itertools import product
from random import Random

import pytest

from app.rag.policy_names import NoticeNames
from app.rag.timing import EventOwner, _NoticeScope
from tests.unit.test_chat_evidence_binding import DIRECT, INTRO, notice
from tests.unit.test_round3_evidence import GATE, START, A, B, Q, hit

EVENT = "的施行日期调整为2026年9月1日。"
NUMBER = "晨财〔2026〕3号"
FOREIGN = "晨财〔2025〕3号"


def _scope(*titles, target=DIRECT):
    return _NoticeScope(target, NoticeNames(frozenset((target.title, *titles))))


def _owner(scope, text):
    count = len(scope.exclusions)
    part, owner, _ = next(scope.clauses(scope.names.expand(text)))
    if owner is not EventOwner.OTHER:
        assert len(scope.exclusions) == count
        return owner
    assert len(scope.exclusions) == count + 1
    proof = scope.exclusions[-1]
    assert proof.event == part and proof.identities
    for identity, source in proof.identities:
        if source == "retrieved_title":
            assert identity in scope.names.titles and identity != scope.target.title
        elif source == "notice_title":
            assert f"《{identity}》" in part
            assert identity != scope.target.title
            letters = iter(scope.target.title)
            assert not all(char in letters for char in identity)
        elif source == "declaration":
            declaration = scope.names.declarations[identity]
            assert declaration.ordered and identity in declaration.titles
        else:
            assert source == "subject_number" and identity == FOREIGN
        assert identity in part
    return owner


@pytest.mark.parametrize(
    "place,modifier",
    [
        ("浦东新区", "浦东区"),
        ("临港新片区", "临港区"),
        ("临港新片区", "自贸区"),
        ("晨光", "沿海"),
        ("晨光", "高新区"),
        ("晨光", "经济开发区"),
        ("杭州市", "宁波市财政局"),
    ],
)
def test_same_text_requires_positive_evidence_to_exclude(place, modifier):
    title = place + "企业补贴办法"
    source = hit("本办法" + START + "。", title)
    intro = f"《{title}》（下称补贴办法）已印发。"
    peer = modifier + "补贴办法"
    for quoted, split, other in product([True, False], repeat=3):
        change = "现将" + (f"《{peer}》" if quoted else peer) + EVENT
        docs = (
            [source, notice(0, intro), notice(1, change)]
            if split
            else [source, notice(0, intro + change)]
        )
        if other:
            docs.append(hit("另行公布。", peer))
        for pool in (docs, docs[::-1]):
            answer = GATE.assess(f"《{title}》何时开始施行？", pool)
            if other:
                assert answer.supported_chunk_ids == (title,)
            else:
                assert answer.reason == "conflicting_evidence" and not answer.supported_chunk_ids


def test_random_renaming_never_creates_a_witness():
    rng = Random(210021)
    for _ in range(128):
        tag = "".join(chr(rng.randrange(0x4E00, 0x9FA5)) for _ in range(rng.randrange(1, 24)))
        candidate = tag + "补贴办法"
        for name in (candidate, "补贴办法" + tag, f"《{candidate}》", f"《补贴办法{tag}》"):
            scope = _scope()
            scope.names.expand(f"《{A}》（下称补贴办法）已公布。")
            assert _owner(scope, "现将" + name + EVENT) in (EventOwner.TARGET, EventOwner.UNCERTAIN)
            assert set(scope.names.declarations) == {A}
        assert _owner(_scope(candidate), f"现将《{candidate}》" + EVENT) is EventOwner.OTHER
        assert _owner(_scope(candidate), f"现将《{candidate}》与《{A}》" + EVENT).blocks_old_date


def test_only_an_event_subject_can_prove_exclusion():
    for scope in (_scope(B), _scope()):
        if B not in scope.names.titles:
            scope.names.expand(f"《{B}》（下称乙办法）已印发。")
        assert _owner(scope, f"现对《{B}》作如下调整") is EventOwner.OTHER
        for text in (
            f"请查阅《{B}》",
            f"现将《{B}》《未知规定》" + EVENT,
            f"现将《{A}》暨《{B}》" + EVENT,
        ):
            assert _owner(scope, text) is not EventOwner.OTHER
        assert scope.title_owner(f"关于调整《{A}》和《{B}》施行日期的通知") is not EventOwner.OTHER
    defined = _scope()
    defined.names.expand(f"《{B}》（下称乙办法）已印发。")
    assert _owner(defined, "现将乙办法" + EVENT) is EventOwner.OTHER
    assert defined.exclusions[-1].identities == ((B, "declaration"),)


def test_declarations_cannot_prove_an_earlier_occurrence():
    body = INTRO + f"现将{B}" + EVENT + f"《{B}》（下称乙办法）已公布。"
    assert GATE.assess(Q, [DIRECT, notice(0, body)]).reason == "conflicting_evidence"
    assert GATE.assess(Q, [DIRECT, notice(0, body), hit("已公布。", B)]).supported_chunk_ids == (A,)


def test_numbers_must_be_exact_unique_and_bound_to_the_event_subject():
    source = hit(DIRECT.content, document_number=NUMBER)
    scope = _scope(B, target=source)
    assert _owner(scope, f"《{A}》（{FOREIGN}）" + EVENT) is EventOwner.OTHER
    for text in (
        f"《{A}》（晨财[２０２６]３号）",
        f"《{A}》（〔2025〕3号）",
        f"《{A}》参见{FOREIGN}",
        f"《{A}》（{FOREIGN}）和《{B}》",
        f"《{A}》（{FOREIGN}）（{NUMBER}）",
        f"《{B}》（{NUMBER}）",
    ):
        assert _owner(scope, text + EVENT).blocks_old_date


@pytest.mark.parametrize(
    "metadata,expected",
    [
        ({"target_jurisdiction": "宁波市"}, None),
        ({"document_number": FOREIGN}, None),
        ({"target_document_number": "不详"}, None),
        ({"target_document_version": "未知"}, None),
        ({"target_document_version": "02"}, None),
        ({"target_document_version": 1}, "target_document_version"),
        ({"target_document_number": FOREIGN}, "target_document_number"),
        ({"target_document_number": NUMBER, "target_document_version": 1}, None),
    ],
)
def test_explicit_links_cannot_overrule_contradictory_or_joint_evidence(metadata, expected):
    source = hit(DIRECT.content, document_number=NUMBER, document_version=2, jurisdiction="杭州市")
    scope = _scope(target=source)
    change = notice(0, f"《{A}》" + EVENT, **metadata)
    assert scope.compatible(change) is (expected is None)
    if expected:
        (proof,) = scope.exclusions
        assert proof.event == change.chunk_id and proof.identities[0][1] == expected
    else:
        assert not scope.exclusions
    for text in (f"《{A}》（{NUMBER}）", f"《{A}》与《{B}》"):
        assert scope.compatible(replace(change, content=text + EVENT))


def test_known_name_inside_an_unverified_object_is_not_an_event_binding():
    for other in ("浦东区补贴办法", "补贴办法操作规程"):
        for prefix in ("甲", "自贸区", "辖区内新修订的"):
            scope = _scope(other)
            scope.names.expand(f"《{A}》（下称补贴办法）已印发。")
            assert _owner(scope, f"现将{prefix}{other}" + EVENT) is EventOwner.UNCERTAIN
            assert _owner(scope, f"现将{other}" + EVENT) is EventOwner.OTHER


@pytest.mark.parametrize("boundary", ["：", ":\n一、", "。", "；", "，", ",", ""])
@pytest.mark.parametrize("verb", ["明确如下", "特作交代", "作以下安排"])
def test_unresolved_commencement_heading_carries_veto_across_structure(boundary, verb):
    start = f"现就《{A}》施行有关事宜{verb}{boundary}"
    event = "施行日期延期至2026年9月1日。"
    for context in (
        [notice(0, start + event)],
        [notice(0, start), notice(1, event)],
        [notice(0, start), notice(1, "各地做好宣传工作。"), notice(2, event)],
    ):
        result = GATE.assess(Q, [DIRECT, *reversed(context)])
        assert result.reason == "conflicting_evidence"
        assert not result.supported_chunk_ids


@pytest.mark.parametrize(
    "name", ["浦东区补贴办法", "自贸区补贴办法", "任意未注册名称", "补贴办法申报指引", "办法"]
)
def test_unverified_first_event_cannot_fall_through_as_ellipsis(name):
    for text in (f"现将{name}" + EVENT, f"现将“{name}”" + EVENT):
        assert _owner(_scope(), text) is EventOwner.UNCERTAIN
        result = GATE.assess(Q, [DIRECT, notice(0, text)])
        assert result.reason == "conflicting_evidence" and not result.supported_chunk_ids
    assert _owner(_scope(name), f"现将《{name}》" + EVENT) is EventOwner.OTHER


def test_unverified_heading_and_incomplete_name_must_not_clear_a_veto():
    assert _owner(_scope(), f"现对{B}作如下调整") is EventOwner.UNCERTAIN
    assert _owner(_scope(), f"现对《{B}》作如下调整") is EventOwner.OTHER
    for name in (B + "附录", B + "申报指引", B + "单行本"):
        assert _owner(_scope(B), "现将" + name + EVENT) is EventOwner.UNCERTAIN
    for title in (A, B, "未收录文件"):
        scope = _scope(target=hit(DIRECT.content, document_number=NUMBER))
        assert _owner(scope, f"《{title}》（{FOREIGN}）" + EVENT) is EventOwner.OTHER
        assert _owner(scope, f"《{title}》（{NUMBER}）" + EVENT) is EventOwner.TARGET


@pytest.mark.parametrize("separator", ["：", ":"])
@pytest.mark.parametrize("split", [False, True])
def test_table_value_inherits_only_the_verified_row_subject(separator, split):
    other = hit("本办法自2026年3月1日起施行。", B)
    for name, sources, block in [(B, [other], False), (B, [], True), (A, [other], True)]:
        row = f"政策名称{separator}{name}；原施行日期{separator}2026年3月1日；"
        for object_name in ("", "未核实主体的"):
            cell = f"调整后{object_name}施行日期{separator}2026年9月1日。"
            chunks = [notice(0, row), notice(1, cell)] if split else [notice(0, row + cell)]
            decision = GATE.assess(Q, [*reversed(chunks), DIRECT, *sources])
            if block or object_name:
                assert decision.reason == "conflicting_evidence"
                assert not decision.supported_chunk_ids
            else:
                assert decision.supported_chunk_ids == (A,)


def test_explicit_title_requires_a_distinct_identity_and_a_governing_event():
    title = "浦东新区企业补贴办法"
    source = hit(DIRECT.content, title)
    for name in (B, title + "实施细则", "远山企业补贴办法"):
        scope = _scope(target=source)
        assert _owner(scope, f"现将《{name}》" + EVENT) is EventOwner.OTHER
        assert scope.exclusions[-1].identities == ((name, "notice_title"),)
        assert _owner(scope, f"现将{name}" + EVENT).blocks_old_date
        assert _owner(scope, f"现将《{name}》和《{title}》" + EVENT).blocks_old_date
    for name in (
        "办法",
        "企业补贴办法",
        "浦东区补贴办法",
        "上海市" + title,
        title + "（试行）",
        title + "（2026年修订）",
    ):
        assert _owner(_scope(target=source), f"现对《{name}》" + EVENT).blocks_old_date
    rng = Random(2112)
    for _ in range(100):
        name = "".join(c for c in title[:-2] if rng.getrandbits(1)) + title[-2:]
        assert _owner(_scope(target=source), f"现将《{name}》" + EVENT).blocks_old_date


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("pronoun", ["该办法", "其", ""])
def test_background_cannot_own_a_following_change(split, pronoun):
    for cause in (
        "鉴于实际情况，",
        f"因《{B}》延期施行，",
        f"为与《{B}》施行相衔接，",
        f"据悉《{B}》已印发，",
        f"《{B}》施行后，",
    ):
        for lead in (INTRO, f"《{A}》（下称补贴办法）已印发。"):
            for event in ("施行日期延期至", "生效时间调整为", "延期至"):
                change = pronoun + event + "2026年9月1日。"
                parts = [lead + cause, change] if split else [lead + cause + change]
                pool = [DIRECT, hit("另文公布。", B), *[notice(i, x) for i, x in enumerate(parts)]]
                for ranked in (pool, pool[::-1]):
                    result = GATE.assess(Q, ranked)
                    assert result.reason == "conflicting_evidence"
                    assert not result.supported_chunk_ids


@pytest.mark.parametrize(
    "frame",
    [
        "{}与本通知同步施行。",
        "本通知与{}同时施行。",
        "{}参照本通知施行。",
        "{}自本通知施行之日起执行。",
        "{}的施行日期参照本通知执行。",
    ],
)
def test_joint_or_dependent_commencement_never_supplies_a_date(frame):
    date = "本通知自2026年9月1日起施行。"
    for subject in (A, B):
        joint = frame.format(f"《{subject}》")
        for texts in ([date + joint], [joint + date], [joint, date], [date, joint]):
            decision = GATE.assess(Q, [DIRECT, *[notice(i, t) for i, t in enumerate(texts)]])
            if subject == A:
                assert decision.reason == "conflicting_evidence"
                assert not decision.supported_chunk_ids
            else:
                assert decision.supported_chunk_ids == (A,)


def test_explicit_notice_declaration_is_not_a_change_to_a_referenced_policy():
    title = "关于调整政策施行日期的通知"
    body = f"《{title}》（以下简称《通知》）已印发。《通知》施行日期延期至2026年9月1日。"
    result = GATE.assess(Q, [DIRECT, replace(notice(0, body), title=title)])
    assert result.supported_chunk_ids == (A,)


@pytest.mark.parametrize("quotes", ["「」", "“”", "『』", "‘’", '""'])
def test_normalizing_ordinary_quotes_cannot_create_a_formal_title(quotes):
    change = f"现将{quotes[0]}{B}{quotes[1]}" + EVENT
    assert _owner(_scope(), change) is EventOwner.UNCERTAIN
    assert GATE.assess(Q, [DIRECT, notice(0, change)]).reason == "conflicting_evidence"


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("delimiter", ["，", ","])
def test_linked_clauses_preserve_the_field_but_rebind_the_subject(split, delimiter):
    def check(first, second, veto):
        lead = first + delimiter
        chunks = [notice(0, lead), notice(1, second)] if split else [notice(0, lead + second)]
        for order in (chunks, chunks[::-1]):
            decision = GATE.assess(Q, [DIRECT, *order])
            assert decision.sufficient is not veto, (first, second, order)
            if veto:
                assert decision.reason == "conflicting_evidence"

    for policy, field, change in product((A, B), ("施行日期", "生效时间"), ("调整", "变更")):
        check(f"对于《{policy}》的{field}", f"现{change}为2026年9月1日。", policy == A)
        check(f"《{B}》{field}{change}为2026年9月1日", f"《{policy}》同步{change}。", policy == A)
        check(f"鉴于《{policy}》配套系统尚未建成", f"其{field}延期至2026年9月1日。", policy == A)
        check(f"《{policy}》随本通知印发", "自2026年9月1日起施行。", policy == A)
    heading = f"现对《{B}》作如下调整。"
    check(heading + f"鉴于《{A}》配套系统尚未建成", "其施行日期延期至2026年9月1日。", True)
    check(heading + f"《{A}》随本通知印发", "自2026年9月1日起施行。", True)
    check(f"《{B}》施行日期调整为2026年9月1日", f"《{A}》申报截止时间同步调整。", False)
    check(f"鉴于《{B}》与《{A}》尚待衔接", "其施行日期延期至2026年9月1日。", True)
    check(f"《{B}》随本通知印发", f"《{A}》自2026年9月1日起施行。", True)


def test_implicit_exclusion_requires_a_unique_proven_antecedent_and_its_predicate():
    predicate = "其施行日期延期至2026年9月1日"
    for name in (B, A, "暂行管理规定", "企业补贴办法", f"{B}》和《远山企业补贴办法"):
        scope = _scope()
        lead = f"鉴于《{name}》尚未公布"
        owner = scope.antecedent(lead, predicate)
        if name == B:
            assert owner is EventOwner.OTHER
            (proof,) = scope.exclusions
            assert proof.identities == ((B, "notice_title"),)
            assert proof.event == lead + "，" + predicate
        else:
            assert owner.blocks_old_date and not scope.exclusions


def test_composing_document_form_and_function_does_not_create_a_distinct_topic():
    for prefix, function, kind in product(
        ("", "暂行", "试行"), ("管理", "实施", "配套工作"), ("办法", "细则", "规定", "方案")
    ):
        name = prefix + function + kind
        assert _owner(_scope(), f"现将《{name}》" + EVENT).blocks_old_date
        assert _owner(_scope(), f"现将《远山生态补偿{name}》" + EVENT) is EventOwner.OTHER


@pytest.mark.parametrize("boundary", ["。", "；", "，", "\n\n", "。\n一、"])
def test_reference_to_change_does_not_require_a_repeated_field_or_predicate(boundary):
    disposition = f"《{B}》的生效时间变更为2026年10月1日"
    for form, target in product(
        ("《{}》同步调整", "上述调整同时适用于《{}》", "《{}》亦同", "《{}》照此办理"),
        (A, B),
    ):
        body = disposition + boundary + form.format(target) + "。"
        decision = GATE.assess(Q, [DIRECT, notice(0, body)])
        assert decision.sufficient == (target == B), body


def test_change_history_follows_order_but_not_version_document_or_attachment():
    first = notice(0, f"现对《{B}》作如下调整。")
    date = notice(1, "施行日期延期至2026年9月1日。")
    target = notice(5, f"《{A}》按前项办理。")
    for end in (
        target,
        replace(target, metadata={**target.metadata, "attachment_id": "annex"}),
        replace(target, metadata={**target.metadata, "document_version": 4}),
        replace(target, document_id="unrelated"),
    ):
        pool = [DIRECT, first, date, notice(2, "请各地认真做好宣传工作。"), end]
        for ranked in (pool, pool[::-1]):
            decision = GATE.assess(Q, ranked)
            assert decision.sufficient == (end is not target)
    assert GATE.assess(
        Q, [DIRECT, notice(0, target.content), notice(1, first.content), notice(2, date.content)]
    ).sufficient


@pytest.mark.parametrize("frame", ["", "决定将", "经研究决定将", "现将", "现决定将", "拟将"])
def test_pronoun_reference_depends_on_identity_not_the_disposition_frame(frame):
    for policy, gap in product((A, B), (False, True)):
        lead = f"鉴于《{policy}》尚待完善，"
        action = f"{frame}其施行日期推迟至2026年9月1日。"
        chunks = [notice(0, lead), notice(1, action)] if gap else [notice(0, lead + action)]
        assert GATE.assess(Q, [DIRECT, *chunks]).sufficient == (policy == B)
        ambiguous = f"鉴于《{A}》《{B}》尚待完善，" + action
        assert not GATE.assess(Q, [DIRECT, notice(0, ambiguous)]).sufficient


def test_only_a_distinctive_topic_can_establish_an_independent_title():
    for prefix, modifier, kind in product(
        ("有关", "相关", "当前"), ("", "暂行管理"), ("办法", "规定")
    ):
        form = prefix + modifier + kind
        assert _owner(_scope(), f"现将《{form}》" + EVENT).blocks_old_date
        assert _owner(_scope(), f"现将《清河防洪{form}》" + EVENT) is EventOwner.OTHER


def test_explicit_unaffected_fields_and_basis_do_not_inherit_an_earlier_change():
    start = f"《{B}》施行日期延期至2026年9月1日。"
    for end in (
        f"依据《{A}》开展工作。",
        f"《{A}》施行日期不变。",
        f"对《{A}》不作调整。",
        f"《{A}》的施行日期不作调整。",
        f"《{A}》补贴标准调整为每人300元。",
        f"《{A}》的补贴金额调整为500元。",
        f"《{A}》申报截止时间也作调整。",
    ):
        assert GATE.assess(Q, [DIRECT, notice(0, start + end)]).sufficient, end
