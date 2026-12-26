"""A later notice may qualify an old assertion without stating a replacement."""

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

T = "丰岭县蔬菜大棚改造补助办法"
A = "《" + T + "》"
ORIGINAL = RetrievalHit("c", "o", "每亩补助标准为2000元。申请截止日期为2024年4月30日。", T, "", 1.0)
FIELDS = ["每亩补助标准是多少", "申请什么时候截止"]


@pytest.mark.parametrize(
    "notice,changed",
    [
        ("X申请截止日期延长的说法不属实。每亩补助标准调整为1800元。", 0),
        ("X每亩补助标准调整为1500元的说法不属实。\n\n经研究，每亩补助标准调整为1800元。", 0),
        ("X每亩补助标准调整为1500元的说法不属实，应为1800元。", 0),
        ("X中每亩2000元的标准偏高，现降为1500元。", 0),
        ("自2024年5月起，X按每亩1500元发放。", 0),
        ("X不再按每亩2000元补助。", 0),
        ("关于X：补助标准，每亩1500元。", 0),
        ("因财力紧张，暂停发放X规定的补助。", 0),
        ("X申请时间再延长一个月。", 1),
        ("X申请提前到2024年3月31日结束。", 1),
        ("X补助资金已用完，即日起不再接受申请。", 1),
        ("X的申请窗口延长到5月底。", 1),
        ("逾期未申请X补助的，5月31日前仍可补交。", 1),
        ("X宣讲会报名截止日期延长至2024年9月30日。", None),
        ("X补助标准没有变化。", None),
        ("X每亩补助标准调整为1500元的说法不属实，应为2000元。", None),
        ("X按每亩2000元发放。", None),
        ("X申请时间没有变化。", None),
        ("X每亩补助标准调整为1500元的说法不属实。《河屿市管理办法》每亩补助标准为800元。", None),
        ("X申请截止日期延长的说法不属实。申请截止日期改为2024年9月1日。", 1),
        ("X每亩补助标准调整为1500元的说法不属实。申请截止日期改为2024年9月1日。", 1),
        ("X申请截止日期调整为2024年8月1日的说法不实，应为2024年9月1日。", 1),
    ],
)
@pytest.mark.parametrize("reverse", [True, False])
def test_notice_qualification(notice, changed, reverse):
    item = RetrievalHit("b", "n", notice.replace("X", A), "情况说明", "", 1.0)
    context = [item, ORIGINAL] if reverse else [ORIGINAL, item]
    for i, field in enumerate(FIELDS):
        assert revised_fact(A + field + "？", [ORIGINAL], context) is (i == changed), (
            notice,
            field,
        )
