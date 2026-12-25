from __future__ import annotations

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

TITLE = "甲市老旧渔船更新补助办法"
AMOUNT = "每艘补助标准由5万元调整为8万元"
DEADLINE = "申请截止日期延长至2024年9月30日"


@pytest.mark.parametrize(
    ("suffix", "body", "veto"),
    [
        ("每艘补助金额是多少", f"《{TITLE}》{AMOUNT}", True),
        ("每艘补助标准是多少", f"现将{TITLE}的{AMOUNT}", True),
        ("申请截止日期是哪天", f"《{TITLE}》{DEADLINE}", True),
        ("申请截止日期是哪天", f"《{TITLE}》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》{DEADLINE}", False),
        ("每艘补助金额是多少", f"《乙市办法》{AMOUNT}", False),
        ("每艘补助金额是多少", f"依据《{TITLE}》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》规定《乙市办法》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》每艘补助标准未调整为8万元", False),
        ("每艘补助金额是多少", f"《{TITLE}》{AMOUNT}，其他要求不变", True),
        ("从什么时候开始适用", f"《{TITLE}》延期至2024年7月1日起执行。", True),
        ("申请什么时候开始", f"《{TITLE}》延期至2024年7月1日起执行。", False),
        ("哪天启用", "《乙市办法》延期至2024年7月1日起执行。", False),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_require_direct_change_of_requested_fact(suffix, body, veto, reverse):
    fact = RetrievalHit("c", "d", "本办法自2024年1月1日起执行。", TITLE, "", 1.0)
    change = RetrievalHit("n", "u", body, "调整通知", "", 1.0)
    query = f"《{TITLE}》{suffix}？"
    assert not revised_fact(query, [fact], [fact])
    assert revised_fact(query, [fact], [change, fact] if reverse else [fact, change]) is veto
