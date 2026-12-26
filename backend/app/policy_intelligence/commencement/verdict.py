"""What a clause or a sentence says of the change that was stated before it.

《A》的施行日期调整为D。该提案已撤回。 The second sentence decides whether the first one is a
decision. It is read in two steps: is it about the change at all, or about another matter,
and does it say that the change was made, that it was not, or something that is not clear.
The same reading serves a clause of the sentence itself and the sentences behind it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from app.policy_intelligence.commencement import wording as w


class Verdict(Enum):
    MADE = "made"
    NOT_MADE = "not_made"
    UNCLEAR = "unclear"


# --- what it is about --------------------------------------------------------------- #
_REPORT = r"说法|新闻|帖子|消息|信息|传言|报道|表述|言论|传闻|谣言|信件|截图"
# what can only be asked for: 该动议列入下次议程 says that nothing is decided yet
_ASKED = (
    r"观点|看法|见解|意向|议题|提案|提议|建议|动议|议案|设想|想法|打算|构想|思路|请示|申请|请求|主张|倡议"
    r"|草案|稿"
)
_PROPOSAL = rf"{_ASKED}|意见|计划|方案"
_CHANGE = r"调整|变更|更改|改动|变动|改期|延期|推迟|延后|延迟|顺延|缓期|提前|暂缓"
_DECISION = r"决定|决议|通知|公告|批复|结论"
_WRITTEN = r"文字|文本|写法|语句|段落|内容"
_CONTENT = (
    rf"{_WRITTEN}|主意|议(?![会员事程])|安排|事项|情况|事宜|举措|措施|问题|结果|做法|一事|回事"
    r"|事(?!故|先|后|前|实)"
)
_DAY = r"施行日期|实施日期|生效日期|日期|时间"
_NOUN = rf"{_PROPOSAL}|{_REPORT}|{_CHANGE}|{_DECISION}|{_CONTENT}|{_DAY}"
# 该提案, 上述意见, 以上, 对此; not 该县, 此前, 因此
_REFERS = re.compile(
    rf"(?:(?:以上|上述|前述|前文|上列|上面)(?:所?(?:[述列称]|说(?!法)))?|(?:相关|有关)(?={_REPORT})|(?<![应本])该|这|(?<![因据为如从由除])此(?![前后外次时刻类间处])|(?<!基)本(?:件|文件|材料|页|段|帖|信息|条(?=[为系是])|(?=提案|提议|建议|方案|动议|议案|稿)))"
    r"一?(?:[二两三几]?(?:项(?!目)|[个种条份次点些段句篇则页张]))?(?:关于)?(?:的)?"
    rf"(?P<noun>(?:{_CHANGE}|修改|修订)?(?:的)?(?:{_NOUN}))?"
)
_ALL = re.compile(r"以上|上述|前述|上列|均|都|一并")
# what an answer of a body to a proposal is made of, besides the names of the bodies
_NEUTRAL = re.compile(
    rf"{_NOUN}|{w.TAKE}|目前|现阶段|暂时|截至|截止|目下|迄今|至今|最终|最后|正式|实际|仅仅|但是?|然而|不过|因而|因此"
    r"|经(?:核实|查|了解|确认|复核)|据(?:了解|悉|查)|会上|会后|日前|近日|随后|之后|后来|昨日|今日|当日|当天|本次|此次|该次"
    r"|提案人|提出人|认为|条件|具备|成熟|时机|理由|答复|回复|提议人|申请人|发起人|起草人|有关(?:方面|部门|单位)|相关(?:方面|部门|单位)|上级|主管部门|双方|各方|多数|部分|代表|委员|与会(?:人员|代表)?|领导|班子|党组|政府|人大|常委|常务|全体|专题|办公|全会|会议"
    r"|表决|投票|讨论|审议|程序|阶段|过程|环节|状态|文件|版本|新的?|具体|有关|相关|各项|全部|整个|所[有述]|一致"
    r"|[，的了之其已尚仍还正在就对将把被由经给予以于为是系属处中并且也均都现而又再曾可能该此这些个项一种]"
)
_OTHER_CONTENT = 1  # characters left over that still may belong to the change


def _left_over(text: str) -> str:
    """What remains of a phrase without the words any sentence on a decision may have."""

    rest = _NEUTRAL.sub(" ", text)
    return "".join(part for part in rest.split() if not w.names_bodies(part))


# --- what it says -------------------------------------------------------------------- #
_OUTCOME = (
    r"批准|获批|批复同意|同意|通过|采纳|采用|形成|作出|做出|达成|决定|定论|决议|确定|敲定|生效|成立|核准|认可|支持"
    r"|定稿|定案|审定|付诸|被?接受|被?接纳|拍板|定$|(?<!解)决$|过半|赞成|实现|成行|落地|办成|做成|授权|写进|列入|纳入|吸收|吸纳|证实|结论|定论|下文|签发|印发|发布|公布|下发|出台|表决|定下"
)
_NOT = re.compile(
    r"未(?!来)|没有?|尚无|并无|无(?!误|须|需|关|异议)|不(?!变|再|受|得|能|便|足|日)"
    r"|并非|不是|绝非|而非|不算|不代表|不作为|不构成|不视为|不等于|不具有?备?"
)
_NO_OUTCOME = re.compile(
    r"(?:未(?!来)|没有?|尚无|并无|无(?!误|须|需|关|异议)|不(?!变|再|受|得|能|便|足|日))"
    rf"(?:(?!的事项|的内容)[^，]){{0,10}}?(?:{_OUTCOME})"
    r"|并非|不是|绝非|而非|不算|不代表|不作为|不构成|不视为|不等于|不具有?备?"
)
# 该方案未实施: only of what is named, as 近期不会施行 is said of the policy
_NOT_DONE = re.compile(r"(?:未|没有|不予|不再|暂不|不会)[^，]{0,6}?(?:实施|施行|执行|落实|推进)")
# 时间待定, 待上级文件出台后再定: the change stands, and its day is what is open
_OPEN_DAY = re.compile(
    rf"(?:{_DAY})|[待等](?![^，]*再(?:议|研|讨|审|论|行研究))[^，]*?(?:后|再|定(?!稿|案)|明确|通知|公布|公告)|(?:另行|再行)"
)
_ITS_DAY = re.compile(rf"(?:新的?|具体的?|该|调整后的?|变更后的?|最终的?)*(?:{_DAY})")
# 维持原来的安排, 按原定日期施行
_AS_BEFORE = re.compile(
    rf"(?:维持|保持|恢复|沿用|坚持|回到|退回|[按依](?:照)?)[^，]{{0,4}}?原(?:来|定|有|先|计划)?的?(?:{_DAY}|安排|计划|方案|决定)"
)
_FIRST_DAY = re.compile(rf"(?:原|过去|旧|此?前|先前)[^，]{{0,8}}(?:{_DAY})")
_UNDONE = re.compile(
    r"撤回|撤销|撤下|否决|否定|驳回|退回|退件|否认|抵触|搁置|作罢|取消|终止|放弃|落选|作废|中止|收回|婉拒|拒绝|反对|废止|失效|无效"
    r"|流产|夭折|不了了之|(?:此事|事项|议|案|求)[^，]{0,4}暂缓$|缓议|落空|告吹|叫停|推翻|暂停|停止推进|不再(?:推进|考虑|研究|执行|实施|提)|删除|打消"
)
_FALSE = re.compile(
    r"误传|误报|误读|误解|误会|误发|笔误|不实|失实|不属实|谣|讹|虚假|虚构|捏造|杜撰|伪造|编造|不符|子虚乌有|(?:没有|并无|毫无|未经|未予)(?:任何)?(?:根据|依据|核实|证实)|[是系为](?:假|错)的|有误|错误|不准确|无据|假消息|不存在|不可信|猜测|臆测|推测|(?:没有|并无|无)(?:这|此)[^，]{0,2}事|不要相信|请勿相信|勿信|查无"
)
_PENDING = re.compile(
    r"[待候](?!遇|客|车|船)|征求|征集|征询|听取|讨论|审议|商议|研究|论证|酝酿|协商|磋商|商讨|评估|审核|审查|审批|报批|请示|公示|草案|初稿|草稿|意见稿|送审稿|讨论稿|初步|拟|参考|(?<!充分)(?<!综合)(?<!统筹)考虑(?!到|了)|斟酌|走程序|[仍尚还]在(?!实施|执行|施行|落实)|完善中|[仅只]代表|调研|再议|议而未决|在途"
    rf"|(?:系|是|为|属于?|反映|代表|表达)[^，]*(?:{_ASKED}|意见)$"
)
# 仍在, 尚待, 处于…阶段: without 该提案 or the like, only these tell that it is about the change
_STILL_OPEN = re.compile(
    r"尚|仍|还[在需须待要未没]|正在?|处[于在]|有待|目前|现阶段|待|阶段|过程|中$|暂|只是|仅"
)
_OVER = re.compile(r"不再|结束|完成|期满|届满|完毕|无需|无须|不需|不必")
_MADE = re.compile(
    r"(?:已|业|均|现|获|经|予以|一致|正式|表决|审议|讨论|研究)[^，不未没无待]{0,14}?(?:批准|同意|通过|审定|核准|生效|决定|确定|印发|公布|发布|公开|采纳|敲定)"
    r"|^[^，不未没无]*(?:批准|同意|通过|采纳|审定)了|^(?:上述|该|这一|此)[^，原]{0,4}(?:日期|时间)[^，]{0,3}不变"
    r"|属实|无误|无异议|遵照|照此|按此|依此|按照?(?:上述|以上|此)|执行|落实|贯彻|(?:立即|即日起?|正式)(?:生效|施行|实施)"
)
# 决定不作这一变更; not 不再调整
_NOT_CHANGED = re.compile(rf"(?:不(?!再)|未|没有)(?:[作做予以]|进行)*[^，]{{0,4}}?(?:{_CHANGE})")
_TURNED = re.compile(r"并非|不是|绝非")  # 并非误传
_NOT_AT_ALL = re.compile(r"[未不没非](?=[^，]{0,4}$)|并非|不是|不予|未|没有")  # 未撤回
# 须经县政府会议通过: what still has to happen
_MUST = re.compile(
    rf"(?:须|需|应当?|如|若|倘|等|待)(?:[^，]{{0,4}}(?:经|由|报|获)|[^，]{{0,12}}?(?:{_OUTCOME}))"
)
# 妥否, 请批示: the document asks for a decision
_ASKS_FOR_IT = re.compile(
    r"[妥当可]否|请(?:予以?|领导|县政府|市政府)*(?:批示|批复|审批|批准|审议|审定|指示|核准|定夺|裁夺|决定|考虑)|特此请示|特此申请"
)
_INTRO = re.compile(
    r"^[^，]{0,16}(?:回应|声明|表示|指出|通报|说明|澄清|提醒|答复|回复|辟谣)[称说道]?$|"
    r"^经[^，]{0,14}(?:核实|查|了解|确认|复核|求证|查实|核对|询问|研究|讨论|审议)$|^据(?:了解|悉|查)$"
)
_ASKS = re.compile(r"^(?:请|望|敬请|各|凡|对违反|如|若|逾期)")
_EARLIER = re.compile(r"此前|先前|之前|早前|前期|曾|去年|上次|前次|原[定有先]")


def _says(clause: str) -> Verdict | None:
    """What one clause says of a change, if it is about one."""

    if _FIRST_DAY.search(clause) or _TO_DO.search(clause):  # 原施行日期作废
        return None
    if _AS_BEFORE.search(clause) or re.search(r"是否|能否|可否|会不会", clause):
        return Verdict.NOT_MADE
    said = _outcome(clause)
    return Verdict.UNCLEAR if said is Verdict.NOT_MADE and _OPEN_DAY.search(clause) else said


def _outcome(clause: str) -> Verdict | None:
    undone, false = _UNDONE.search(clause), _FALSE.search(clause)
    denied = _NO_OUTCOME.search(clause)
    if undone or false:
        turned = _TURNED.search(clause) if false else denied or _NOT_AT_ALL.search(clause)
        return Verdict.UNCLEAR if turned else Verdict.NOT_MADE
    if denied or _MUST.search(clause) or _NOT_CHANGED.search(clause):
        return Verdict.NOT_MADE
    made, pending = _MADE.search(clause), _PENDING.search(clause)
    if pending and (made is None or _PENDING.search(clause, made.end())):
        return Verdict.UNCLEAR if _OVER.search(clause) else Verdict.NOT_MADE
    return Verdict.MADE if made else None


def judge(text: str, between: Sequence[str] = (), before: str = "") -> Verdict | None:
    """What ``text`` says of the change before it; ``None`` when it is on another matter.

    ``between`` are the sentences that stand between the change and ``text``, and ``before``
    is all that the document says up to it. What takes up the change and cannot be read is
    ``UNCLEAR``: only a decision, or another matter, leaves the change as it is.
    """

    text = _LABEL.sub("", re.sub(r"[\s（）()]", "", text).rstrip("。；;！!"))
    if _ASKS_FOR_IT.search(text):
        return Verdict.NOT_MADE
    clauses = [part for part in re.split("[，,：:]", text) if part]
    if len(clauses) > 1 and _on_the_change(clauses[0]):  # 关于改期的建议, 县政府认为没有必要
        unread = Verdict.UNCLEAR if _DOUBT.search("，".join(clauses[1:])) else None
        return judge("，".join(clauses[1:]), between, before) or unread
    for at, clause in enumerate(clauses):
        if match := _REFERS.search(clause):
            behind = clauses[at + 1 :]
            told = _Told(match, clause, behind, "，".join([clause[match.end() :], *behind]))
            if told.is_another(before):
                break
            return None if told.is_new([*between, *clauses[:at]]) else told.verdict()
    return _unnamed(clauses, between)


def _on_the_change(clause: str) -> bool:
    """有关延期的请示, 县政府批复不同意; not 关于培训补贴申报延期的提议."""

    topic = _TOPIC.match(clause)
    return topic is not None and len(_left_over(topic[1])) <= _OTHER_CONTENT


_TOPIC = re.compile(rf"^(?:关于|有关|对于|就|对)(?=[^，]*(?:{_CHANGE}))([^，]*)的?(?:{_NOUN})?$")


@dataclass(frozen=True)
class _Told:
    """该提案已撤回: a clause that refers to something, and what is said of it."""

    match: re.Match[str]
    clause: str
    behind: list[str]
    after: str  # all that follows the reference

    @property
    def noun(self) -> str:
        return self.match["noun"] or ""

    @property
    def known(self) -> bool:
        return self.noun != "" or _bare(self.clause, self.match)

    def is_another(self, before: str) -> bool:
        """该市场, 该夜市 after 夜市 was mentioned: a thing, and not what was said."""

        if self.known or ("条" in self.match.group() and self.after.startswith("规定")):
            return False  # 这条规定没有写进文件
        return _OF_OTHERS.match(self.after) is not None or self.after[:2] in before

    def is_new(self, ahead: Sequence[str]) -> bool:
        """有代表建议修改第五条。该建议…, 该措施尚未落实的…: not the change."""

        only_some = self.clause.endswith("的") and not re.search(r"[是系为属]", self.clause)
        return only_some or any(_introduces(item, self.noun) for item in ahead)

    def _on_it(self) -> list[str]:
        """该日期已经批准, 配套办法尚在起草: the clauses that go on about the change."""

        behind = [part for part in self.behind if not _has_its_own(part)]
        if _says(self.clause) is Verdict.MADE:
            behind = [part for part in behind if _REFERS.search(part) or not _names_a_matter(part)]
        return [self.clause, *behind]

    def verdict(self) -> Verdict | None:
        if _NOT_DONE.search(self.clause):
            return Verdict.NOT_MADE if self.known else Verdict.UNCLEAR
        if re.search(_CHANGE, self.noun) and _NOT_THE_SAME.match(self.after):
            return None  # 上述推迟不等于放松监管
        if _IS_THE_DECISION.search(self.after):  # 这是县政府综合考虑实际作出的决定
            return Verdict.MADE
        if re.search(_DAY, self.noun) and _NOT_DECIDED.search(self.after):
            return Verdict.NOT_MADE  # 上述日期尚待审定; 具体日期另行确定 is another thing
        return self._by_what_is_decided()

    def _by_what_is_decided(self) -> Verdict | None:
        about = self._on_it()
        said = [item for item in map(_says, about) if item is not None]
        if Verdict.NOT_MADE in said:  # 该说法系误传, 日期没有变化
            said = [item for item in said if item is not Verdict.UNCLEAR]
        if not said:
            return _undecided(self.noun, "，".join([self.clause[self.match.end() :], *about[1:]]))
        if self.known:
            return _of(self.noun, "，".join([self.clause, *self.behind]), said[-1])
        # 该X尚未批准: a word that no rule knows may stand for the change
        return None if said[-1] is Verdict.MADE else Verdict.UNCLEAR


def judge_aside(text: str) -> Verdict | None:
    """What stands in brackets behind a change, as 征求意见稿内容, is about it."""

    draft = re.search(rf"(?:{_ASKED})$", text) is not None
    return Verdict.NOT_MADE if draft or _says(text) is Verdict.NOT_MADE else judge(text)


def as_before(clause: str) -> bool:
    """仍按原定日期施行, 维持原来的安排: what a clause goes back to."""

    return _AS_BEFORE.search(clause) is not None


def covers_all(text: str) -> bool:
    """以上均为…: whether it is about every change so far, and not only the last one."""

    return _ALL.search(text) is not None


def _of(noun: str, text: str, said: Verdict) -> Verdict:
    """上述决定已撤销: there was a change, and what holds since it is gone is not said."""

    withdrawn = re.search(_DECISION, noun) and _UNDONE.search(text) and not w.STILL.search(text)
    return Verdict.UNCLEAR if withdrawn and said is Verdict.NOT_MADE else said


def _undecided(noun: str, after: str) -> Verdict | None:
    """该动议列入下次议程, 上述安排…: nothing is said of a decision.

    A word on the text itself, or one with a doubt in it, may take the change back.
    """

    if re.search(_ASKED, noun):
        return Verdict.NOT_MADE
    if _STANDS.match(after) or re.search(_DECISION, noun):
        return None
    if _DOUBT.search(after) and not w.harmless(after):
        return Verdict.UNCLEAR
    of_the_text = re.search(rf"{_PROPOSAL}|{_WRITTEN}", noun) is not None
    if of_the_text or (not noun and _IS_SOMETHING.match(after)):
        return None if w.harmless(after) else Verdict.UNCLEAR
    return None


_LABEL = re.compile(r"^(?:[^，：:]{2,6}[：:])+")
_IS_THE_DECISION = re.compile(rf"^[是为系][^，不未没无非拟待]*的(?:{_DECISION}|{_CHANGE})$")
_NOT_THE_SAME = re.compile(rf"(?:并?不是|并非|不等于|不代表|不意味)(?![^，]*(?:{_DECISION}))")
_TO_DO = re.compile(r"(?:^|对)(?:各|有关|相关|全体)[^，]*(?:应当?|要|须)")
_DOUBT = re.compile(
    r"不(?!需|必|影响|再|受|得|超|少|包括|涉及|适用|会|因)|(?:[没未非假否]|没有|尚?无(?!先例|误|异议|需|须))|只是|只有|可能|或许|也许|似乎|据说|待|拒|仅(?:为|是|系|供|限)|尚(?!属|无先例)|撤|停|改口|存疑|争议|商榷"
)
_IS_SOMETHING = re.compile(r"^(?:只|仅|都|均)*(?:为|是|系|属|乃)")
_STANDS = re.compile(
    r"^，?(?:请|之?前|以前|之?后|以后|起|内|期间|当[日天]|不影响|不涉及|不改变|涉及|所涉)"
)
# 该县, 上述市场, 该项目: things, and not what was said
_OF_OTHERS = re.compile(
    r"[省市县区镇乡村局厅委部院站处所司]|单位|地区|部门|企业|公司|人|条款|规定|文件|范围|市场|场所|场地|设施|设备|标准"
    r"|项目|工程|产品|商品|车|船|主体|机构|时限|期限|要求|金额|资金|费|证|行为|情形|系统|平台|线路|路|桥|楼|摊|店|户"
)


def _bare(clause: str, match: re.Match[str]) -> bool:
    """以上为…, 对此…: no noun follows, and it is not 该县 or 该收费标准."""

    ahead, after = clause[max(0, match.start() - 1) : match.start()], clause[match.end() :]
    if match.group() in {"此", "这"} and ahead in set("对就"):  # 对此县政府没有松口
        return True
    if _OF_OTHERS.match(after):
        return False
    return ahead in set("对就因") or re.match(_PREDICATE, after) is not None


_PREDICATE = r"$|[为系是属乃均仅只都尚仍还并非不未已由供待经]"


def _introduces(sentence: str, noun: str) -> bool:
    """有代表建议修改第五条。该建议…: the sentence between has a proposal of its own."""

    last = re.sub(r"^.*的", "", noun)[-2:]
    if not last or _REFERS.search(sentence):
        return False
    if last in sentence and len(_left_over(sentence)) > _OTHER_CONTENT:
        return True
    if re.search(r"传|\d月", sentence):  # 网传施行日期为D, 该消息不实
        return True
    proposes = re.search(rf"建议|提[出议]|拟|申请|{_CHANGE}", sentence) is not None
    return proposes and re.search(rf"{_PROPOSAL}|{_CHANGE}", noun) is not None


def _unnamed(clauses: list[str], between: Sequence[str]) -> Verdict | None:
    """目前仍在征求意见, 县政府未予批准: nothing is named, so it goes on about the change."""

    if not clauses or w.NOT_ABOUT_IT.search(clauses[0]) or _ASKS.match(clauses[0]):
        return None
    goes_back = any(map(as_before, clauses))
    if any(map(_EARLIER.search, clauses)) and not goes_back:
        return None
    if any(_introduces(item, "建议") for item in between):
        return None
    if _ITS_DAY.match(clauses[0]) and any(map(_says, clauses)):
        return Verdict.UNCLEAR
    return Verdict.NOT_MADE if goes_back else _by_whom(clauses)


def _by_whom(clauses: list[str]) -> Verdict | None:
    """领导小组认为理由不充分, 予以否决; not 无证经营的摊位, 暂不受理."""

    told = [(at, _says(clause)) for at, clause in enumerate(clauses) if _tells(clause)]
    said = [(at, found) for at, found in told if found is not None]
    if not said:
        return None
    ahead = [part for part in clauses[: said[0][0]] if not _INTRO.match(part)]
    if any(map(_has_its_own, ahead)):  # 夜市方案获得通过, 延期方案未获通过
        return said[-1][1] if re.search(_CHANGE, clauses[said[-1][0]]) else None
    if all(len(_left_over(part)) <= _OTHER_CONTENT for part in ahead):
        return said[-1][1]
    if any(map(_OF_A_MATTER.search, ahead)) or not all(map(_DELIBERATES.search, ahead)):
        return None
    return said[-1][1]


def _has_its_own(clause: str) -> bool:
    """该日期已经批准, 原定培训方案已经撤销: what is done to is named, and is not the change."""

    if _REFERS.search(clause):
        return False
    things = map(_matter_of, _things(clause))
    return _FORMER.match(clause) is not None or any(len(x) > _OTHER_CONTENT for x in things)


def _names_a_matter(clause: str) -> bool:
    for pattern in (_UNDONE, _FALSE, _PENDING):
        clause = pattern.sub("", clause)
    return len(_matter_of(clause)) > _OTHER_CONTENT


def _things(clause: str) -> list[str]:
    """What something was decided on, before or behind the words that say so."""

    return [match[1] for pattern in (_DONE_TO, _DID_TO) if (match := pattern.search(clause))]


def _matter_of(thing: str) -> str:
    """What it is about: 夜市 is a matter, and 县政府 a body."""

    rest = re.sub(_OUTCOME, "", _NOT.sub("", re.sub(r"^原[定有]?|不予", "", thing)))
    parts = _NEUTRAL.sub(" ", rest).split()
    return "".join(x for x in parts if not (_A_BODY.search(x) and w.names_bodies(x)))


_A_BODY = re.compile(r"^[省市县区镇乡]|[局委办厅院]|(?:委员|常委|常务|办公)会")
_FORMER = re.compile(r"^(?:此前|之前|先前|前期|原先|旧)的?[^，]*(?:稿|标准|规定|通知|草案)")
_MATTER = (
    rf"(?:{_NOUN}|活动|工作|项目|工程|培训|检查|标准|补贴|许可证?|合同|大会|会议|费用?|租金|资格)"
)
# a thing, and what was decided on it; what a body decided, and the thing
_DONE_TO = re.compile(
    rf"^([^，]*?{_MATTER})(?=[^，]*(?:{_OUTCOME}|撤|取消|暂缓|作废|不再|搁置|否决|终止))"
)
_DID_TO = re.compile(rf"(?:{_OUTCOME}|撤销|取消|否决|暂缓|终止)[了过]?([^，]{{2,}}{_MATTER})$")
_NOT_DECIDED = re.compile(
    rf"[待未][^，]*(?:审[定议批核]|批准|核准|同意|获批|通过)|^[是系为属][^，]*(?:{_ASKED}|意见)"
)
_OF_A_MATTER = re.compile(r"(?:讨论|审议|研究|审查|听取|通报|部署)了?[^，]{3}|^(?:对|凡|未|无)|的$")
_DELIBERATES = re.compile(r"认为|表决|票|审议|讨论|异议|分歧|理由|条件|会议|时机|意见不")


def _tells(clause: str) -> bool:
    """Whether a clause that names nothing tells the state of the change, not of a matter."""

    told = (_NO_OUTCOME, _UNDONE, _FALSE, _STILL_OPEN, _MADE)
    if not any(pattern.search(clause) for pattern in told):
        return False
    if _has_its_own(clause):
        return False
    rest = _NOT.sub("", clause)
    for pattern in (_UNDONE, _FALSE, _PENDING):
        rest = pattern.sub("", rest)
    return len(_left_over(re.sub(_OUTCOME, "", rest))) <= _OTHER_CONTENT
