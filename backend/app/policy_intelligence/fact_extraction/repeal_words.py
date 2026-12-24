"""Word classes and small grammars of repeal statements (WP-POL, E1-E8).

``rules/repeal_statements.py`` reads a sentence as a predicate with its arguments. The
classes here say what a word contributes (negation, report, intention, timing), so a
new wording is a new word in one class and not a new sentence pattern. All patterns
run on text in which titles and brackets are masked, see ``mask``.
"""

from __future__ import annotations

import re

from app.policy_intelligence.fact_extraction.patterns import _PARTS, _REPEAL_EVENT, written_day

FILL = "□"
KIND = (
    r"(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范|制度|计划|规划|准则"
    r"|规则|文件|政策|规程|目录|清单)"
)
_FORCE = r"(?:法律|行政)?(?:效力|约束力)"
_HAVE = r"(?:继续)?(?:发生|产生|具有|具备|享有|拥有|保有|发挥|有)"
_APPLY = r"(?:执行|施行|实施|实行|使用|适用)"

# --- predicates ------------------------------------------------------------------------
# Saying that a whole document is no longer in force (E7).
PREDICATE = re.compile(
    rf"废止|废除|作废(?![止除])|失效|停用|(?:停止|终止|不再)(?:继续)?{_APPLY}|终止(?=\s*+(?:$|[。；;，,]))"
    rf"|不再(?:有效|生效)|(?:不再|再无|失去|丧失){_HAVE}?(?:法律)?效力"
    r"|(?<=效力)(?:终止|终结|停止|消灭|丧失)"
    r"|(?<=效力)(?:同时|即行|自行|随之)(?:终止|终结|停止|消灭|丧失)"
)
# Anything else that may say so. It never decides a status, it only prevents silence (E8).
ENDING = re.compile(
    r"取代|替代|代替|替换|更替|废止|废除|废|作罢|终止|终结|终了|中止|暂停|停止|停用|停办|叫停|退出|为止"
    r"|撤销|撤消|撤回|取消|收回|吸收|并入|归并|合并|不单独|不复|不再(?!要求|收取|另行|受理|审批|审核|规定|重复|赘述|重申|解释|区分|限制|修[改订]|调整|征求)|暂缓|告终|告止|结束|届满|期满|到期|过期"
    r"|失去|丧失|失效|消灭|解除|注销|下线|淘汰|清退|历史使命|寿终|使命(?:已经?)?完成|完成(?:了)?(?:历史)?使命|无效|(?:成为?|归于?|进入)历史|句号|落幕"
    r"|(?:执行|施行|实施|适用|沿用|使用|试行)(?:截止)?(?:[到至]|截至)(?=\s*+\d{4}\s*+年)|截[至止]于?(?=\s*+\d{4}\s*+年)"
    r"|封存|搁置|终(?=\s*+(?:$|[，,]))|止(?=\s*+(?:$|[，,]))"
    rf"|(?:不|未|没|无|失)(?![^，,。；《》]{{0,4}}(?:影响|改变|减损|降低|涉及))[^，,。；《》]{{0,4}}?{_FORCE}"
    # what is done with the document itself, unless the verb is known to keep it
    r"|(?<=[》）])(?:现|将|均|都|也|亦|已|已经|同时|一并|统一|全部|自此|今后)*+予以"
    r"(?!印发|公布|发布|颁布|公开|公示|转发|修[订改正]|完善|补充|更新|批准|通过|备案|登记|确认|明确|说明|解释"
    r"|支持|执行|施行|实施|落实|贯彻|保留|保障|重视|考虑|处[罚理]|办理|奖励|补[助贴])"
    r"|不[予作宜应得可能](?:再|继续)?(?:保留|留用|作为|[沿援引采适使]用|遵照|参照|执行|实施|施行|[^，,。；《》]{0,6}依据)(?!于)"
    r"|无[^，,。；《》]{0,3}(?:作用|意义)|接替|让位|停摆|使命[^，,。；《》]{0,4}完成|历史(?:资料|文献|文件)"
    r"|(?<=效力|束力)[^，,。；《》]{0,14}?(?:归零|归于|完结|了结|告结|中断|殆尽|[灭绝消]|不复)"
)

