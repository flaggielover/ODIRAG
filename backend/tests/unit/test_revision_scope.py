"""An unresolved revision vetoes old facts without creating a replacement."""

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

TITLE = "甲市老旧渔船更新补助办法"
NAME = f"《{TITLE}》"
REVISION = f"关于修改{NAME}的决定"
AMOUNT = "每艘补助标准是多少"
DEADLINE = "申请什么时候截止"
SOURCE = "第三条 每艘补助标准为5万元。第五条 申请截止日期为2024年3月31日。"
ORIGINAL = RetrievalHit("a", "a", SOURCE, TITLE, "", 1.0)


def notice(content, title="通知", **metadata):
    return RetrievalHit("b", "b", content, title, "", 1.0, metadata=metadata)


def check(changes, amount, deadline):
    for suffix, expected in [(AMOUNT, amount), (DEADLINE, deadline)]:
        assert revised_fact(TITLE + suffix, [ORIGINAL], changes) is expected, suffix


@pytest.mark.parametrize(
    "body",
    [
        "补助标准不再执行5万元，改按每艘8万元执行。",
        "原定每艘5万元的补助标准，经研究，自2024年4月1日起，提高至8万元。",
        "原定每艘5万元的补助标准，自2024年4月1日起提高至8万元。",
        "每艘补助标准上浮60%。",
        "补助标准翻一番。",
        "每艘补助标准以附表为准。",
        "每艘补助标准实行动态核定。",
        "每艘补助标准改按吨位计算。",
        "印发以来，造船成本上涨。经研究，每艘补助标准调整为8万元。",
        "有关问题通知如下：一、补助标准。每艘补助8万元。",
    ],
)
def test_scope_covers_unresolved_amount(body):
    check([notice("各县：" + NAME + body)], True, False)


@pytest.mark.parametrize(
    "body",
    [
        "申请截止日期推后三个月。",
        "自2024年2月1日起停止受理申请。",
        "受理申请工作提前至2024年2月29日结束。",
        "第五条的“3月31日”改为“9月30日”。",
        "申请不再设截止日期，全年受理。",
        "申请截止日以附件为准。",
        "申请时间另见官网。",
    ],
)
def test_scope_covers_unresolved_deadline(body):
    check([notice(NAME + body)], False, True)


@pytest.mark.parametrize(
    "body,money,time",
    [
        ("取消" + NAME + "每艘5万元的补助。", True, False),
        ("未在2024年3月31日前申请" + NAME + "补助的，可在2024年9月30日前补报。", False, True),
        (NAME + "关于申请截止日期的说明：截止日期不变。", False, False),
        (NAME + "申请材料下载时间延长至9月30日。", False, False),
        (NAME + "申请开始时间调整至2024年2月1日。", False, False),
        (NAME + "某项工作发生变化。另据《其他办法》每艘补助标准上浮50%。", False, False),
        (NAME + "补助标准上浮60%的消息系误传。", False, False),
        ("经讨论，不取消" + NAME + "每艘5万元的补助。", False, False),
        ("建议取消" + NAME + "每艘5万元的补助。", False, False),
        (NAME + "每户补助标准上浮60%。", False, False),
        (NAME + "每艘补助按现行标准5万元执行。", False, False),
        (NAME + "申报截止时间不作调整，仍为2024年3月31日。", False, False),
        (NAME + "第五条的“2月29日”改为“9月30日”。", False, False),
        (NAME + "第三条的“3月31日”改为“9月30日”。", False, False),
        (NAME + "关于补助标准的政策宣传工作。", False, False),
        (NAME + "补助标准政策培训定于2024年5月举行。", False, False),
        (NAME + "每艘补助标准，拟按吨位计算。", False, False),
    ],
)
def test_controls_and_subject_boundaries(body, money, time):
    check([notice(body)], money, time)


