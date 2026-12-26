"""Replay changed or unresolved fields through indexing, retrieval and chat."""

import pytest

from tests.integration import test_revised_notice as regression

NAME = f"《{regression.TITLE}》"
DECISION = f"关于修改{NAME}的决定"
STANDARD = "5万元"
END = "2024年3月31日"


@pytest.mark.parametrize(
    "title,content,old,changed",
    [
        ("调整公告", NAME + "补助标准不再执行5万元，改按每艘8万元执行。", STANDARD, True),
        (
            "调整公告",
            NAME + "原定每艘5万元的补助标准，经研究，自2024年4月1日起，提高至8万元。",
            STANDARD,
            True,
        ),
        ("调整公告", NAME + "每艘补助标准上浮60%。", STANDARD, True),
        ("调整公告", NAME + "补助标准翻一番。", STANDARD, True),
        ("调整公告", "取消" + NAME + "每艘5万元的补助。", STANDARD, True),
        (DECISION, "删去第三条。", STANDARD, True),
        (
            "调整公告",
            "各县：" + NAME + "印发以来，造船成本上涨。经研究，每艘补助标准调整为8万元。",
            STANDARD,
            True,
        ),
        ("调整公告", NAME + "有关问题通知如下：一、补助标准。每艘补助8万元。", STANDARD, True),
        ("调整公告", NAME + "申请截止日期推后三个月。", END, True),
        ("调整公告", NAME + "自2024年2月1日起停止受理申请。", END, True),
        ("调整公告", NAME + "受理申请工作提前至2024年2月29日结束。", END, True),
        ("调整公告", NAME + "第五条的“3月31日”改为“9月30日”。", END, True),
        ("调整公告", NAME + "申请不再设截止日期，全年受理。", END, True),
        (
            "调整公告",
            "未在2024年3月31日前申请" + NAME + "补助的，可在2024年9月30日前补报。",
            END,
            True,
        ),
        (
            DECISION,
            "一、将第三条中的‘5万元’修改为‘8万元’。\n\n二、本决定自2024年3月1日起执行。",
            STANDARD,
            True,
        ),
        (DECISION, "二、本决定自2024年3月1日起执行。", STANDARD, True),
        (DECISION, "二、本决定自2024年3月1日起执行。", END, True),
        (DECISION, "删去第五条。", STANDARD, False),
        (DECISION, "第三条补助标准仍为5万元。", STANDARD, False),
        ("调整公告", NAME + "补助标准上浮60%的消息系误传。", STANDARD, False),
        ("调整公告", NAME + "每艘补助标准上浮60%。", END, False),
        ("调整公告", NAME + "申请截止日期推后三个月。", STANDARD, False),
    ],
)
async def test_amendment_replay(app, client, auth_headers, title, content, old, changed):
    await regression.test_multi_field_amendments(
        app, client, auth_headers, title, content, old, changed
    )