# --- words between the arguments and the predicate ---------------------------------------
_PLAIN = (
    r"同时|即行|自行|自动|一并|一同|自同日起|从同日起|自当日起|从当日起|于同日|于当日|同日起|当日起|同日|当日|同天|当天|相应地|相应|随之|随即|即时|立即|当即|即告|即予|予|即|均|都|全部|全文|整体"
    r"|一律|也|亦|现|兹|特此|特|正式|予以|宣布|宣告|统一|分别|决定|据此|并|被|其|就此|从即日起|自即日起|即日起|作出|做出|作|进行"
)
_NEGATION = (
    r"不予|不得|不能|不可|不应|不会|不宜|不必|不是|不同意|不|尚未|并未|从未|未予|未被|未|没有|无需|无须"
    r"|无权|并非|暂不|暂缓|禁止|严禁|反对|拒绝|避免|防止"
)
_REPORT = r"此前已经|此前已|早已|早就|业已|业经|已经|已于|已被|已|曾经|曾"
_INTENT = (
    r"拟|建议|(?<![该本此项年度作按照])计划于?|预计|暂定|提议|是否|能否|应否|可否|提请|提出|考虑|酝酿"
    r"|研究(?=废|停|终|$)|正在研究"
)
_OPEN = r"将|应当|应予|应该|应|须|可以|可能|可|有望|届时|适时|逐步|暂时|原则上"
_RASH = r"擅自|随意|任意|单方面|单方|违规|违法"
# Longest first and possessive: a run of words is read in one way, in linear time.
_FIXED = sorted("|".join((_PLAIN, _NEGATION, _REPORT, _OPEN, _RASH)).split("|"), key=len)[::-1]
LONG_WORDS = "|".join(word for word in _FIXED if len(word) > 1)
LONG_INTENT = r"建议|计划|预计|暂定|提议|是否|能否|应否|可否|提请|提出|考虑|酝酿|正在研究"
# a line may end with one of these, but not the statement that it changes
SWAYING = rf"(?:{_INTENT}|{_NEGATION}|{_REPORT}|{_OPEN})"
WORDS = rf"(?>(?:{_INTENT}|{'|'.join(_FIXED)})\s*+)*+"
LINE_WORDS = WORDS.replace(r"\s*+", "")  # the same within one line of a text without spaces
NEGATED = re.compile(
    rf"(?:(?:未被|(?:{_NEGATION})\s*+[由被经])\s*+《{FILL}+》\s*+所?|(?:{_NEGATION})\s*+(?:(?:{_PLAIN}|{_OPEN}|{_RASH}|再|得|经)\s*+)*|(?:不得|不能|严禁|禁止)以[^，,。；的]{{1,12}})$"
)
REPORTED = re.compile(rf"(?:{_REPORT})")
INTENDED = re.compile(rf"(?:{_INTENT})")
OPEN = re.compile(rf"(?:{_OPEN}|{_RASH})")
# "《A》的执行到此为止": what these belong to is the document itself
OWN_ASPECT = re.compile(
    r"^\s*+的?(?:法律)?(?:效力|约束力|历史使命|使命|执行|施行|实施|适用|有效期限?)"
)
FUTURE = re.compile(r"将")

