"""The ending of a document said as a noun: "《A》的废止时间待定" (WP-POL, E2, E8).

After "《A》的" stands either the ending itself, with words that say which ("正式废止时间"), or
another thing of 《A》 that ends ("许可证的废止时间"). Only a noun that is known to be another
thing keeps 《A》 out of it. Anything else is not understood, and the title stays in doubt.
"""

from __future__ import annotations

import re
from bisect import bisect_left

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
# a later clause that gives a time for an ending: "撤销时间待定"
TIMED_LATER = re.compile(
    rf"[，,](?P<clause>[^，,。；;《》\n]*?)(?!到期|过期|届满|期满)"
    rf"(?:{words.ENDING.pattern})(?={_TIME.pattern})"
)
ASPECT = re.compile(
    r"\s*+的?\s*+(?:具体|相关|有关)?(?:时间|日期|时点|期限|时限|事宜|事项|程序|手续|步骤|安排)(?![^，,。；]{0,30}《)"
)
# what a document grants, orders or runs ends without the document
_THING = re.compile(
    r"(?:[证书照件金贴格同价款目权业员品备车船舶机器场所站点区段线路网费税额率卡牌号质务项岗位户籍班课费用货物料药剂房屋地库池仓柜桥港口泊]"
    r"|协议|合约|报告|资质|资料|信息|数据|试点|平台|系统|账户|账号|名单|名额|指标|标准|价格|额度|比例|优惠|优惠政策|待遇|福利|保险|担保|活动|服务|业务|工程|项目"
    r"|申报|申请|报名|申领|领取|受理|办理|审批|审核|审查|登记|备案|征收|收费|缴费|缴纳|发放|兑付|培训|招标|投标|招聘|公示|征集|征求意见|评审|验收"
    r"|许可|实施细则|配套[^，,。；的]{0,4}?(?:办法|方案|政策|规定|文件)|预案|补助|奖励|租约|渠道|机制|流程|手续|信箱|码头|证明|标识|区域|(?:减免|奖补|补贴|扶持|奖励|激励|资助)政策"
    r"|(?:限行|限制|管制|管控|防控|救助|扶持|补贴|奖励|减免|优惠|激励|资助|临时性?|过渡性?|配套)措施"
    r"|合作|检查|检测|监测|运营|经营|生产|供应|供水|供电|运输|运行|过渡|公告|义务|责任|关系|职能|职责|机构|组织|委员会|小组|单位|企业|公司|人)$"
)
# "全部条款", "现行文件": all of 《A》, although these nouns look like other things
_ITSELF = re.compile(
    r"(?:(?:全部|所有|整个|各项|主要|上述|现行|以上|有关|相关|其他|其余)\s*+)*+的?"
    r"(?:文件|文本|版本|条款|条文|内容|规定|制度|政策|措施|要求|章节)"
)
# "修改日期及正式废止时间": the ending is one of several things said of the same document
_BESIDE = re.compile(rf"(?:以及|或者|[、/／和与及或并暨])\s*+{WHICH}$")
# "核发的许可证", "第三条": what follows belongs to that and not to 《A》
_GRANTS = re.compile(
    r"\s*+[^，,。；《》的]{0,8}?(?:核发|颁发|发放|签发|设立|设置|批准|授予|授权|签订|给予|征收|收取)\s*+的"
)
_PIECE = re.compile(
    r"\s*+的?\s*+(?:除?第\s*+[一二三四五六七八九十百零〇\d]|所附|附[件表])[^，,。；《》的]*+的"
)
# "许可证发放日期及": without "的", the first noun may still be what both are said of
_HANDED_OUT = re.compile(
    rf"{_THING.pattern.removesuffix('$')}(?:的\s*+)?(?:发放|核发|颁发|签发|申领|申请|领取|办理|受理|审批|换发|补发|注销|兑付|拨付"
    r"|缴纳|收取|征收|签订|续签|使用|到期|起止)"
    rf"|(?:[证照]|合同|协议|补贴|补助)(?:变更|更换|{_CHANGE})"
)
# "许可证换发工作", "许可证到期并": a longer phrase that is about such a thing
_ABOUT_THING = re.compile(
    r"许可|[证照费贴券]|补助|奖励|合同|协议|资格|资质|名额|[车泊]位|项目|服务|业务|岗位|待遇|优惠|审批|申报|试点"
)
_OWN_TIME = re.compile(
    rf"\s*+(?P<lead>[^，,。；《》的]{{0,8}})[的之](?P<field>[^，,。；《》的]{{0,20}}?){_TIME.pattern}"
)
# "实施使三项收费被取消": a sentence of its own and no noun
_TOLD = re.compile(r"使|令|让|促|推动|导致|造成|带动|引起|将|把|被|后$|时$|对|向|已|了|是|为")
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
_SINCE = re.compile(r"\s*+(?:自|从|(?<![关对属])于)[^，,。；《》]{0,40}$")  # "账号自2023年6月1日起"
_LONGEST_NOUN = 4  # a longer one may be a sentence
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

    if _PROVISION.match(after):
        return False  # "《A》的停用规定"
    timed = _TIME.match(after) is not None
    if timed and (field := _BESIDE.search(between, max(0, len(between) - _LONGEST))):
        return _beside(between[: field.start()])
    if len(between) > _LONGEST:
        between = "的" + between[-_LONGEST:]
    if _GIVEN.fullmatch(between):
        return timed
    match = _OWN.fullmatch(between)
    if match is None:
        return False
    said = match.group("said").strip()
    if re.fullmatch(WHICH, said.removesuffix("的").rstrip()):
        return True
    return words.PARTIAL_START.match(between) is None and _may_be_itself(said, timed)


