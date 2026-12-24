"""The ending of a document said as a noun: "《A》的废止时间待定" (WP-POL, E2, E8).

After "《A》的" stands either the ending itself, with words that say which ("正式废止时间"), or
another thing of 《A》 that ends ("许可证的废止时间"). Only a noun that is known to be another
thing keeps 《A》 out of it. Anything else is not understood, and the title stays in doubt.
"""

from __future__ import annotations

import re

from app.policy_intelligence.fact_extraction import repeal_words as words
from app.policy_intelligence.fact_extraction.patterns import written_day

# "正式", "修订和": they say more about the ending and name nothing that ends
_CHANGE = (
    r"(?:修订|修改|修正|调整|完善|更新|清理|评估|施行|实施|执行|生效|启用|印发|发布|公布"
    r"|延期|延长|延续|合并|整合|替代|废止|失效|终止|停止|撤销|取消)"
)
_WHICH = (
    r"(?:最终|最后|全面|具体|彻底|提前|实际|预计|预期|后续|下一步|分批|分步|逐步|相关|有关|法定|依法"
    rf"|{_CHANGE}\s*+(?:以及|或者|[、和与及或并暨])\s*+)"
)
WHICH = rf"(?>(?:{words.WORDS}(?:{_WHICH}\s*+)++)*+{words.WORDS})"
_BARE = re.compile(rf"\s*+(?:{words.LABEL}\s*+)?{WHICH}")
# what may stand before "现予废止" without being what it ends: "经市政府同意", "为统一标准"
_CIRCUMSTANCES = re.compile(
    rf"(?:\s*+(?:{words.LABEL}\s*+)?(?:{WHICH}|(?:经|为|鉴于|由于|因|根据|按照?|依照?|依据|自|从|于|待)[^，,：:《》]*+)[，,：:])*+\s*+"
)
_WHOLE = r"(?:全文|整体|全部|全篇|文件|文本|本身|自身)"
_OWN = re.compile(
    rf"(?:\s*+{words.GROUP})?\s*+{_WHOLE}?\s*+(?:所?(?:作出?|做出?|进行|提出|宣布))?[的之]\s*+(?P<said>[^，,。；《》]*+)"
)
# "《A》规定的废止时间": the time 《A》 gives, for itself or for something else
_GIVEN = re.compile(r"\s*+所?(?:规定|载明|明确|确定|列明|设定|约定)的\s*+")
_TIME = re.compile(r"\s*+的?\s*+(?:具体)?(?:时间|日期|时点|期限|时限)")
ASPECT = re.compile(
    r"\s*+的?\s*+(?:具体|相关|有关)?(?:时间|日期|时点|期限|时限|事宜|事项|程序|手续|步骤|安排)(?![^，,。；]{0,30}《)"
)
# what a document grants, orders or runs ends without the document
_THING = re.compile(
    r"(?:[证书照件金贴格同价款目权业员品备车船舶机器场所站点区段线路网费税额率卡牌号质务项岗位户籍班课费用货物料药剂房屋地库池仓柜桥港口泊]"
    r"|协议|合约|报告|资质|资料|信息|数据|试点|平台|系统|账户|账号|名单|名额|指标|标准|价格|额度|比例|优惠|优惠政策|待遇|福利|保险|担保|活动|服务|业务|工程|项目"
    r"|申报|申请|报名|申领|领取|受理|办理|审批|审核|审查|登记|备案|征收|收费|缴费|缴纳|发放|兑付|培训|招标|投标|招聘|公示|征集|征求意见|评审|验收"
    r"|合作|检查|检测|监测|运营|经营|生产|供应|供水|供电|运输|运行|过渡|公告|义务|责任|关系|职能|职责|机构|组织|委员会|小组|单位|企业|公司|人)$"
)
# "废止《A》的许可证": what ends is named after the title as well
_THING_AFTER = re.compile(rf"\s*+的\s*+[^，,。；《》]{{0,8}}?{_THING.pattern.removesuffix('$')}")
_ACT_AFTER = re.compile(
    r"\s*+的\s*+(?:事[项宜]|基础|前提|条件|影响|过程|流程|进程|进展|问题|消息|文件|结果|后果|同时|背景|情况|目的|必要性"
    r"|可行性|依据|根据|请求|申请|材料|风险|说明|意义|效果|争议|期间|当[日天]|之[日前后]|那)"
)
# "予以废止、修改": which of several documents each verb is for is not read
OTHER_VERB = re.compile(
    r"\s*+(?:以及|或者|[、和与及或并暨])\s*+(?:予以)?(?:修[订改正]|保留|继续|调整|延期|延长|延续|合并|整合|完善|重新|更新)"
)
_PROVISION = re.compile(r"\s*+的?\s*+(?:条款|条文|规定|情形)")
_LONGEST_NOUN = 4
# such a phrase is short. A clause is read again for each of its predicates, and a longer one
# would take time that grows with the square of its length
_LONGEST = 80

# "废止时间为2023年6月1日": a date that is given as the date of the ending
DATED = re.compile(
    rf"\s*+(?:的\s*+)?(?:正式|具体|最终)?(?:时间|日期|时点)\s*+(?:确定为|定为|定于|为|是|即|[：:])\s*+{written_day('r')}\s*+"
    r"(?=$|[，,。；;\n])(?![^。；;\n]{0,60}?(?:待|未|暂|另行|推迟|延|调整|变更|除外))"
)


def without_subject(clause: str) -> bool:
    """Whether the words before an ending name nothing that ends: "具体", "修订和"."""

    return len(clause) <= _LONGEST and _BARE.fullmatch(clause) is not None


def only_circumstances(opening: str) -> bool:
    return len(opening) <= _LONGEST and _CIRCUMSTANCES.fullmatch(opening) is not None


def own_ending(between: str, after: str) -> bool:
    """Whether "《A》" + ``between`` + an ending + ``after`` may speak of the end of 《A》."""

    if len(between) > _LONGEST or _PROVISION.match(after):
        return False  # "《A》的停用规定"
    if _GIVEN.fullmatch(between):
        return _TIME.match(after) is not None
    match = _OWN.fullmatch(between)
    if match is None:
        return False
    said = match.group("said").strip()
    said = said.removesuffix("的").rstrip()
    if re.fullmatch(WHICH, said):
        return True
    if words.PARTIAL_START.match(between):
        return False
    noun = words.TAIL_WORDS.sub("", said, count=1)  # "许可证已"
    return len(noun) <= _LONGEST_NOUN and _THING.search(noun) is None


def act_on(after: str) -> bool:
    """Whether "废止《A》" + ``after`` speaks of the act: "废止《A》的基础上". Only a noun that is
    known to be another thing says that it is not 《A》 that ends."""

    after = after[:_LONGEST]
    if _ACT_AFTER.match(after):
        return True
    return re.match(r"\s*+的", after) is not None and _THING_AFTER.match(after) is None


def dated_ending(between: str) -> bool:
    """Whether nothing in ``between`` makes a date given for the ending less than certain."""

    match = _OWN.fullmatch(between)
    said = match.group("said") if match else ""
    return (
        match is not None
        and re.fullmatch(r"(?:(?:正式|最终|全面|全文|整体)\s*+)?", said) is not None
    )