# --- arguments ---------------------------------------------------------------------------
COUNT = r"(?:[\d一二两三四五六七八九十几数若干多余]+\s*+[件份项个部])"
# "以下规章", "下列地方性法规": what a list of documents is called. A noun that is not here
# leaves its list undecided (``_Reader._unread_list``); it is never passed over.
POINTER = r"(?:下列|以下|如下|下述|下面|这些)"
DOCUMENTS = (
    r"(?:(?:现行|相关|有关|配套|内部|地方性?|政府|部门|行政|规范性|政策性?|红头|管理|技术|工作|各类|各项)\s*+)*+"
    rf"(?:{KIND}|政策措施|制度性?文件|规章制度|规章|法规|文书|公文|章程|守则|纲要|通告|批复)"
)
_NOUN = r"(?:规范性|政策性?|行政)?(?:文件|政策|文)"
GROUP = (
    r"(?:及其[^，,。；《》]{1,12}?(?:文件|细则|规定|办法|政策|附件|通知|公告|意见)|一文|的?全文|全部(?:条款|条文|内容|规定)(?!的)"
    r"|(?:以及|[及和与])其?(?:全部|所有|相关|有关)?附[件表](?![^\S\n]*[\d一二三四五六七八九十所中列]|[^，,。；《》]{0,20}的\s*《)"
    r"|(?:和|及|以及)其他[^，,。；《》]{1,25}?(?:文件|规定|政策|通知|办法)"
    rf"|等\s*+(?:有关|相关|配套|系列)?\s*+{COUNT}?\s*+{_NOUN}?|{COUNT}\s*+{_NOUN}|{_NOUN}(?![法字]))"
)
# "以下文件及条款", but not "下列文件的部分条款": there a bare title is not all that ends
_AND_PARTS = (
    rf"(?:(?:以及|[及和与、])\s*+(?:其|的)?(?:部分|个别|有关|相关)?(?:条款|条文|内容|{DOCUMENTS}))*"
)
COLLECTIVE = re.compile(
    rf"(?:{POINTER}|附件所列的?|附件中的?|附件)\s*+{COUNT}?\s*+{DOCUMENTS}{_AND_PARTS}"
)
# "下列文件的部分条款": a bare title below it does not say what of the document ends
SOME_OF_THEM = re.compile(rf"{DOCUMENTS}\s*+的\s*+(?:部分|个别|有关|相关)(?:条款|条文|内容|规定)")
ANAPHOR = re.compile(
    rf"(?P<all>上述|前述|以上|上列|前列)\s*+{COUNT}?\s*+(?:规范性|政策)*{KIND}"
    rf"|(?P<one>该|此)\s*+{COUNT}?\s*+{KIND}|(?P<old>原|旧)\s*+{KIND}"
)
JOINER = re.compile(rf"\s*+(?:{GROUP}\s*+)?(?:(?:以及|及其|包括|连同|[、，,和及与暨含])\s*+)*")
ANNEX = re.compile(r"\s*+(?:的\s*+)?附[件表]\s*+[\d一二三四五六七八九十]*\s*+")
# "《A》后印发的《B》": neither is certain; "《A》等文件的《决定》" is an act that names 《A》
OTHERWISE_TIED = re.compile(
    rf"\s*+(?!的|等|{ANNEX.pattern})[，,]?\s*+"
    r"(?![^，,。；《》]{0,30}?(?:[由以改]|执行|适用|按|根据|依据|依照|参照|遵照|沿用|采用|贯彻|落实|公布|印发(?!的)|发布(?!的)))"
    r"[^，,。；;：:！!？?、《》\n]{1,40}?的\s*+(?:原\s*+)?"
)
# "《A》的附件所列文件": documents without a title, not a part of 《A》
LISTED_THERE = re.compile(
    r"\s*+的?[^，,。；;：:、《》\n]{0,20}?(?:所[列附载含示指]|后附|列[明入出举示]|载明|收录|规定|公布|涉及)的?"
    r"[^，,。；;：:、《》\n]{0,12}?(?:文件|政策|办法|通知|公告)\s*+"
)
EXEMPT = re.compile(r"\s*+(?:除外|不在此[列限]|继续有效|仍然?有效)")
PARTIAL_START = re.compile(
    r"[^\S\n]*+(?:的)?(?:除?第\s*+[一二三四五六七八九十百零〇\d]|中|所附|附[件表录]|部分|个别|有关|相关"
    r"|前言|序言|总则|分则|附则"
    r"|(?:下列|以下)(?:规定|条款|内容|条文))"
)
# The articles of a document, as every reader takes them: "第三条第一款第二项",
# "第三条之一", "第三至五条", "附件一第三项". A number may stand in brackets.
_GAP = r"[^\S\n]*+"
_DIGIT = r"[一二三四五六七八九十百千零〇\d]"
_NUMBER = rf"(?:[（(]{_GAP}(?:{_DIGIT}|{FILL}){{1,6}}+{_GAP}[）)]|{_DIGIT}++)"
_JOINS = rf"(?:以及|或者?|[、和及与至到]|[—–\-－~～]{{1,2}}){_GAP}"
_LEVELS = "编章节条款项目"


def _level(unit: str) -> str:
    numbers = rf"{_NUMBER}{_GAP}(?:{_JOINS}第?{_GAP}{_NUMBER}{_GAP})*+"
    later = rf"(?:{_GAP}之{_GAP}{_DIGIT}++)?" if unit in "章节条" else ""
    return rf"(?:第{_GAP}|(?=[（(])){numbers}{unit}{later}{_GAP}"