def _may_be_itself(said: str, timed: bool) -> bool:
    """Whether the noun between "《A》的" and an ending is not known to be another thing."""

    noun = said.removesuffix("的").rstrip()
    noun = _SINCE.sub("", words.TAIL_WORDS.sub("", noun, count=1))  # "许可证已"
    if _ITSELF.fullmatch(noun):
        return True
    if _THING.search(noun) or _ABOUT_THING.search(noun):
        return False
    certain = timed or said.endswith("的") or len(noun) <= _LONGEST_NOUN
    return certain or _TOLD.search(noun) is None


def _beside(text: str) -> bool:
    """Whether "《A》" + ``text`` + "及废止时间" names one thing of 《A》 and then its end. Only
    another thing that is known to be the owner of both keeps 《A》 out of it."""

    *owners, field = text[-_LONGEST:].split("的")
    if _PIECE.match(text) or _GRANTS.match(text) or _HANDED_OUT.search(field):
        return False
    nouns = [owner.strip() for owner in owners]
    return not any(_THING.search(noun) and not _ITSELF.fullmatch(noun) for noun in nouns)


def grants(after: str) -> bool:
    """ "《A》核发的": what follows is said of something that 《A》 gives."""

    return _GRANTS.match(after) is not None


def tells_a_time(after: str) -> bool:
    """ "《A》的修改日期待核实": one of its own times, and not that of a permit."""

    field = _OWN_TIME.match(after)
    if field is None or grants(after):
        return False
    return _ABOUT_THING.search(field.group("lead") + field.group("field")) is None


def another_field(clause: str, after: str) -> bool:
    """ "修改日期及" + "废止" + "时间待定": a clause of its own that names no other owner."""

    field = _BESIDE.search(clause, max(0, len(clause) - _LONGEST))
    if field is None or "《" in clause or _TIME.match(after) is None:
        return False
    return _beside("的" + clause[: field.start()])


