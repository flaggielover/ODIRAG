"""Patterns and lookup tables of the policy fact rules.

Moved from ``extraction.py`` without edits (PI-1). A change to any pattern here is a
change of extraction behaviour and must show up in the differential snapshot; the
patterns marked PI-2 were added with the semantic fixes S3-S5.
"""

from __future__ import annotations

import re

CJK = "一-鿿"
_CN_DIGIT = "〇零一二三四五六七八九"
_CN_SMALL = r"(?:[一二三]?十[一二三四五六七八九]?|[一二三四五六七八九])"


def date_pattern(tag: str = "", *, iso: bool = False) -> str:
    """A date regex whose group names carry ``tag`` (patterns may hold several dates)."""

    arabic = rf"(?P<y{tag}>\d{{4}})\s*年\s*(?P<m{tag}>\d{{1,2}})\s*月\s*(?P<d{tag}>\d{{1,2}})\s*日"
    chinese = (
        rf"(?P<cy{tag}>[{_CN_DIGIT}]{{4}})年(?P<cm{tag}>{_CN_SMALL})月(?P<cd{tag}>{_CN_SMALL})日"
    )
    numeric = rf"|(?P<iy{tag}>\d{{4}})-(?P<im{tag}>\d{{1,2}})-(?P<id{tag}>\d{{1,2}})" if iso else ""
    return rf"(?:{arabic}|{chinese}{numeric})"


# PI-2 (S1, S2, S4): dates as people also write them: numerals of both kinds mixed
# ("2026年一月1日"), 元月, 1号, 2026.1.1, or a circle
# as the zero; and without a day ("2026年1月", "2026年底").
# ``date_pattern`` stays strict because ``rag/timing.py`` reads answers with it.
_YEAR = r"(?:(?<!\d)\d{4}|[〇○◯零一二三四五六七八九]{4})"
_NUMERAL = r"(?:\d{1,2}|[元正]|[一二三四五六七八九十]{1,3})"
_WRITTEN_DAY = (
    rf"(?:{_YEAR}\s*年\s*{_NUMERAL}\s*月\s*{_NUMERAL}\s*[日号]"
    r"|(?<!\d)\d{4}\s*[-./／．]\s*\d{1,2}\s*[-./／．]\s*\d{1,2}(?!\d))"
)
_WRITTEN_DATE = (
    rf"(?>{_WRITTEN_DAY}|{_YEAR}\s*年(?:\s*{_NUMERAL}\s*月份?)?"
    r"(?:\s*(?:年?[初中底末内]|[上中下]旬|[上下]半年|第?[一二三四1-4]季度))?)"
)


def written_day(tag: str = "") -> str:
    """A date with a day in any notation; see ``values.match_date``."""

    return rf"(?P<w{tag}>{_WRITTEN_DAY})"