_ARTICLE = (
    rf"(?={_level(f'[{_LEVELS}]')})"
    + "".join(f"(?:{_level(unit)})?" for unit in _LEVELS)
    + r"(?:的?(?:但书|[前中后]段|第[一二三四五六七八九十\d]+句))?"
)
_ANNEXED = (
    rf"附[件表录](?:{_GAP}{_NUMBER}(?:{_JOINS}{_NUMBER}(?!{_GAP}[.．]))*)?"
    rf"(?:{_GAP}{_ARTICLE})?"
)
_HEADED = rf"(?:前言|序言|总则|分则|附则)(?:部分)?(?:{_GAP}{_ARTICLE})?"
PIECE = rf"(?>{_ARTICLE}|{_ANNEXED}|{_HEADED})"
# "第三条中关于补贴的规定", "第三条的规定", but not "第三条规定的补贴"
_ABOUT_IT = (
    r"(?:的?中?的?(?:有关|关于|涉及)[^，,。；《》、\n]{1,20}?(?:规定|条款|条文|内容)(?!的)"
    r"|的?(?:规定|条文|内容)(?!的))"
)
PIECES = rf"(?:{PIECE}(?:{_GAP}{_JOINS}{PIECE})*+{_ABOUT_IT}?+)"
PARTS = (
    rf"(?>{PIECES}|{_PARTS}|(?:有关|关于)[^，,。；《》、\n]{{1,20}}?的(?:规定|条款|条文|内容)(?!的)"
    r"|(?:的)?(?:部分|个别)[^，,。；《》]{0,20}?(?:规定|条款|内容|条文))"
)

# "《A》总则和《B》": words that are not read stand between two titles that are joined
UNREAD_JOIN = re.compile(
    r"\s*+[^\s，,。；;：:！!？?《》][^，,。；;：:！!？?《》\n]{0,60}?(?:以及|及其|连同|[、和与及暨])\s*+"
)

# "《A》" ... predicate
GAP = re.compile(
    rf"\s*+{GROUP}?\s*+(?P<parts>(?:的\s*+)?{PARTS})?\s*+(?P<carved>除[^《》。；！？，,\n]{{1,60}}?外\s*+[，,]?\s*+)?"
    rf"(?:的?(?:法律)?效力\s*+)?(?P<first>{WORDS})"
    rf"(?:(?P<dated>(?:自|从|于)?\s*+{written_day('r')}\s*+起?)\s*+[，,]?\s*+|(?P<event>{_REPEAL_EVENT})\s*+)?"
    rf"(?P<second>{WORDS})(?:的?(?:法律)?效力\s*+)?"
)
# predicate ... "《A》"; ``of`` ends a qualifier: "废止市财政局2015年印发的《A》". In
# "废止时间待定的《A》" the noun belongs to the predicate
OBJECT = re.compile(
    r"\s*+(?P<done>了)?\s*+(?:原(?:来的?)?\s*+)?(?:(?P<of>(?!的?(?:具体)?(?:时间|日期|时点|时限|事宜|事项"
    r"|工作|程序|手续|步骤|安排|申请|建议|决定|通知|公告|提议|请求))[^《》，,。；：:！？\n]{1,40}的)\s*+)?"
    r"(?P<body>[^《》，,。；：:！？\n的]{0,24}(?:政府|委员会|办公[厅室]|[局厅部委署院]))?\s*+(?:原)?\s*+(?=《)"
)
# a preposition that gives what follows another role than the one being repealed (E2)
ROLE = re.compile(
    r"(?:根据|依据|依照|按照|参照|遵照|遵循|贯彻|落实|结合|对照|违反|符合|援引|参考|基于|以|依|据|按"
    r"|执行|实施|通过|除|由|被|经)\s*+(?:原)?$"
)
ROLE_INSIDE = re.compile(r"根据|依据|依照|按照|参照|依法")
# "本细则与《A》同时废止": both end, but the other one is not named by a title
WITH = re.compile(r"[^《》\s](?:与|同|随)\s*+(?:原)?$")
CAUSE = re.compile(r"(?:鉴于|由于|因为|因|随着)\s*+(?:原)?$")
QUESTION = re.compile(r"(?:关于|如何|是否|围绕|讨论|研究)\s*+(?:原)?$")