_UNIT = rf"{words.PARTS}\s*+"
PARTS = re.compile(rf"\s*+的?\s*+{_UNIT}(?:[、和与及]\s*+{_UNIT})*+")
_LINE_PARTS = re.compile(PARTS.pattern.replace(r"\s", r"[^\S\n]"))  # an item of a list
# "中关于补贴的规定", "的有关条款"
_PROVISIONS = re.compile(
    rf"\s*+的?\s*+(?:中|部分|个别|有关|相关|下列|以下|{words.PIECES})"
    r"[^，,。；《》]{0,40}?(?:规定|条款|条文|内容)\s*+"
)
_NEXT = rf"(?:以及|[、和与及])\s*+《[^《》]*+》(?:{PARTS.pattern}|\s*+)"
_NEXT_LISTED = re.compile(_NEXT)
_FIRST_LISTED = re.compile(rf"(?P<part>{PARTS.pattern}){_NEXT}")
_FORMER = r"(?:(?:原(?:来的)?|旧)\s*+)?"
_LISTED = re.compile(
    rf"{_FORMER}《[^《》]*+》[^，,。；;：:！!？?《》\n]{{0,60}}?(?:以及|及其|连同|[、和与及暨])\s*+(?={_FORMER}《)"
)
_LONGEST_LIST = 2000
_NOT_ALL = re.compile(
    rf"(?!{words.GROUP}|的?(?:全文|全部|整体|正文及附件)|[^\n]*?(?:\d{{4}}|号)"
    r"|\S*(?:[局厅部委署院府会处]|印发|发布|公布|制定|颁布)(?:\s|$))\S*[一-龥A-Za-z]"
)


def names_part(text: str) -> bool:
    """Whether "《A》" + ``text`` is a part of 《A》 and not something that a part gives."""

    return (PARTS.fullmatch(text) or _PROVISIONS.fullmatch(text)) is not None


def end_of_part(text: str, position: int) -> int:
    """The end of "的第三条" at ``position``, or ``position`` itself."""

    part = _LINE_PARTS.match(text, position)
    return position + len(part.group(0).rstrip()) if part else position


def unread_part(rest: str) -> bool:
    """Whether the words right after a listed title name less than the whole document:
    "1.《A》的收费标准". A number, a date or a body in a column of its own does not."""

    return _NOT_ALL.match(rest) is not None


def listed_after(text: str, first: int) -> set[int]:
    """The titles joined to the one at ``first``: "《A》的第五条和《B》、《C》"."""

    found: set[int] = set()
    while listed := _LISTED.match(text, first):
        first = listed.end()
        found.add(first)
    return found


class ListsAfter:
    """ "的第三条和《B》予以撤销" without the documents that stand after a title.

    The titles of one list share the rest of it, which is read once and not once for each
    of them (G6). How the list goes on from a place does not depend on where it began.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        self._stop = -1
        self._ends: list[int] = []  # where the list may end, and the next title after it
        self._marks: list[int] = []

    def without(self, start: int, stop: int) -> str:
        """``text[start:stop]``, which begins behind a title, without the rest of its list."""

        limit = min(stop, start + _LONGEST_LIST)
        listed = _FIRST_LISTED.match(self._text, start, limit)
        if listed is None:
            return self._text[start:stop]
        return listed.group("part") + self._text[self._end(listed.end(), limit, stop) : stop]

    def _end(self, position: int, limit: int, stop: int) -> int:
        index = bisect_left(self._ends, position)
        known = index < len(self._ends) and self._ends[index] == position
        if stop != self._stop or not known:
            self._follow(position, stop)
        # up to a title in sight of the limit, the limit changes nothing
        seen = bisect_left(self._marks, limit)
        end = max(position, self._ends[seen - 1]) if seen else position
        while following := _NEXT_LISTED.match(self._text, end, limit):
            end = following.end()
        return end

    def _follow(self, position: int, stop: int) -> None:
        self._stop, self._ends, self._marks = stop, [], []
        following: re.Match[str] | None
        while True:
            mark = self._text.find("《", position, stop)
            self._ends.append(position)
            self._marks.append(mark if mark >= 0 else stop)
            following = _NEXT_LISTED.match(self._text, position, stop)
            if following is None:
                return
            position = following.end()


def part_after(after: str) -> str:
    """What stands between a title and the end of the object: "的第三条" + "的决定"."""

    said = after.split("《", 1)[0]
    if act := words.ACT_NOUN.search(said):
        said = said[: act.start()]
    return re.sub(r"(?:以及|[、和与及])\s*+$", "", said)


def before_the_act(between: str) -> str:
    """ "的第三条自2022年6月1日起予以" without the words that belong to the act."""

    kept, last = between[:-_LONGEST], between[-_LONGEST:]
    said = words.TAIL_WORDS.sub("", last, count=1).rstrip()
    return kept + words.TAIL_WORDS.sub("", _SINCE.sub("", said), count=1)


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