@pytest.mark.parametrize(
    "body,amount,deadline",
    [
        ("删去第三条。", True, False),
        ("删除第五条。", False, True),
        ("删去第九条。", False, False),
        ("第三条修改内容详见附件。", True, False),
        ("第五条修改后见附件。", False, True),
        ("将第三条中的‘5万元’修改为‘8万元’。", True, False),
        ("将第三条中的‘5万元’修改为‘50000元’。", False, False),
        ("第三条培训经费调整为5万元。", False, False),
        ("第三条每人补助标准调整为8万元。", False, False),
        ("本次建议调整为8万元。", False, False),
        ("第三条每艘补助标准仍按5万元执行。", False, False),
        ("详见附件。", True, True),
        ("二、本决定自2024年3月1日起执行。", True, True),
    ],
)
def test_article_ownership_and_unknown_revision_scope(body, amount, deadline):
    check([notice(body, REVISION)], amount, deadline)


@pytest.mark.parametrize("first", [True, False])
def test_missing_revision_clause_and_contiguous_recovery(first):
    ending = notice("二、本决定自2024年3月1日起执行。", REVISION, chunk_index=1)
    change = notice("一、将第三条中的‘5万元’修改为‘8万元’。", REVISION, chunk_index=0)
    check([ending], True, True)
    check([change, ending] if first else [ending, change], True, False)
    check([change], True, False)
    check([notice(ending.content, f"关于延长{NAME}申请期限的通知", chunk_index=2)], False, True)
    check([notice(ending.content, f"关于调整{NAME}补助标准的通知", chunk_index=2)], True, False)
    check([notice(ending.content, f"关于调整{NAME}申报条件的通知", chunk_index=2)], False, False)
    check([notice(ending.content, REVISION, attachment_id=1)], False, False)
    check([notice(ending.content, REVISION + "（征求意见稿）")], False, False)


@pytest.mark.parametrize(
    "label",
    [
        TITLE + "（试行）",
        TITLE + "（2023年修订）",
        f"关于印发{NAME}的通知",
        f"甲市人民政府关于印发{NAME}的通知",
        f"{TITLE}（甲农规〔2023〕5号）",
    ],
)
def test_display_variants_cannot_hide_timing_changes(label):
    fact = RetrievalHit("a", "a", "第十条 本办法自2024年1月1日起执行。", label, "", 1.0)
    for suffix in ("什么时候开始适用", "现在开始执行了吗"):
        for subject in (TITLE, TITLE[2:]):
            q = subject + suffix
            assert revised_fact(q, [fact], [notice(NAME + "延期至2024年7月1日起执行。")])
            assert not revised_fact(
                q, [fact], [notice("《乙市老旧渔船更新补助办法》延期至2024年7月1日起执行。")]
            )


@pytest.mark.parametrize(
    "body,amount,deadline",
    [
        ("逾期申报的，每艘补助扣减1万元。", False, False),
        ("逾期申报的，每艘补助扣减1万元。每艘补助标准调整为8万元。", True, False),
        ("每艘补助扣减1万元。", True, False),
        ("每艘补助标准，详见另表。", True, False),
        ("申请截止时间，详见另表。", False, True),
        ("每艘补助标准，按实际吨位重新核定。", True, False),
        ("每艘补助标准，改按每艘8万元执行。", True, False),
        ("每艘补助标准，按原标准执行。", False, False),
        ("每艘补助标准，继续按每艘5万元执行。", False, False),
        ("每艘补助标准，继续按每艘8万元执行。", True, False),
        ("每艘补助标准，维持不变。", False, False),
        ("申请截止日期，继续按2024年3月31日执行。", False, False),
        ("申请截止日期，继续按2024年4月30日执行。", False, True),
        ("申请截止日期，暂不调整。", False, False),
        ("申请截止日期，第一批申请材料下载时间另见官网。", False, False),
        ("执行日期另行公布。", False, False),
    ],
)
def test_field_scope_ends_before_an_independent_subject(body, amount, deadline):
    check([notice(NAME + body)], amount, deadline)


@pytest.mark.parametrize(
    "body",
    [
        "每艘补助标准，按培训经费8万元另行核算。",
        "申请截止日期，按照培训安排至2024年9月30日结束。",
        "每艘补助标准，按照《乙市办法》规定另行核算。",
        "每艘补助标准，继续按每户8万元执行。",
        "每艘补助标准，按规定发放培训补助8万元。",
    ],
)
def test_inheritance_does_not_cross_subjects(body):
    check([notice(NAME + body)], False, False)