# --- what follows ------------------------------------------------------------------------
ABOUT = re.compile(r"^\s*+(?:所称|所指|适用于|用于|针对|对于?|涉及|包括|规范|规定)")
# a later clause that goes on speaking of the title ("运行多年" ... "不再沿用")
_THEN = (
    r"(?:(?:现已|已经?|也|均|都|现|故|因此|从此|因而|自行|自动|自然|随之|即|届时|同时|应当?|将|予以|宣布|决定"
    r"|正式|一并|全部|统一|兹|特此)\s*+)*"
)
_FROM = (
    r"(?:(?:自|从|于)\s*+[\d〇零一二三四五六七八九十]{2,4}\s*+年[\d〇零一二三四五六七八九十月日时\s]{0,16}+"
    r"(?:起|以后|之后|后)?\s*+[，,]?\s*+)"
)
# whoever ends it, by whatever: the clause has no subject besides the title before it
_BY_WHOM = (
    r"(?:(?:被|由|经|因|依法|到期|期满|届满)[^，,。；《》的\n]{0,40}?"
    r"|(?!本)[^《》，,。；自从于的\n]{1,20}?(?:政府|委员会|办公[厅室]|[局厅部委署院])(?=决定|宣布|予以|已|将|现|自))"
)
GOES_ON = re.compile(
    rf"[，,]\s*+{_THEN}{_FROM}?{_THEN}{_BY_WHOM}?{_THEN}{_FROM}?{_THEN}(?P<cue>{ENDING.pattern})(?:了)?"
    r"(?:(?:继续)?(?:执行|沿用|施行|实施|使用|适用|采用)|作为[^，。；]{1,20})?(?=\s*+(?:$|[，,。；;]))"
)
# an act that may be taken on a part of a document: "撤销《A》的第三条"
REVOKED = re.compile(r"(?:撤销|撤消|取消|收回)(?!\s*+之[日前后])")
# "《A》施行前": the title only names a moment
MOMENT = re.compile(
    r"\s*+(?:的)?(?:施行|实施|执行|试行|生效|印发|发布|公布|颁布|出台|修订|修改)"
    r"(?:之?(?:前|后|时|日|际)|以前|以后)(?:起)?\s*+[，,]\s*+"
)
MOMENT_LEAD = re.compile(
    rf"^\s*+(?:在|于)?\s*+《{FILL}+》\s*+(?:施行|实施|执行|生效|印发|发布|公布|出台)(?:之?前|以前)"
)
NOT_YET = re.compile(r"\s*+(?:之前|以前|前)")
SHARED_MOMENT = re.compile(r"同时|同日|当日|同天|当天|一并|一同|相应|随之")
SAME_DAY = re.compile(r"同日|当日|同天|当天")
STOP = re.compile(r"\s*(?:$|[，,。；;！!？?：:、）)\n（(]|并|但|而|且|仅|外)")
RESTRICTED = re.compile(r"(?:于|对|到)[^，,。；]{1,40}")
# "《A》核发的许可证", "《A》所涉协议": something else than 《A》, unless it is all that 《A》 says
_ITS_WORDS = r"(?:(?:全部|所有|各项|有关|相关)?(?:内容|条款|条文|规定)(?!的))"
_ALL_OF_IT = rf"\s*+(?:所?(?:规定|载明|列明|明确|确定|设定|作出?|包含))?的\s*+{_ITS_WORDS}"
ALL_OF_IT = re.compile(rf"{_ALL_OF_IT}$")
ALL_OF_ONE = re.compile(rf"(?!\s*+的\s*+[有相]关){_ALL_OF_IT}(?={STOP.pattern})")
MODIFIER = re.compile(
    rf"(?!{_ALL_OF_IT})[^，,。；《》]{{0,30}}?的\s*+(?!《)[^，,。；《》]"
    rf"|\s*+(?:所(?!有)(?:[涉称定设指及列载]|规定|涉及|确定|设定)|项下)(?!{_ITS_WORDS})[^，,。；《》的]{{2}}"
)
# "废止《A》的时间": the noun belongs to the repeal and not to 《A》
ACT_ASPECT = re.compile(
    r"的\s*+(?:具体|相关|有关)?(?:时间|日期|时限|期限|安排|事宜|事项|工作|程序|手续|步骤|原因|理由|方案)"
)
ACT_NOUN = re.compile(r"的\s*+(?:决定|通知|公告|公示|批复|命令|令|通告)")
# "对《A》作废止决定", "作失效处理": the verb says little, the predicate says what is done
ACT_VERB = re.compile(r"(?:作出|做出|作|进行)\s*+(?:予以|宣布)?\s*+$")
ACT_DONE = re.compile(r"\s*+(?:的\s*+)?(?:决定|处理|处置)")
ACT_HANDLED = re.compile(r"(?<=予以)(?:废止|失效)(?:处理|处置)")
PLAN_NOUN = re.compile(r"的\s*+(?:建议|请示|提案|议案|设想|动议|意见建议|草案)")
RELATIVE = re.compile(r"\s*+的\s*+(?:原)?\s*+(?=《)")
# "废止规章目录", "废止的规章": but "废止决定" alone is an act and not what it ends
_ACT = r"(?:决定|通知|公告|通告|意见|计划|方案|批复)"
_NAMED = (
    rf"(?:(?:的)?\s*+{POINTER}\s*+{COUNT}?\s*+|的\s*+{COUNT}?(?!决定|意见|批复)"
    rf"|{COUNT}?(?!{_ACT}(?!目录|清单|名单)))"
)
_LIST_WORD = r"(?:目录|清单|名单)"
LISTED = re.compile(
    rf"\s*+(?:{_NAMED}{DOCUMENTS}{_AND_PARTS}|(?:的)?\s*+{POINTER}?\s*+{COUNT}?)"
    rf"\s*+(?:[，,]\s*+(?=具体|分别|包括|如下|{_LIST_WORD}))?(?:具体|分别|如下|包括|有|为|是|{_LIST_WORD})*\s*+[：:]\s*+"
    rf"|\s*+{_NAMED}{DOCUMENTS}{_AND_PARTS}{_LIST_WORD}?[^\S\n]*+[。]?[^\S\n]*+\n\s*+"
)
LABEL = (
    r"(?:第[一二三四五六七八九十百零〇\d]+[条款项]|[（(]?[一二三四五六七八九十\d□]+[）)、.．]"
    r"|[①-⑳]|\d{1,3}(?:[^\S\n]+(?=《)|(?=《)|[^\S\n]*$))"
)
# what may stand right after a title: a bracket, or the number of the document. A short
# bracket at the head of the next line is the number of the next item
NOTE = (
    rf"(?!\s*\n\s*[（(]{FILL}{{1,3}}[）)])\s*+[（(]{FILL}*[）)]|[^\S\n]*+[，,]?[^\S\n]*+(?![和及与暨])[一-龥]{{1,12}}\s*+"
    r"(?:[〔［\[]\s*+\d{4}\s*+[〕］\]]|[（(]□{4}[）)])\s*+(?:第\s*+)?\d{1,4}\s*+号"
)
# a title with the brackets and the number after it
TITLE = re.compile(rf"(?:(?P<former>原(?:来的)?|旧)\s*+)?《(?P<t>{FILL}+)》(?:{NOTE})*")
ITEM = re.compile(
    rf"[\s、，,；;。和及与]*(?:{LABEL}\s*+(?!(?<=\n){LABEL})(?P<by>[^《》。；：:！？\n]{{0,40}}?))?"
    r"(?P<described>[^《》，,。；：:！？\n]{1,40}?的\s*+)?(?:原(?:来的)?|旧)?\s*+(?=《)"
)
# the number of a document on a line of its own, and then the item with the next label
STRAY = re.compile(
    rf"\s*+(?:{NOTE})?+(?P<unread>[^《》。；;]{{0,120}}?)"
    rf"(?=\n\s*+(?![（(]?[一1][）)、.．]|①|第[一1][条款项]|附){LABEL}\s*+(?:原(?:来的)?|旧)?\s*+《)"
    rf"|\s*+(?:{NOTE})(?=[^\S\n]*+\n\s*+(?:原(?:来的)?|旧)?\s*+《)"
)
# the heading of another list, or a sentence of its own
HEADING = re.compile(
    rf"[：:]\s*+$|修改|修订的|保留|有效|继续|执行|适用|(?:{PREDICATE.pattern})的\s*+{DOCUMENTS}"
)
POINTING = re.compile(
    rf"{POINTER}|如下|附后|见附|{_LIST_WORD}$|(?:{PREDICATE.pattern})(?:的[^《》，,。；：:\n]{{2,10}}|{_ACT})$"
)
SEEN = re.compile(r"(?:见|参见|详见|引用|引述)$")
KEPT = re.compile(r"现行|保留|有效|继续|执行|适用|按照|依照|参照|公布|印发|发布|转发|新")
IN_FORCE = re.compile(
    r"(?:继续|仍然?|依然|长期|保持|现行)\s*+(?:有效|执行|适用|施行|实施)(?!\s*+(?:[到至]|截至)\s*+\d{4})|不受影响|不变"
)