DATE = date_pattern()
ISO = r"(?P<iy>\d{4})-(?P<im>\d{1,2})-(?P<id>\d{1,2})"
_DATE = re.compile(DATE)
_TITLE = re.compile(r"《(?P<t>[^《》]{2,80})》")
_ALIAS = re.compile(
    r"《(?P<t>[^《》]{2,80})》\s*[（(]"
    r"(?P<paren>[^（）()]{0,80}?以下(?:简称|统称)[^（）()]{0,30})[）)]"
)
# A 文号 as written. Besides the tortoise-shell brackets (U+3014/U+3015) the year
# may stand in square, lenticular (U+3010/U+3011) or round brackets or their
# full-width forms, with a space here and there; ``identity.normalize_document_number`` folds
# these variants for comparison, the raw text is kept (round 6).
_GAP = r"[ \u3000]?"
_NUMBER = re.compile(
    rf"[{CJK}]{{1,12}}{_GAP}[〔\[［【(（\ufe5d]{_GAP}\d{{4}}{_GAP}[〕\]］】)）\ufe5e]{_GAP}\d+{_GAP}号"
    rf"|[{CJK}]{{2,14}}令第{_GAP}\d+{_GAP}号"
    r"|[DＤ][BＢ]\d+[/／][TＴ]\s?\d+[-－]\d{4}"
)
DOCUMENT_NUMBER = _NUMBER
_JOINER = re.compile(r"(?<=[会厅室局府行心院部委署司办）)])(?:和|会同|联合|牵头)")
_ORG_SUFFIX = (
    r"(?:委员会|办公厅|办公室|总局|政府|银行|分行|中心|分院|部|厅|局|委|署|司|办)(?![法理])"
)
_ORG = rf"[{CJK}（）()]{{2,30}}?{_ORG_SUFFIX}"
_ORG_NOTE = r"(?:[（(][^（）()]{1,12}[）)])?"  # a bracketed alias after a body name
_ORG_LIST = rf"{_ORG}{_ORG_NOTE}(?:\s*[、和与及]?\s*{_ORG}{_ORG_NOTE}){{0,24}}"
_EFFECTIVE = re.compile(
    rf"(?:(?:自|于|将于|从)\s*{date_pattern('a', iso=True)}\s*(?:起)?"
    rf"|{date_pattern('b', iso=True)}\s*起)"
    r"\s*(?:正式)?(?:开始)?(?P<verb>施行|实施|执行|生效|试行)"
    rf"|(?P<label>施行|实施|生效)(?:日期|时间)\s*(?:为|是|：|:)\s*{date_pattern('c', iso=True)}"
)
_EFFECTIVE_ON_ISSUE = re.compile(r"自(?P<event>印发|发布|公布)之日起(?:施行|实施|执行|生效)")
_EVENT_FIELD = {
    "印发": "issued_on",
    "颁布": "issued_on",
    "出台": "issued_on",
    "发布": "released_on",
    "公布": "promulgated_on",
}
# effect modality: cues in the clause before an effect or repeal statement
_PROPOSED_CUE = re.compile(r"拟|计划于|预计|暂定")
_DRAFT = re.compile(r"征求意见稿|草案|送审稿|讨论稿")
_CONDITION_CUE = re.compile(
    r"(?P<c>经[^。；，,]{1,30}?(?:批准|同意|审定|审议通过|备案)后"
    r"|待[^。；]{1,40}?后|(?:如|若(?!干)|一旦)[^。；，,《》]{1,30}?(?:的|时|后)(?=[，,])"
    r"|满足[^。；]{1,30}?(?:后|时)"
    r"|在[^。；]{1,30}?(?:条件下|前提下))"
)
_SELF_REFERENCE = re.compile(
    r"^(?:本|该|此|这一|新|修订后的|新修订的)?(?:实施)?"
    r"(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范|制度|计划|规划|准则"
    r"|规则|文件|政策|规程|目录|清单)?$"
)
# "…的通知 本办法自…": an explicit 本/该/此 reference closing the clause prefix
_EXPLICIT_SELF = re.compile(
    r"(?:^|的通知|的决定|的公告|如下|全文)本(?:实施)?(?:办法|规定|细则|通知|方案|标准|意见"
    r"|条例|决定|公告|指南|措施|规范|制度|计划|规划|准则|规则|文件|政策|规程|目录|清单)$"
)
_SELF_START = re.compile(
    r"^本(?:实施)?(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范"
    r"|制度|计划|规划|准则|规则|文件|政策|规程|目录|清单)"
)
# a clause opening with another document or version: 相关配套细则, 修订前的办法, 原办法
_OTHER_DOCUMENT = re.compile(
    rf"^[{CJK}]{{0,10}}?(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范"
    r"|制度|规则|文件|政策|规程)"
)
_CLAUSE_NOISE = re.compile(
    r"第[一二三四五六七八九十百零〇\d]+条|\s+|[“”\"'（）()]|(?:将|并|且|均|统一|正式|拟|计划|预计|于|暂定)+$"
)
# "自印发之日起施行有效期至…": the clause goes on after the commencement
_EFFECT_END = re.compile(r"(?:施行|实施|执行|生效|试行)$")
# "第五条自…起施行" speaks of the article; in "第五条 自…起施行" it is the number of the clause
_ARTICLE_ALONE = re.compile(r"第[一二三四五六七八九十百零〇\d]+[条款项章]$")
_BRACKETED = re.compile(r"[（(][^（）()]{0,40}[）)]")
# Round 7 (review): binding a clause to its subject.
# any 《…》, one character or more: a short title is still another document's
_ANY_TITLE = re.compile(r"《(?P<t>[^《》]{1,80})》")
_CLAUSE_EDGE = re.compile(
    r"《[^《》]{1,80}》|[（(][^（）()]{0,80}[）)]|(?P<edge>[，,：:\n。；！？])"
)
# a qualifier before a title that names a former or repealed version of it
_FORMER_BEFORE = re.compile(r"(?:原|旧|原来的?|修订前的?|(?:已|被)?废止的)\s*$")
# a clause naming its topic only by an anaphor: the referent is the nearest title
_ANAPHOR = re.compile(r"^(?:该|此|上述|前述|上列|所述|这一|这个|这份)")
# a clause about an attachment speaks about that attachment, not the subject
_ATTACHMENT = re.compile(r"^附件")
_BRACKET_NUMBER = re.compile(r"^\s*[（(](?P<n>[^（）()]{1,80})[）)]")
_SCOPE_EXCLUDED = re.compile(
    r"(?:不|不再)适用于(?P<x>[^。；;，,]{2,40})"
    r"|(?P<y>[^。；;，,：:《》\s]{2,30}?)不适用本(?:办法|规定|细则|方案|标准|意见|条例|通知)"
    r"|(?:[，,]\s*)(?:但|其中)?(?P<z>[^但。；;，,]{2,30}?)除外"
)
_PROVINCES = {
    "北京": "北京",
    "天津": "天津",
    "上海": "上海",
    "重庆": "重庆",
    "河北": "河北",
    "山西": "山西",
    "辽宁": "辽宁",
    "吉林": "吉林",
    "黑龙江": "黑龙江",
    "江苏": "江苏",
    "浙江": "浙江",
    "安徽": "安徽",
    "福建": "福建",
    "江西": "江西",
    "山东": "山东",
    "河南": "河南",
    "湖北": "湖北",
    "湖南": "湖南",
    "广东": "广东",
    "海南": "海南",
    "四川": "四川",
    "贵州": "贵州",
    "云南": "云南",
    "陕西": "陕西",
    "甘肃": "甘肃",
    "青海": "青海",
    "内蒙古": "内蒙古",
    "广西": "广西",
    "西藏": "西藏",
    "宁夏": "宁夏",
    "新疆": "新疆",
    "成都": "四川",
}
_NUMBER_PREFIX = {
    "川": "四川",
    "渝": "重庆",
    "黔": "贵州",
    "滇": "云南",
    "云": "云南",
    "粤": "广东",
    "京": "北京",
    "沪": "上海",
    "津": "天津",
    "冀": "河北",
    "晋": "山西",
    "辽": "辽宁",
    "吉": "吉林",
    "黑": "黑龙江",
    "苏": "江苏",
    "浙": "浙江",
    "皖": "安徽",
    "闽": "福建",
    "赣": "江西",
    "鲁": "山东",
    "豫": "河南",
    "鄂": "湖北",
    "湘": "湖南",
    "琼": "海南",
    "陕": "陕西",
    "甘": "甘肃",
    "青": "青海",
    "蒙": "内蒙古",
    "桂": "广西",
    "藏": "西藏",
    "宁": "宁夏",
    "新": "新疆",
    "DB51": "四川",
    "DB50": "重庆",
}
_VERSION = re.compile(
    r"[（(](?P<v>试行|暂行|征求意见稿|\d{4}年(?:修订)?版|修订版|\d{4}年本)[）)]|(?P<w>暂行)"
)
_NUM = r"\d{1,3}|[一二两三四五六七八九十]{1,3}"
# WP-POL (V4): the names a policy gives to its own term; whose term it is: ``terms.py``
_TERM = r"(?:有效(?:期限?|时间)|(?:试行|执行|施行|实施|适用)(?:期限?|时限))"
_TERM_NAME = re.compile(_TERM)
# "共", "定为", "为期": the words that make the number after them the whole term. "延长",
# "不超过", "约" change it: they are not here, see ``_UNREAD_TERM``.
_EQUALS = (
    r"(?>(?:(?:暂定|确定|设定|规定|核定|限定|暂|定|统一|均|仅|总共|一共|共计|总计|合计|共|计"
    r"|为期|为|是|即)\s*){0,4})"
)
_VALIDITY = re.compile(
    rf"(?:{_TERM}\s*{_EQUALS}[：:]?\s*(?:(?:自|从)[^，,。；;《》\n]{{1,20}}?起\s*(?:计算)?\s*[，,]?\s*)?"
    rf"|(?:试行|有效)(?=\s*{_EQUALS}(?:{_NUM})\s*(?:年|个月)))"
    rf"\s*{_EQUALS}(?:(?P<y>{_NUM})\s*年(?P<half>半)?)?\s*(?:零)?(?:(?P<m>{_NUM})\s*个(?:月)?)?"
)
# WP-POL (V2, V4): a term and a length in one clause, whatever stands between them. It is
# asked only where the patterns above read nothing, so that a wording they do not know leaves
# the end open and is never taken for "no term is stated". "有效期届满前六个月" and
# "有效期内每三年" speak of other lengths; the year of a date is not a length.
_LENGTH = (
    r"(?:(?<![\d〇零○一二三四五六七八九十百第每月])(?:\d{1,3}|[一二两三四五六七八九十百]{1,5}|[壹贰叁肆伍陆柒捌玖拾]{1,3}|数|若干)"
    r"\s*(?:周?年(?![度底末初])|个(?:半)?(?:月|季度)|天|日(?![起前后]))|半年)"
)
_EXTEND = r"(?:延长|顺延|延续|展期|续期)"
_OWN = "|".join(
    f"(?<=本{kind}{of})"
    for kind in ("办法", "规定", "细则", "通知", "方案", "标准", "意见", "条例", "措施", "政策")
    for of in ("", "的")
)
_UNREAD_TERM = re.compile(
    r"(?P<term>(?:有效|试行|执行|施行|实施|适用)(?:期限?|时限|时间|年限)"
    rf"|(?:{_OWN})(?:期限|年限))(?!\s*(?:届?满|到期|终止|结束)(?!\s*{_LENGTH})|\s*[内间])"
    rf"(?:[^，,。；;《》\n]{{0,30}}?起(?:计算)?\s*[，,])?[^，,。；;《》\n]{{0,30}}?"
    rf"(?:{_LENGTH}|(?:至|到)\s*{_WRITTEN_DATE})"
    r"|(?<!已)(?<!已经)(?P<verb>试行|有效|施行|执行|实施)\s*(?:[，,]\s*(?=为期))?"
    rf"[满共约为期达\s]{{0,4}}{_LENGTH}"
    r"(?=\s*(?:$|[。；;\n]|(?:后|[，,]\s*)?(?:自动|自行|自然|即行|即)?(?:失效|废止|终止|停止)))"
)
# "期满后自动延长两年": the end moves, by words that may stand far from the first term
# (each optional part starts at a word and keeps the space it took: long gaps cost nothing)
_EXTENDED = re.compile(
    rf"(?:{_TERM}\s*+)?(?:(?:期满|届满|到期|满)(?:之?后|以后|时)?+\s*+[，,]?+\s*+)?"
    r"(?:(?:自动|自行|再|予以|继续|均|统一|相应)\s*+){0,4}+"
    rf"{_EXTEND}\s*+(?:执行|施行|实施|试行|适用|有效)?+(?:期限?+)?+\s*+(?:至|到|为)?+\s*+"
    rf"(?:{_LENGTH}|{_WRITTEN_DATE})(?!\s*+的)"
)
_NOT_EXTENDED = re.compile(r"可|不|未|无|拟|是否|能否|需|申请|如|若|建议|计划")
_VALID_UNTIL = re.compile(
    rf"(?:{_TERM}(?:\s*+{_EXTEND})?|(?:试行|执行|施行|实施|适用|有效))"
    rf"\s*+[，,]?\s*+(?:至|到)\s*+{DATE}"
    rf"|(?:自|从)\s*+[\d{_CN_DIGIT}十年月日\s]{{8,24}}起?\s*+(?:至|到)\s*+{date_pattern('u')}\s*+止?\s*+"
    r"(?:期间|内)?\s*+(?:施行|实施|执行|试行|有效)"
)
# PI-2 (S1, S2): the same two statements with a date in any notation, or an end given by an
# event ("有效期至新规定出台之日止"). What follows shows that the statement ends there:
# "自2020年起执行新标准" and "有效期至2022年底的证书" are about something else.
_WRITTEN_EFFECTIVE = re.compile(
    rf"(?:(?:自|于|将于|从)\s*(?P<when>{_WRITTEN_DATE})\s*起?\s*(?:正式)?(?:开始)?"
    r"(?:施行|实施|执行|生效|试行)(?=\s*(?:$|[。；;，,、！!）)\n]|至|有效期))"
    rf"|(?:施行|实施|生效)(?:日期|时间)\s*(?:为|是|：|:)\s*(?P<other>{_WRITTEN_DATE}))"
)
_WRITTEN_UNTIL = re.compile(
    rf"{_TERM}\s*+(?:{_EXTEND}|为|是|：|:)?\s*+"
    rf"(?:{_NUMERAL}\s*+年\s*+[，,（(]?\s*+|(?:自|从)[^，,。；;《》\n]{{1,30}}?(?=至|到|截)"
    rf"|{_WRITTEN_DATE}\s*+起?\s*+)?"
    r"(?:截至|截止(?:日期)?(?:为|是|到|至|：|:)?|至|到(?!期))\s*"
    rf"(?>(?P<when>{_WRITTEN_DATE})|(?P<other>[^，,。；;《》\n]{{2,40}}?(?:之日|为止|止)))(?!\s*+的)"
)
_PAGE_PUBLISHED = re.compile(rf"发布时间[：:]\s*{ISO}")
_SIGNATURE_DATE = re.compile(rf"{DATE}(?=\s*(?:$|[{CJK}《]|（))")
# PI-2 (S4): bodies ``_ORG`` does not read, by the level and the kind of organ (省政府, 市委,
# 国办). They only let the date of an event be read; ``issuers`` is not taken from them.
# The list is atomic, so a long run of bodies is read in one way only.
_SHORT_BODY = r"(?:国务院|[中国省市县区州盟旗乡镇](?:政府|党委|委|办)(?![员会办]|公[厅室]))"
_EVENT_BODY = rf"(?:{_SHORT_BODY}|{_ORG}{_ORG_NOTE})"
_EVENT_BODIES = rf"(?>{_EVENT_BODY}(?:\s*[、和与及]\s*{_EVENT_BODY}){{0,24}})"
_NARRATIVE_ISSUE = re.compile(
    rf"{written_day()}\s*[，,]?\s*(?:(?P<issuer>{_ORG_LIST})|{_EVENT_BODIES})?\s*"
    rf"(?:等[\d一二三四五六七八九十]+(?:个)?部门(?:[（(][^）)]{{0,6}}[）)])?)?"
    rf"(?:联合|正式)?(?:公告)?(?P<verb>颁布|印发|发布|出台|公布)了?[^。《]{{0,24}}《(?P<t>[^《》]{{2,80}})》"
)
# PI-2 (S4): what precedes the date of an event that is only intended ("拟于", "计划",
# "拟由省政府于"). 模拟, 草拟, 拟定 and the noun in "该计划", "五年计划" are not intentions.
_PLANNED_EVENT = re.compile(
    r"(?:(?:(?<![模虚草])拟(?![定订])|(?<![该本此项年度作])计划|预计|预定|暂定|原定)"
    r"[^，,。；;：:！？\n《》]{0,20}|将(?:由[^，,。；;：:！？\n《》]{1,12})?(?:于|在)?\s*)$"
)
_ISSUER_VERB = re.compile(
    rf"(?P<issuer>{_ORG_LIST})(?:[^，。《》]{{0,24}}?)"
    rf"(?:联合)?(?:印发|制定|出台|修订|颁布|发布)了?(?:[^。《]{{0,6}})《(?P<t>[^《》]{{2,80}})》"
)
_HEADER_NOTICE = re.compile(r"关于(?:联合)?印发\s*《(?P<t>[^《》]{2,80})》")
_INTRODUCER = re.compile(r"(?:制定|印发|出台|颁布|发布|修订)了?[^。《]{0,24}$")
_LEAD_NOTICE = re.compile(r"(?:等[\d一二三四五六七八九十]+(?:个)?部门)?关于")
_SUBJECT_NOTICE = re.compile(
    r"(?:关于印发\s*|(?:制定|编制|起草|修订)了?)《(?P<t>[^《》]{2,80})》(?:的通知|[，,]?\s*现(?:予|将其)?印发)"
    r"|《(?P<t2>[^《》]{2,80})》[^。《]{0,20}?现(?:予|将其)?印发给你们"
)
_INTERPRETER = re.compile(rf"由(?P<x>{_ORG})(?:负责)?(?:归口和|归口)?解释|(?P<y>{_ORG})负责解释")
_SCOPE = re.compile(r"(?<![不再])适用于(?P<x>[^。；;]{2,60})")
_PRECEDENCE = re.compile(
    r"(?:与|同)(?P<other>[^。]{0,40}?)(?:规定)?不一致的[^。]{0,10}?以(?P<winner>[^。，,]{2,40}?)为准"
)
_PARTS = (
    r"第[一二三四五六七八九十百零〇\d]+[条款项](?:[、和及至]第?[一二三四五六七八九十百零〇\d]+[条款项])*"
    r"|中[^。；《》]{0,40}?(?:的规定|的条款|的内容|有关规定|相关规定)|(?:的)?(?:有关|相关)(?:规定|条款)"
)
# PI-2 (S4): "自省级平台建成之日起", "待新系统上线后", "在过渡期结束后" between the title
# and the verb. The opening word is required: without it the words after the title may
# be another subject ("《A》设定的优惠到期后废止"). "同时", "及时" … do not end an event.
_MOMENT = r"(?:之日起?|之时起?|以后|之后|后|(?<![同及按临暂届])时|起)"
_REPEAL_EVENT = (
    r"(?:自|从|待|在|于|俟)(?:《[^《》]{1,80}》|[^《》。；！？，,\n]){1,40}?"
    + _MOMENT
    + r"\s*[，,]?"
)
# possessive, as in the statements of an end above: neighbouring runs of spaces would be
# divided in every possible way
_REPEAL = re.compile(
    r"(?:原)?《(?P<t>[^《》]{2,80})》\s*+(?:[（(](?P<paren>[^（）()]{0,80})[）)])?\s*+"
    rf"(?P<parts>{_PARTS})?\s*+(?P<carved>除[^《》。；！？，,\n]{{1,60}}?外\s*+[，,]?\s*+)?"
    rf"(?:(?:已经?)?(?:自|从|于){written_day('r')}起?\s*+|(?P<event>{_REPEAL_EVENT})\s*+)?"
    r"(?:同时|即行|自行|一并|相应)?(?:予以)?(?P<verb>废止|失效|停止执行)"
)
# PI-2 (S3): a clause before the repeal that names a moment ("新系统上线后").
_MOMENT_CLAUSE = re.compile(rf"^(?P<c>.{{2,}}?(?:{_MOMENT}|届满|期满))$", re.DOTALL)
# connectives that end like a moment but name none
_CONNECTIVE = re.compile(
    r"(?:此|今|其|然|最|随|事|先|前)后|(?:从|自)?(?:此|今|即日)(?:以|之)?[后起]"
)
_PROCEDURE_DONE = re.compile(r"^经(?!.*(?:批准|同意|审定|审议通过|备案)后$)")
_SELF_EVENT = re.compile(
    r"(?:自|从|待|在|于|俟)?\s*(?P<who>本(?:实施)?(?:办法|规定|细则|通知|方案|标准|意见|条例|决定"
    r"|公告|指南|措施|规范|制度|计划|规划|准则|规则|文件|政策|规程|目录|清单)|《(?P<title>[^《》]+)》)?"
    r"\s*(?:正式)?(?P<event>施行|实施|执行|生效|印发|颁布|出台|发布|公布)的?"
    r"(?:(?:之日|当日|日|之时|时)起?|起|以后|之后|后|同时)"
)
_SELF_COMMENCES = re.compile(
    r"(?:本[^，,《》自于从]{1,8}|《(?P<title>[^《》]+)》)?\s*(?:自|于|将于|从)[^《》]{1,40}"
    r"(?:施行|实施|执行|生效|试行)"
)
# WP-POL (E1, E6): "《B》自2026年1月1日起施行" or "...起废止" next to "《A》同时废止"
_OTHER_DATED = re.compile(
    rf"(?:[^《》，,。；自从于]{{1,40}}?的\s*)?(?:原)?《(?P<title>[^《》]+)》[^《》]{{0,20}}?(?:自|从|于)\s*{written_day('q')}\s*起?\s*"
    r"(?:正式|同时|即行|自行|一并|予以|停止|终止|\s)*(?:(?P<ends>废止|失效|作废|执行(?<=停止执行)|执行(?<=终止执行))|施行|实施|执行|生效|试行)"
)
_MOMENT_DATE = re.compile(
    rf"(?:本[^自从于]{{1,8}})?\s*(?:自|从|于|在)?\s*{written_day('q')}\s*(?:[（(]含[^（）()]{{0,4}}[）)])?"
    r"\s*(?:[0零〇]\s*时|零点)?\s*(?:起|以后|之后|后)?"
)
_CLAUSE_LABEL = re.compile(
    r"^\s*(?:第[一二三四五六七八九十百零〇\d]+[条款项]|[（(]?[一二三四五六七八九十\d]+[）)、.．])\s*"
)
_CLAUSE = re.compile(r"(?:《[^《》]*》|[（(][^（）()]*[）)]|[^，,：:])+")
# PI-2 (S5): what a repeal leaves out. Only a clause next to the repeal belongs to it.
_CARVE_OUT = r"(?:除外|不在此限|不受此限)"
_EXCEPTION_AFTER = re.compile(
    rf"(?:\s*[，,]\s*(?P<same>(?:但是?[^。；！？]{{2,80}}?|[^。；！？，,]{{2,80}}?){_CARVE_OUT})"
    rf"|\s*。\s*(?P<next>(?:但是?|其中)[^。；！？]{{2,80}}?{_CARVE_OUT})"
    rf"|\s*[（(](?P<paren>[^（）()]{{2,80}}?{_CARVE_OUT})[）)])(?=\s*(?:[。；！？，,]|$))"
)
# "除...外" before the documents of a repeal, and each document it is said of but the last
_EXCEPTION_BEFORE = re.compile(r"(?P<x>除[^。；！？，,]{1,80}?外)\s*[，,]\s*")
_LISTED_AFTER = re.compile(r"原?《[^《》]+》\s*(?:[（(][^（）()]*[）)])?\s*[、和及与]\s*")
_INTERPRETATION = re.compile(r"解读|答记者问|问答")
_REPORT_CUE = re.compile(r"已于|已经|已被|据悉|日前|此前已|业已")
_TRANSITION = re.compile(
    r"仍(?:按|依照|按照|适用|执行)|继续(?:执行|适用|有效)|过渡期|此前已[^。]{0,30}?的"
)
_BASED_ON = re.compile(
    r"在[^。]{0,24}?《(?P<t>[^《》]{2,80})》\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?"
    r"[^。]{0,24}?基础上"
)
_REVISES = re.compile(r"(?:修订了|新修订的|修订后的)\s*《(?P<t>[^《》]{2,80})》")
_BASIS = re.compile(
    r"(?:根据|依据|按照|贯彻落实)[^。《，,；;]{0,30}?《(?P<t>[^《》]{2,80})》"
    r"\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?"
)
_CN_DIGITS = dict(zip("一二两三四五六七八九", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9), strict=True))
_CN_DIGITS["零"] = 0
_PROVINCIAL = re.compile(r"省|自治区|^(?:北京|上海|天津|重庆)市|^[^部]{2,8}厅$|四川|兵团")
_MUNICIPAL = re.compile(r"(?<!城)市(?!场)|州(?:人民)?政府|成都")
_NATIONAL = re.compile(
    r"^(?:国务院|中共中央|全国|国家|中国|海关总署)|部(?:办公厅)?$|总局$|总署$|国资委"
)