@pytest.mark.parametrize(
    "label",
    [
        TITLE + "（试行）",
        f"关于印发{NAME}的通知",
        f"甲市人民政府关于印发{NAME}的通知",
        f"{NAME}（试行）",
    ],
)
@pytest.mark.parametrize(
    "reference",
    [
        NAME + "申请截止日期调整至2024年9月30日。",
        "《乙市老旧渔船更新补助办法》延期至2024年7月1日起执行。",
    ],
)
def test_shorter_timing_alias_requires_a_bound_event(label, reference):
    fact = RetrievalHit("a", "a", "第十条 本办法自2024年1月1日起执行。", label, "", 1.0)
    for suffix in ("什么时候开始适用", "现在开始执行了吗"):
        for subject in (TITLE, TITLE[2:]):
            assert not revised_fact(
                subject + suffix, [fact], [notice(reference, "关于调整实施时间的通知")]
            )


@pytest.mark.parametrize(
    "body,money,time",
    [
        ("每艘发放标准已重新核定。", True, False),
        ("每艘补贴按原数额的1.6倍发放。", True, False),
        ("每艘补助标准按原标准的八成执行。", True, False),
        ("每艘补助标准按原标准增加一成。", True, False),
        ("每艘补贴按原标准上浮50%。", True, False),
        ("每艘补助标准按原标准执行。", False, False),
        ("每艘补助标准照旧。", False, False),
        ("每艘补助标准维持现状。", False, False),
        ("每艘补助标准不作改变。", False, False),
        ("按照现行补助标准执行。", False, False),
        ("每艘补助标准仍按原数额发放。", False, False),
        ("每艘补助标准仍按现行规定执行。", False, False),
        ("每艘补助标准沿用原标准。", False, False),
        ("每艘补助标准照旧，培训经费改为8万元。", False, False),
        ("申请期限仍按现行规定执行。", False, False),
        ("申请截止时间照旧。", False, False),
        ("申请截止日期维持原安排。", False, False),
        ("本轮申请受理至三月十五日。", False, True),
        ("自即日起暂停受理申报。", False, True),
        ("本年度不再受理申请。", False, True),
        ("申请受理截止日期以官网为准。", False, True),
        ("每艘补助标准照旧，现调整为8万元。", True, False),
        ("申请截止时间照旧，现延至2024年9月30日。", False, True),
        ("每艘补助标准照旧，另每户补助8万元。", False, False),
        ("申请延长至2024年9月30日的申请未获批准。", False, False),
    ],
)
def test_unchanged_requires_a_complete_predicate(body, money, time):
    check([notice(NAME + body)], money, time)


@pytest.mark.parametrize(
    "body",
    [
        "每艘补助均已拨付完成。",
        "每艘补助由乡镇核验发放。",
        "每艘补贴汇入船主账户。",
        "每艘补助均采用转账发放。",
        "每艘补助需单独登记。",
        "每艘补助发放情况可查询。",
        "每艘补助按原规定执行。",
        "每艘补助标准维持原有水平。",
        "每艘补助仍按原金额发放。",
        "每艘补助已发放到位。",
        "每艘补贴公示完毕。",
        "每艘补助领取需现场核验。",
        "申请截止日期维持原有安排。",
        "申请截止日期维持原有期限。",
    ],
)
def test_unit_and_disbursement_are_not_value_changes(body):
    check([notice(NAME + body)], False, False)


@pytest.mark.parametrize(
    "body",
    [
        "每艘补助按原金额的三分之二发放。",
        "每艘补助按原有标准的两倍核算。",
        "每艘补贴减半发放。",
        "每艘补贴下浮一成。",
        "每艘补贴按九折发放。",
        "每艘补贴按原比例的75％拨付。",
    ],
)
def test_relative_rate_can_replace_a_value_without_naming_currency(body):
    check([notice(NAME + body)], True, False)