# --- what stands before a predicate that has its object after it ----------------------------
AGENT = (
    rf"(?:本(?:实施)?{KIND}|我[省市县区州局厅委部]"
    rf"|[^《》，,。；自从于]{{0,30}}?(?:政府|委员会|办公[厅室]|会议|[局厅部委署院会办]))"
)
# "适用市水务局印发的《A》": 《A》 is what applies from now on, also with words that describe it
USED = re.compile(
    r"(?<!停止)(?<!终止)(?<!暂停)(?<!不再)(?<!不得)(?<!不予)(?<!停止继续)(?<!不再继续)"
    r"(?:适用于?|执行|沿用|采用|使用|启用|改用|实施|参照|遵照|遵循|按照?|依照|以|被)"
    r"(?:(?:由|经)?(?:(?:[^《》，,。；自从于的]{0,20}?(?:政府|委员会|办公[厅室]|[局厅部委署院会])(?:联合|共同)?)"
    r"|\d{4}年(?:\d{1,2}月(?:\d{1,2}日)?)?){1,3}?"
    r"(?:印发|发布|公布|颁布|下发|制定|制订|出台|编制|修订|批准|转发)的"
    r"|(?:最?新|现行|新修订|修[订改]后)的)?(?:原)?\Z"
)
_WHEN = r"(?:(?:自|从|于|在|待|俟)?[^，,。；《》]{1,40}?(?:起|以后|之后|后|时|之际))"
_ON = r"(?:(?:自|从|于)[\d〇零一二三四五六七八九十年月日\s]{6,24})"
_UNDER = r"(?:(?:根据|依据|依照|按照|参照|遵照|为落实|落实|贯彻)[^，,。；]{1,60})"
DATE_BEFORE = re.compile(
    rf"(?:自|从|于)\s*+{written_day('p')}\s*+起?\s*+[，,]?\s*+(?:{AGENT}\s*+)?{WORDS}"
    r"(?:对于|对|将|把)?\s*+(?:原)?\s*+$"
)
# "废止《A》" followed by "自2023年1月1日起生效"
DATE_AFTER = re.compile(
    rf"\s*+[，,]\s*+(?:自|从|于)\s*+{written_day('q')}\s*+起?\s*+(?:正式)?(?:生效|执行|施行|实施)"
    r"(?=\s*(?:$|[，,。；;\n]))"
)
LEAD = re.compile(
    rf"\s*+(?:{LABEL}\s*+)?(?:经[^，,。；《》]{{1,30}}?(?:研究|批准|同意|审议|审定)(?:通过)?\s*+)?"
    rf"(?:{_UNDER}|{AGENT}?\s*+(?:研究|审议|讨论)?\s*+(?:{WORDS})\s*+(?:{_WHEN}|{_ON})?|{_WHEN}?\s*+{AGENT}?)\s*+(?P<words>{WORDS})"
)
TAIL_WORDS = re.compile(rf"(?:{WORDS})$")
BARE = re.compile(
    rf"\s*+(?:{LABEL}\s*+)?(?:经[^，,。；《》]{{1,20}}?(?:研究|批准|同意)\s*+)?(?P<first>{WORDS})"
    rf"(?:(?P<dated>(?:自|从|于)?\s*+{written_day('r')}\s*+起?)\s*+|(?P<event>{_REPEAL_EVENT})\s*+)?"
    rf"(?P<second>{WORDS})"
)
# "由省交通厅予以废止", "经清理评估废止": such a clause names nothing else that ends
NO_SUBJECT = re.compile(
    rf"\s*+(?:{LABEL}\s*+)?{WORDS}(?:由|被|经过?|因|鉴于|根据|依据|按照?|依照?|为|到期|期满|届满)[^，,。；《》的]{{1,40}}"
    rf"|\s*+(?!本)[^《》，,。；自从于的\n]{{1,20}}?(?:政府|委员会|办公[厅室]|[局厅部委署院])\s*+{WORDS}{_FROM}?{WORDS}"
)
# "废止以下材料" with a colon and "《A》": the noun is not known, the title may still be what ends
UNREAD_OBJECT = re.compile(
    rf"\s*+了?[^《》，,。；;：:！？\n]{{0,20}}[：:]\s*+(?:{LABEL}\s*+)?(?:[^《》，,。；;：:！？\n]{{1,40}}?的\s*+)?(?=(?:原(?:来的)?|旧)?\s*+《)"
)
# "省交通厅印发的《A》", "我省现行的《A》": the words say which document it is
DESCRIBED = re.compile(
    rf"(?P<lead>^|{LABEL}\s*+|[^《》，,。；]*?(?:将|把|对于|对)\s*+)(?P<words>[^《》，,。；：:\n]{{1,40}}?的)\s*+(?:原)?\s*+$"
)
APPLIED = re.compile(
    r"(?:执行|适用|实施|施行|沿用|采用|使用|启用|改用|按照?|依照?|参照|遵照|遵循|根据|依据|贯彻|落实|违反|符合)(?!的|多年|\d|已|以来)"
)
# "《A》, 由省交通厅制定的《B》同时废止": 《A》 is left without a word of its own
LEFT_ALONE = re.compile(
    r"\s*+(?:[，,、]|以及|[及和与暨])\s*+[^《》，,。；;：:！？\n]{1,40}?的\s*+(?:原)?\s*+"
)
# "根据省交通厅印发的《A》": the role of a title stands before the words that describe it
_GOVERNING = (
    rf"\s*+(?:{LABEL}\s*+)?{WORDS}(?:为了?|{AGENT})?\s*+(?:继续|严格|全面|认真|切实|仍)*+"
    r"(?:执行|适用于?|实施|沿用|采用|使用|启用|改用|按照?|依照?|参照|遵照|遵循|根据|依据|贯彻|落实|违反|符合|结合|对照|援引|参考|基于|除了?)"
)
GOVERNED = re.compile(rf"{_GOVERNING}(?!的|[后前时])[^《》，,。；：:\n]{{1,40}}?的\s*+(?:原)?\s*+$")
# "《A》核发的许可证": a noun, and no word that says what became of it
GRANTED = re.compile(
    r"\s*+[^，,。；：:《》\n的]{1,20}的\s*+(?![^，,]{0,20}?(?:已|完|了|不|被|经(?!营)|未|无|均|都|正|届|到期|过期|是|为|属|需|应|(?<!许)可|能"
    rf"|{_ITS_WORDS}))[^，,。；：:《》\n的]{{2,14}}[，,]\s*+"
)
# the same before a predicate on one line, so that many lines of such words are read once
LINE_BARE = BARE.pattern.replace(r"\s*+", r"[^\S\n]*+")
COMMENCES = re.compile(r"\s*+(?:自|从|于)[^，,。；]{1,40}?(?:施行|实施|执行|试行|生效)")
MOMENT_CLAUSE_END = re.compile(r"(?:后|时|日|起|届满|期满)\s*+[，,]\s*+$")
FRAME = re.compile(r"据悉|日前|据了解|据报道|据介绍")
IF_CLAUSE = re.compile(
    r"(?P<c>(?:如果?|若(?!干)|一旦|倘若?|假如)[^。；，,《》]{1,40})(?=[，,])|(?P<d>[^。；，,《》]{2,40}的)(?=[，,]\s*+$)"
)


def mask(text: str) -> str:
    """The same length of text with the inside of titles and brackets blanked out."""

    def blank(match: re.Match[str]) -> str:
        whole = match.group(0)
        return whole[0] + FILL * (len(whole) - 2) + whole[-1]

    def aside(match: re.Match[str]) -> str:
        whole = match.group(0)
        if "《" not in whole or _NICKNAME.search(whole):
            return blank(match)
        return f"，{whole[1:-1]}，"  # an aside naming a document reads like any other clause

    return _BRACKET.sub(aside, _TITLE.sub(blank, text))


_TITLE = re.compile(r"《[^《》\n]{0,80}《[^《》]{1,80}》[^《》\n]{0,40}》|《[^《》]{1,80}》")
_NICKNAME = re.compile(r"简称|统称")
# brackets may hold brackets: "仅限第三条第(一)项"
_BRACKET = re.compile(r"[（(](?:[^（）()\n]|[（(][^（）()\n]{0,40}[）)]){0,160}+[）)]")
