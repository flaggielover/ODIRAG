"""Non-distinctive terms and claim fields shared by the evidence checks."""

import re

GENERIC_TERMS = {
    "什么",
    "怎么",
    "如何",
    "是否",
    "可以",
    "需要",
    "相关",
    "有关",
    "当前",
    "问题",
    "情况",
    "说明",
    "介绍",
    "措施",
}

MONEY_FIELDS = ("金额", "罚款", "补助资金", "资金额度")
PERCENT_FIELDS = ("比例", "百分比", "占比", "%", "％")
CONTACT_FIELDS = ("联系人", "联系电话", "联系方式", "邮箱")

MONEY_EVIDENCE = re.compile(r"\d+(?:\.\d+)?(?:万元|亿元|元)")

PERCENT_EVIDENCE = re.compile(r"\d+(?:\.\d+)?(?:%|％)")
