"""The words with which Chinese policy documents speak about the day a policy takes effect.

The lists of what is harmless (``THING``, ``REST``, ``REASON``) are the closed ones: a
clause is left out only when it is recognised as being about something else. A wording
that is on no list is kept as not understood, so what a list lacks costs an answer and
never gives a day that is out of date (contract 3.6).
"""

from __future__ import annotations

import re

from app.policy_intelligence.commencement.plain import D, M
from app.policy_intelligence.commencement.tokens import GENRE

# --- taking effect, and changing that ----------------------------------------------- #
TAKE = r"(?:施行|实施|执行|生效|试行|适用(?!于|范围|对象|条件|情形|本|该|的)|启用|实行|起效)"
FIELD = (
    rf"(?:(?:新的?|具体的?|正式|开始|起始|原定?的?|首次|最终|最后|实际|确切|正确的?)*{TAKE}的?(?:起始|开始)?"
    r"(?:日期|时间|日子|日(?!起))|开始日期|起始日期)"
)
# what may stand between a name and its 施行日期 without naming another thing: 中所规定的
OF_IT = (
    r"(?:的|[中内里]|所|关于|有关|规定|载明|写明|列明|标明|注明|明确|确定|公布|设定|提出|作出|要求|通知"
    r"|印发|发布|文本|正文|原文|[载列定原其])+"
)
MOVE = (
    r"(?:延期|延迟|延缓|延后|延至|延到|推迟|推后|推延|推至|推到|顺延|缓期|后延|后移|挪|提前|提早"
    r"|[往向][后前]推|(?<![此之先日])[后前]推|缓(?=[至到])|前移|(?<!整)改期|改变|改动|变动|调整|变更|更改|更正|修改|更新|重新[^，]{0,4}(?:确定|明确|公布)"
    r"|(?<!整)改(?=[为至到自于在由订定成])|(?<=已)改(?![^，])|变为|调至|另定为|展期|→)"
)
HALT = (
    r"(?:暂缓|暂?不得(?=施行|实施|执行)|暂不|暂勿|暂时不|暂停|中止|缓(?=施|实|执|行)|搁置|叫停|停止(?=施行|实施|生效)"
    r"|推迟|延期)"
)
NO = (
    r"(?:不得|尚无|暂无|无(?![法论])|不会|不予|不宜|不能|不应|不可|不作|不做|不再|不|未曾|未|没有|无需|无须|并未|严禁"
    r"|禁止|切勿|勿)"
)
CHANGE = re.compile(
    rf"{MOVE}|{HALT}|有(?:所)?(?:变化?|调整)(?![^，])|{FIELD}(?:再|又)?延长(?=[至到])"
)
# 应在《A》施行后调整: the policy only tells when something else is done
TIMING = re.compile(rf"^(?:正式)?{TAKE}(?:之?[前后]|以后|期间)[^，]")
TIMED = re.compile(r"[在于待]$")
# verbs that also describe a revision of the text, which is not what is read here
REVISES = re.compile(r"重新公布|调整|变更|更改|更正|修改|更新")
# 《A》要求公示的收费标准, 自D起…: what follows is about that thing
THING_NAMED = re.compile(
    rf"^(?!是|为|系|作为|(?:正式)?{TAKE}(?:之?前|之?后|期间|的))(?!.*{D}).*的(?![^，]*(?:文件|制度|办法|规定|细则|条例|规则|规程)$)[^，的]{{1,10}}$"
)
# 施行日期: D
# 施行日期: D, 变更后: D
LABELLED = re.compile(
    rf"(?P<f>{FIELD}|(?:变更|调整|修改|更改|推迟|延期|提前|改)后(?:的?{FIELD})?)：(?={D})"
)
# 变更前: D, on a line of its own
FORMER_LINE = re.compile(
    rf"^(?:原(?:定|来)?(?:{FIELD})?|(?:变更|调整|修改|更改|推迟|延期|提前|改)前(?:的?{FIELD})?)[：为]?{D}[，；。]?$"
)
OF_TIME = re.compile(rf"{TAKE}|{D}|日期|时间")
TAKES = re.compile(TAKE)
# wording that is about a change even though no rule knows it
STIR = re.compile(
    r"延|缓|迟|推|顺|不具备|不满足|不符合|暂|止|停|改|调|变|更|移|提前|另行|另作|待|恢复|撤|取消|搁|尚未|未能|不再|最新"
    rf"|不按|无法|{NO}{TAKE}|{D}[^，]{{0,6}}{TAKE}"
)

# a sentence with the day that holds and one of these is about a change of that day;
# 废止 and 停止执行 are not among them: they end a policy
IN_DOUBT = re.compile(rf"{D}[^，]{{0,4}}(?:能否|是否)[^，]{{0,6}}{TAKE}")
# 规定的申报时间由D: the day of a thing that is named
OF_ANOTHER = re.compile(
    rf"[^，：{M[1:-1]}{D[1:-1]}该此新原前述的](?<!施行)(?<!实施)(?<!执行)(?<!生效)(?<!启用)(?<!实行)(?<!试行)"
    r"(?:时间|日期|期限)(?:原定|[由从自为于])*$"
)
TURNS = re.compile(
    rf"{IN_DOUBT.pattern}|{MOVE}|暂|推迟|延期|{NO}(?:会|于|在|按|自)|不再(?:{TAKE})?(?={D})|取消|有误|错误|笔误"
)

# not 施行后, 施行情况, 执行新的标准: the commencement itself
TAKES_ITSELF = re.compile(
    rf"(?<!标准)(?<!规定)(?<!要求)(?<!停止){TAKE}(?!之?[前后日]|以[前后来]|不久|情况|期间|工作|过程|效果|新|有关|相关)|{FIELD}"
)

UNSURE = re.compile(
    rf"何[日时]{TAKE}|能否[^，]{{0,6}}{TAKE}[^，]{{0,4}}(?:不确定|不明|未知|存疑)|(?:{TAKE}|{FIELD})[^，]{{0,4}}(?:再议|另议)"
    rf"|新的{TAKE}(?:日期|时间)|(?:未获?|没有)[^，]{{0,14}}(?:通过|批准|同意){TAKE}"
)
# 《A》的施行日期已不作数, 对《A》的施行, 要求缓一缓: the sentence is on nothing else
ON_ITS_DAY = re.compile(
    rf"{M}的?{FIELD}(?!期|之?[前后]|[已即将]*(?:临近|来临|至)|将近|在即|已?至|到来|见|详见)"
    rf"|{M}的?{TAKE}(?:一事)?，[^，]{{0,10}}(?:{MOVE}|{HALT}|缓)"
)

# --- the day stays ------------------------------------------------------------------ #
NOT_MOVED = re.compile(
    rf"{NO}(?:再次?|擅自|随意|自行|任意|单独|进行|作出?|做出?|任何|予以|得|在|存在|出现|同步|同时|一并|随之)*"
    rf"(?:{MOVE}|{HALT}|变化|变动|变)"
    rf"|(?:并未|并没有?|从未|尚未|未曾|未被|没有被?|并非)(?:再次?)?(?:{MOVE}|{HALT})"
    rf"|(?:不得|严禁|禁止|切勿)[^，]{{1,8}}?(?:{MOVE}|{HALT})"
    rf"|(?:不会|不应|不能|不)因[^，]{{1,16}}?(?:{MOVE}|{HALT})"
)
NOT_IN_TIME = re.compile(r"(?:无法|不能|难以|未能|不会|不宜|不便|不再|不)(?:按期|如期|按时|按原)")
STAYS = re.compile(
    rf"(?:恢复|重新|继续)执行|仍然?(?=[^，]{{0,6}}(?:{D}|{FIELD}|原定))|(?:{FIELD}|日期|时间)?(?:保持|维持)?"
    rf"(?:不变|照旧)|按计划|按期|如期|按时(?={TAKE})|照常(?={TAKE})"
    r"|(?:不|未)受(?:此|其|本次)?.{0,6}影响"
)
AS_FIRST_SET = re.compile(
    r"(?:恢复|维持|沿用|回到|仍?按照?|仍以|执行)(?:至|到|为)?原(?:来|先)?"
    rf"(?:定|规定|公布|确定)?的?(?:{FIELD}|日期|时间|计划)"
)
AS_PLANNED = re.compile(r"(?:按照?|仍|照|以|恢复[至到为]?)[^，]{0,2}原[^，]*$")

# --- no day is given
NOT_YET = re.compile(
    rf"(?:{HALT}|尚未|不予|不再|不|未|停止){TAKE}|(?:不具备|不满足|不符合){TAKE}条件|{TAKE}(?:工作)?(?:中止|暂停|搁置)"
)
ENDING = re.compile(
    rf"{TAKE}期|废止|撤销|取消|失效|作废|停止执行|不再执行|终止|不再有效|届满|有效期"
)
TAKES_BACK = r"(?:取消|撤销)"
# what is taken back in 取消《A》D的施行安排, as it follows the name
DAY_SET = (
    rf"(?:{D}?的?(?:{FIELD}|{TAKE}安排)|{D}起?{TAKE}的(?:安排|计划|决定|规定)|的{TAKE}(?=，|$))"
)
DAY_DROPPED = re.compile(
    rf"(?:{FIELD}|{TAKE}安排)[^，]{{0,4}}(?:作废|取消|失效|撤销|不再(?:适用|执行|有效))"
    rf"|(?<!自)(?<!从)(?<!于){D}(?:即|同时|随之)?(?:不再作为|作废|取消)"
    rf"|^(?:不再|停止)(?:执行|适用|采用|沿用)(?:原[定先来]?的?)?{D}$"
    rf"|{TAKE}的(?:安排|规定)(?:即|同时|随之)?(?:作废|取消|废止|停止执行|不再执行)|{TAKES_BACK}{DAY_SET}"
    rf"|(?:不再|停止)(?:执行|适用|沿用|采用|按照?)原[^，]{{0,3}}(?:{FIELD}|日期|时间)"
)
# 《A》延期施行, 时间为D: the day of the change that was just stated
ITS_DAY = re.compile(
    rf"^(?:具体|新的?|其|(?:更改|修改|变更|调整|改|延期|推迟|提前)后的?|应当?|更正)*(?:的?(?:日期|时间))?(?:定为|为|是|：)(?={D})"
)
# 《A》D施行的安排取消, behind "D施行"
PLAN_DROPPED = re.compile(r"^的?(?:安排|计划|决定)(?:即|同时)?(?:取消|作废|撤销|不再执行)")
# 此前延期通知不再执行, 取消此前延期安排: an earlier change is taken back, by no title
_EARLIER = r"(?:此前|之前|先前|前期|上次|前次|前述|上述|有关|相关|原有?|该)"
_CHANGE_ACT = rf"(?:{MOVE}|{HALT})[^，]{{0,6}}(?:通知|公告|决定|通告|文件|安排)"
# 取消推迟施行《A》的决定
CHANGE_WITHDRAWN = re.compile(
    rf"(?:撤销|取消|撤回|废止|收回)[^，、和与及]{{0,6}}?(?:{MOVE}|{HALT}){TAKE}?$"
)
TAKEN_BACK = re.compile(
    rf"^(?:将|对)?{_EARLIER}+的?[^，]{{0,6}}{_CHANGE_ACT}[^，]{{0,6}}"
    r"(?:不再执行|停止执行|废止|作废|撤销|取消|失效|不再有效|终止)"
    rf"|(?:取消|撤销|废止|停止执行|不再执行|收回){_EARLIER}+的?[^，]{{0,6}}{_CHANGE_ACT}"
)
# 此前已将《A》延期至D: what was decided before, not what is decided now
PAST = re.compile(
    rf"(?:(?<!现)发文(?=将|把|对|决定)|^后(?![延移推])(?:来|又|再|经[^，]*)?(?={MOVE})|此前|之前|先前|早前|前期|前次|上次|上一次|(?<!首)第一次|(?<!未)曾经?|已于)"
)
# 现延期至D, 本次再延至D: what is decided now
NOW = re.compile(
    rf"^(?:但|而|并)?(?:现(?!行|有|予?以?(?:公告|公布|通告|通知|印发|发布))|本次|此次|这次|今(?!年|后)|(?:再次?|继续|进一步|又)(?={MOVE}))"
    rf"|^经[^，]{{0,10}}(?:研究|同意|批准)(?:决定)?(?={MOVE})"
    rf"|^(?:经研究)?决定(?:将其?|对其)?(?:第[二三四五]次|再次?|继续|进一步)(?={MOVE})"
)
# behind a sentence that gives a day: 现将该日期调整为D
THAT_DAY = re.compile(rf"^(?:现|决定|将|把|对)*(?:该|此|上述|前述|这一)(?:{FIELD}|日期|时间)")
LEFT_OPEN = re.compile(
    rf"(?:日期|时间|{TAKE})[^，]{{0,12}}"
    r"(?:另行(?!为)|另作|另定(?!为)|待定|未定|再行|再定|以(?!(?:本|此|这)次?(?:通知|公告|决定|通告|函))[^，\ue800-\uefff]{1,15}为准|待[^，]{2,})"
    rf"|何时(?:起|开始|正式)*{TAKE}"
    r"|(?<!不)(?<!不再)(?<!不予)(?<!无需)(?:另行|再行)[^，]{0,4}?(?:通知|公布|公告|确定|明确|发布|安排)"
    rf"|^待[^，]{{2,}}?(?:后|时)(?:再|另|方|才|确定|公布|{TAKE})"
)
# 施行日期以《通知》为准
BY_ANOTHER = re.compile(rf"以({M})[^，]{{0,12}}为准")
# 分步施行, 自D起全面施行: no one day for the whole
IN_STEPS = re.compile(
    rf"(?:分[一二两三四五六\d]+个?(?:批|步|期|阶段)次?|分步骤?|分批次?|分阶段|分期|分类|逐步|全面|率先|先行){TAKE}"
)
AFTER_EVENT = re.compile(
    r"(?:待|等|在|自|至|到|于)(?!(?:印发|发布|公布|下发|颁布|签发)之日)"
    r"[^，]{1,24}?(?:后|之后|之日起?|时)"
    rf"(?:再|方可|才|正式|开始)*{TAKE}"
)
PERIOD = re.compile(r"(?:\d+|[一二三四五六七八九十两半]+)个?(?:月|年|天|日|周)")

# --- how far the sentence stands behind it
# 如经批准, 须经县政府批准后方可执行
ON_APPROVAL = (
    r"^(?:如果?|若|倘若?|假[如若]|要是|只要|只有|除非|一旦|待)[^，]{0,10}(?:批准|同意|通过|审定)"
    r"(?!后?(?:再|另行)?(?:确定|明确|公布|通知|公告))|一经[^，]{0,10}(?:批准|同意|通过|审定)"
    r"|(?:须|需|待)(?:经|报|由)[^，]{0,10}(?:批准|同意|审定|审议|审议通过)"
    r"后?(?:方可|方能|才能|才可|再|另行|执行|施行|实施|公布|生效|$)"
    r"|(?:意见|方案|建议|请示|提案|设想)[^，]{0,4}待[^，]{0,10}(?:确认|批准|同意|审定|审批|审议|研究)"
    r"|^(?![^，]*(?:日期|时间))[^，]*(?:没有|未)[^，]{0,3}(?:作出|做出|形成)[^，]{0,4}决定"
)
AWAITS = re.compile(ON_APPROVAL)
PLANNED = re.compile(
    rf"{ON_APPROVAL}|(?:若|如果?|倘若|假如)(?:再|也|均)?{MOVE}[至到]|以[^，]*为由|不排除|与否|可否|能不能|是不是|会不会|否定意见|(?:强烈|再三|多次)要求|听取[^，]*汇报|开展[^，]*(?:审核|审查|论证|评估)|误(?:以为|认为)|评估|会商|商讨|磋商|否决|征集对|倾向于?|可行性|要求[^，]{0,6}(?:论证|研究)|形成[^，]{0,4}报告|动议|(?:公开|举行|组织|召开)听证|退回|依据不足|"
    r"(?<!原)拟(?!定|订|合|[^，]*安排[^，]{0,4}(?:取消|作废|撤销))|建议|征求意见|意见征集(?!时间)|请示|呼吁|提议|倡议|希望|是否|能否"
    r"|(?:不|未|不予|未予|没有)(?:同意|批准|通过)(?!前)"
    rf"|(?:提出|主张|反映)(?=[^，]{{0,4}}(?:{MOVE}|{HALT}))"
    r"|(?:提交|提出|反馈|报送|征集)[^，]*意见|有无[^，]{0,4}意见"
    r"|正在?(?:研究|论证|考虑|酝酿|讨论|审核|审查|协商|走[^，]{0,4}程序|履行[^，]{0,6}程序)|走程序|(?:尚|仍|还)[需须待][^，]{0,6}(?:报批|审批|批准|审议|审定|履行|研究|论证|协商)|有待[^，]{0,4}(?:审|批|研究|论证)|起草|草拟|(?:听取|征询)[^，]{0,6}意见|准备(?=[^，]{0,3}[将把对])|(?:予以?|进行|正在)公示|公示期[为自一二三五七十\d]"
    rf"|(?:申请|请求|恳请|提请)(?=[^，]{{0,8}}?(?:将|把|对|{MOVE}|{HALT}))|的(?:申请|请求|诉求|动议|提案)"
)
# 根据各方建议, 经征求意见: what was asked for is over, and something was decided
CONSULTED = re.compile(
    r"^(?:根据|按照?|经|鉴于|结合|采纳|应|因|在)[^，]*(?:建议|征求意见|(?:征求|听取|征询|吸收)[^，]{0,6}意见|请示)的?(?:后|情况|基础上|结果)?$"
)
# behind a change that is already stated, only these make it a proposal
PROPOSED_BEHIND = re.compile(
    rf"{ON_APPROVAL}|"
    r"正在公示|公示(?:期|期满|结束|完成)后[，再]?(?:报|按|由)|建议|征求意见|意见征集(?!时间)|请示|提议|动议|草案|意见稿"
    r"|(?:不|未|没有)[予获经]?(?:同意|批准|通过|采纳)(?!前)"
)
# 此前的征求意见公告同时废止, 相关建议可向我局反映, 新的施行日期须报市政府审定: not about it
NOT_ABOUT_IT = re.compile(
    r"^(?:(?:此|之|先|早)前|前期|相关|有关|涉及|配套|未尽|其他|[^，]*其[他它]|如对|对执行)"
    r"|^(?:新的?|具体的?|最终的?|调整后的?|恢复)[^，]{0,6}(?:日期|时间)[^，]{0,3}(?:须|需|待|尚|由|将|另)"
)
# 改自D起施行, 仅为初步设想; 改自D起施行, 尚未最终确定
UNCERTAIN = re.compile(
    r"(?:期盼|盼望|期待|愿望|设想|意向|想法|打算|构想|动向)(?:而已|阶段)?$|(?:未|没有?|尚无)[^，]{0,5}(?:确定|定论|敲定|定案|决定|定稿)$"
    rf"|(?:未|待)定$|初步(?:意见|考虑|方案|安排)|(?:用|草|初)稿|^(?:{M}|[该此][^，]{{0,4}}?|尚|还|仍|目前|但)*有?[待需须][^，]{{0,8}}审[批议定核查]$|审查意见|不代表|酝酿|(?:尚|还|仍)处[在于]|不再(?:推进|考虑|研究)|不作为(?:执行|正式)"
)
OF_THE_DAY = re.compile(r"日期|时间|时限|何时|多久")
# 延期至D施行, 系误传 / 等批复后再公布 / 须经会议通过: a clause without a subject of its own
# says of the change itself what it is, or what it still waits for
SAYS_OF_IT = re.compile(
    r"^(?:实|纯|均|都|只|并|仅|确|这|那|也|或|可能|应该?|显|现)*(?:系|属于?|是(?!否)|非|无据"
    r"|为(?=[^，]*(?:信息|言论|传言|意见|设想|方案|说法|内容|误|谣|愿望|想法)))"
)
WAITS_FOR = re.compile(
    r"^(?:但|还|尚|仍|现|目前|须|需|应当?|必须|只有)*[等待](?!遇)[^，]*(?:后|时|再|才|方)"
    r"|^(?:但|还|尚|仍|必|也|最终|正式)*(?:[须需应][^，]{0,3}?(?:经|由|报|提交|取得|获得|满足|具备)|要[经报])"
)
# 司法局提出反对, 条件并不成熟: a clause behind the change may take it back in any words. So the
# change is relied on only when each clause behind it is one that the rules know to be harmless
REJECTS = re.compile(
    r"反对|拒绝|搁置|谣|讹|撤回|作罢|驳回|分歧|不妥|不实|不成立|否决|否定|失实|捏造"
)
LEAVES_OPEN = re.compile(r"[不未没无非待]|困难|[能是可]否|取决于|可能")
FOLLOWS = re.compile(
    rf"^(?:也|均|都|并|现|特|故|则|同时|届时|期间)*(?:请|望|敬|如|届时|另行|由此|有效期|经(?!查|核实|了解)|为[^，]*(?:留|提供|做好|确保))|^现|^期间|^{TAKE}"
    rf"|^(?:延期|{MOVE})|有效期|此前|此后|之前|之后|届时|配套|准备|宣传|培训|过渡|改造|衔接|解释|解读|施工|发布会|巡查|加强|组织|联系|附件"
)
NOT_THE_CHANGE = re.compile(
    rf"[{M[1:-1]}{D[1:-1]}]|不再|不变|未变|不受|不涉及|不影响|不同步|不一致|无关|无需|无须|原|因|不得|不予受理"
    r"|条件成熟|照常|^(?:其[他它余]|相关|有关|涉及)|可以|费用|期[内间]|的(?:单位|企业|市场|经营者|开办者|群众|个人|人员|机构)|^(?:各|任何|经营者提出)|监管|办理|咨询|疑问|不便|不明|未尽"
)
# …延期至D施行, 该方案有待审批: a clause that takes up what was stated
REFERS_BACK = re.compile(
    r"^(?:(?:该|此|上述|以上|前述|这)(?!前|后|次|外)|(?:目前|现阶段|暂时|现)?(?:(?:仅仅?|只|尚)[是为属系处在有未需须待]|[还仍][处在有未需须待])(?![^，]{1,6}的配套))"
)
SETTLED = re.compile(
    r"执行|告知|转告|遵照|落实|知照|周知|公告|通知|批准|同意|决定|通过|办理|生效|印发|发布"
)
# 变更理由如下: 部分企业建议…
GROUNDS = re.compile(r"(?:理由|原因|依据|背景)(?:如下|是|为|在于|包括|$)")
# 现将推迟施行的初步方案公布如下: what it is follows
OUTLINE = re.compile(r"(?:方案|设想|打算|考虑)[^，]{0,4}(?:如下|公布|公示)$")
# 现公开征求意见: what the text goes on to say is what is asked about
CONSULTS = re.compile(r"(?:征求|听取|征询|征集)[^，]{0,8}意见|意见征集|意见稿|公示")
# 本方案稿向社会公开: all that the document says is proposed
IS_A_DRAFT = re.compile(
    r"本(?:方案|公告|通知|决定|文件)?(?:稿|草案)|(?:以下|现将|下列|附)[^，。；\n]{0,10}(?:稿|草案)[：:]|本(?:方案|公告|通知|决定|文件)[^，。\n]{0,6}征[求集]意见"
    r"|公示内容[：:]|公示期(?!满|结束|内无|间无)[^。\n]{0,10}(?:异议|意见|反映)"
    r"|^[^，。\n]{2,40}（(?:稿|草案|征求意见稿|讨论稿|送审稿|公示稿)）$",
    re.MULTILINE,
)
DRAFT = re.compile(r"意见稿|草案|送审稿")
# 关于推迟施行《A》的公告(征求意见稿)
NOTED_AS_DRAFT = re.compile(r"(?:公告|通知|决定|方案|通告|函)[（(][^（）()]{0,6}(?:稿|草案)[）)]")
# 为做好《A》延期施行的准备
IN_ORDER_TO = re.compile(r"^为(?:了|做好|确保|保障|便于|配合)")
# 我局此前拟…, 现确定自D起施行
FROM_NOW = re.compile(r"^(?:经[^，]*)?现(?:予以?|正式|最终)?(?:决定|确定|明确|定|改|将)")
GRACE = re.compile(r"(?:过渡|宽限|缓冲)期")
# governs only the clause it stands in; a day given with it is not an exact day
TENTATIVE = re.compile(
    r"(?<!原)拟(?!定|订|合|[^，]*安排[^，]{0,4}(?:取消|作废|撤销))|考虑(?!到)|或将|可能|有望|预计|暂定|初步|争取"
    rf"|(?<!原)计划(?=于|在|将|从|自|对|把|{MOVE}|{HALT}|{TAKE})"
)
DECIDED = re.compile(
    r"(?<!不予)(?<![不未])(?<![不未]获)(?<!没有)(?<!未作)(?<!未做)(?:决定|同意|批准|审定|审议通过|获通过)|现将|现对|现就"
    r"|现(?:予以?|正式|最终)?(?:确定|明确|定于|定为|改为|调整为)"
)
# 待市政府批准后, 请市政府决定, 批准前, 以正式决定为准: decided by someone, at some time
YET_TO_DECIDE = re.compile(
    r"(?:(?:报请?|提请|呈|等|请)(?<!已报)(?<!已呈)|待|尚需|仍需|还需|需要?|须|未经|如果?|若|可否)"
    r"[^，；。已]{0,12}$"
)
# 是否延至D, 由市政府决定
LEFT_TO = re.compile(r"由[^，]*$")
# 推迟至D施行一事, 推迟至D施行的方案: a change that is spoken of, not made
STILL = re.compile(
    rf"仍(?:然|旧)?(?:自|从|于|按照?)(?:{D}|原(?:定|来|先)?的?(?:{FIELD}|日期|时间|计划))"
    rf"|(?:暂不|决定不|议定不)(?:再|作|做|予)?{MOVE}"
    r"|(?:并无|没有|并未|未)(?:发生|作出?|任何)*(?:变化|变动|改变)$"
)
SPOKEN_OF = re.compile(
    rf"^(?:关于|对于|就){M}(?:的施行)?{MOVE}[至到]{D}起?{TAKE}(?:，|$)|{MOVE}[^，]*?(?:一事|的?(?:事项|事宜|事情|问题|方案|设想|计划|打算|意见|说法|消息|报道|传言|可能性?|必要性?))"
    r"(?!如下|的?(?:公告|通知|决定|批复))"
)
# 延至D施行尚需报批: what follows in the clause may undo what it says
ON_A_DAY = re.compile(rf"(?P<day>{D})(?:起|开始|正式|后|之日)*{TAKE}(?P<rest>[^，。；：]*)")
ENDS_THERE = re.compile(
    rf"$|不变|日期|的?{M}|的(?:文件|政策|规定|时间|(?:通知|公告|决定)(?=$|已?经?(?:批准|作出|[印下]?发|公布)|经))|[后外]|(?:修改|调整|变更|更正|改)为|[和及、]|与(?!否)"
)
# what may stand between a body and the policy whose commencement it changes
_LEADS_IN = re.compile(
    rf"决定|授权|宣布|同意|批准|批复|确定|明确|规定|通知|公告|发文|印发|公布|发布|制定|出台|转发|给予|{MOVE}|{HALT}|{TAKE}|{D}"
    r"|恢复|取消|撤销|延长|结束|调整|修改|原定|定于|配套|现行|前述|上述|涉及|文件|附件|正式|开始|因故|一并|统一"
    r"|再次|继续|进一步|前期|此前|日前|近日|上次|本次|此次|经研究|研究|关于|一是|二是|三是|[一二三四五六七八九十\d]+[月日、.]?"
    r"|[将把对就由经于自从已曾现兹再又原请仅的、中该本我各起在按和与及并特因拟初至到了且往]"
)
_BODY_ENDS = re.compile(r"中心|机构|单位|会议|[省市县区旗盟州镇乡局厅委部院府办室会处站队司社]")
_BODY_NAME = re.compile(r"[一-鿿]{0,14}")


def _only_bodies(text: str) -> bool:
    """县政府市场监管局: nothing but the names of bodies; split, as a nested pattern is slow."""

    *names, rest = _BODY_ENDS.split(text)
    return rest == "" and all(map(_BODY_NAME.fullmatch, names))


def names_bodies(text: str) -> bool:
    return _only_bodies(text)


# 有代表提出, 将《A》…; 县政府提出, … is for the other rules to read
_OTHERS_SAY = re.compile(
    rf"(?:^|[。；\n：])([^，。；：\n《{M[1:-1]}]{{2,16}}?)(?:提出|提议|认为|要求|反映|建议|表示|声称|称|呼吁|希望|主张|请求|询问)[，：]"
    rf"(?=[^，。；]{{0,4}}{M})"
)
_BODY_SPEAKS = re.compile(
    r"我[局委厅办市县区]|本[局委厅办]|会议|政府|党|市长|县长|局长|区长|主任|通知|文件|领导"
)


def put_forward(shape: str) -> bool:
    """有代表提出, 将《A》延期至D施行: it is what somebody without the say asks for."""

    if APPROVED.search(shape):
        return False
    said_by = _OTHERS_SAY.search(shape)
    if said_by is None or _BODY_SPEAKS.search(said_by[1]):
        return False
    return not _only_bodies(said_by[1])


def harmless(clause: str) -> bool:
    """推迟至D施行, 请做好宣传: whether a clause behind the change surely leaves it as it is."""

    if clause == "" or NOT_THE_CHANGE.search(clause):
        return REJECTS.search(clause) is None
    known = FOLLOWS.search(clause) or SETTLED.search(clause)
    return known is not None and not (REJECTS.search(clause) or LEAVES_OPEN.search(clause))


def leads_in(lead: str) -> bool:
    """市政府决定将《A》…, not 不排除将《A》… or 有单位宣称《A》…."""

    return _only_bodies(_LEADS_IN.sub("", lead))


# what may stand between the policy, or its 施行日期, and 延期至D
_ADVERBS = re.compile(
    rf"均|都|亦|也|相应|随之|同步|同时|一[同并起]|最终|最后|统一|[往向][后前]|作出|作|予以|进行|适当|需|应|工作|安排"
    rf"|期限?|等?[两二三四五六七八九十\d]*[份个项](?:文件)?|等|[及和]?其?配套[^，]{{0,6}}|暂|第[^，]{{1,4}}(?:[次条款项]|部分)"
    rf"|部分|日期|时间|来|较|比|因此|而是|的|{D}"
)
TO_A_DAY = re.compile(rf"^[至到为]{D}(?:起|正式)*(?:{TAKE})?")
_MOVED_TO = re.compile(rf"^(?P<between>[^，：]*?){MOVE}[至到为]?(?P<day>{D})")


def moved_by_unknown(clause: str) -> str | None:
    """The day of 并无可能延期至D: words stand before the change that no rule knows."""

    found = _MOVED_TO.match(clause)
    if found is None:
        return None
    between = _LEADS_IN.sub("", _ADVERBS.sub("", re.sub(FIELD, "", found["between"])))
    return None if _only_bodies(between) else found["day"]


NOT_DECIDED = re.compile(
    r"^(?:(?:正式)?(?:作出|做出|公布|发布|下达|印发|施行|实施|生效)?(?:之?前|以前|后另)|为准|权)"
    r"|^不(?!再|实行)|^后(?!，)(?=再|方|才|另|即|执行|公布|发布|施行|实施|生效)"
)
DECIDED_BY = re.compile(r"(?<![未待需须])(?:经|获)[^，；。]*$")  # 经征求意见并报市政府批准
# 自D起施行, 其他条款自D起施行
OTHERS_APART = re.compile(rf"其[他它余](?:条款?|内容|规定|部分|事项|条文|章节)[^，]{{0,6}}{D}")
# 市政府已同意上述安排, 请遵照执行: what was only proposed holds after all
CARRIED_OUT = re.compile(
    r"(?:已|业|现)(?:经|获|予)*[^，]{0,10}(?:批准|同意|通过|审定|公布)|(?:遵照|按此|照此|贯彻)执行"
    r"|按照?(?:上述|此|该|以上|前述)[^，]{0,8}执行"
)
# 自D起施行, 其他条款不变: so this is what the document changes
OTHERS_STAY = re.compile(
    r"(?:其[他它余]|除此(?:之外|以外)?)[^，。；]{0,14}?"
    r"(?:不变|不[作做予][^，。；]{0,6}(?:调整|变动|变更|修改)|继续有效|照旧|仍?按照?原[^，。；]{0,8}执行)"
)
# 同意, 具体日期由…确定: an answer to what was asked for
GRANTED = re.compile(r"(?:^|，)(?:现|原则上?|基本)*同意(?=[，。]|$|你|所请|该)")
ASKED_FOR = re.compile(r"(?:请示|申请|建议|报告)$")
# 2024年1月1日至D前按现行规定执行: when the rules that hold now apply
OTHER_RULES = re.compile(
    r"(?:按照?|依照|适用|执行)(?:现行|现有|原有?|旧|此前|老)的?(?:有关|相关)?(?:规定|办法|标准|政策|制度)"
)
SUPPLEMENT = re.compile(
    r"(?:补充|更正|勘误)[^，。]{0,6}(?:通知|公告|决定|通告|函|规定|说明|意见)?$"
)
APPROVED = re.compile(
    r"(?<!不)(?<!未)(?<!不予)(?<!未予)(?<!未获)(?<!没有)(?:同意|批准|审议通过|通过了|采纳)"
)
# 正在研究调整施行日期, 在新的日期公布前暂不施行
MEANWHILE_NOT = re.compile(rf"(?:暂不|不再|不予|先不)[^，]{{0,3}}{TAKE}")
PERMITTED = re.compile(
    rf"(?:可以?|确需|需要|如需|应当?报批)[^，]{{0,6}}{MOVE}|{MOVE}[^，]{{0,20}}的$"
)
IN_PRINCIPLE = re.compile(rf"原则上(?!{NO})")
# 恢复为D
RESTORED = re.compile(
    rf"恢复(?:施行|实施|生效)(?!日期|时间)|恢复(?:至|到|为|按照?|于|自|从|执行)*(?={D})"
)
IF = re.compile(r"^(?:如果?(?!期|下|实|何)|若(?!干)|一旦|倘若|假如|遇)")
IN_CASE = re.compile(rf"(?:如|若|倘若?|万一)(?:确?[有需遇]|因)[^，]*(?:{MOVE}|{HALT})")
DENIED = re.compile(
    rf"系(?:伪造|虚假)|^原(?:计划|拟|打算|准备).*，[^，]*(?:不再|取消|放弃|终止|停止){MOVE}|"
    rf"(?:未|没有|尚无)曾?(?:收到|接到|出台|发布|下发|印发|作出)[^，]*(?:{MOVE}|{HALT})[^，]*(?:通知|决定|公告|文件|要求)"
    rf"(?!.*(?:{MOVE}|{HALT}|{D}))|"
    rf"(?:申请|请求|建议|提出|提议|要求)[^，]*(?:{MOVE}|{HALT})[^，]*，[^，]{{0,8}}?"
    r"(?:未予?|不予?|未获|没有)(?:批准|同意|采纳|支持|受理)|"
    r"系不实|与(?:事实|实际)(?:情况)?不符|(?:不实|虚假)(?:信息|消息|传言|报道|言论|说法)|谣言|不属实|误传|辟谣"
    r"|(?:不是|并非)(?:事实|真的)|(?:传言|说法|消息|信息|报道|内容)[^，]{0,4}(?:不实|失实|有误)"
)
HEARSAY = re.compile(
    r"据[^，]{0,12}(?:报道|消息|悉|了解|介绍|透露)|网传|媒体(?:称|报道|披露)|有消息"
)
REPORT_TITLE = re.compile(r"解读|问答|答记者问|报道|新闻|快讯|媒体")
ALREADY = re.compile(rf"已经?(?:再次|正式|全部|决定)?(?:{MOVE}|{HALT})")

# --- what a clause is about --------------------------------------------------------- #
PART = re.compile(
    r"第[一二三四五六七八九十百零〇\d]+(?:章|节|条|款|项)|附[件表录则]|^的?所附[^，]{1,10}?(?=[自从于推延暂]|$)"
    r"|^(?![及和与、])[^，]{1,12}(?:标准表|价目表|对照表|目录|名录|清单|示意图)(?=[自从于推延暂]|$)"
    r"|[^，]一[条款项章节](?=[自从于推延暂]|$)"
    r"|(?:部分|个别|有关|相关|上述|其中的?)(?:条款|内容|规定|章节|条文|事项)|条款"
    r"|(?:关于|有关|涉及)[^，]*的(?:要求|规定|内容|条文)"
)
# 《A》中关于名录动态调整的规定
PART_NAMED = re.compile(
    rf"^[中内里]?的?(?:关于|有关|涉及)(?![^，]*{TAKE})[^，]*的(?:要求|规定|内容|条文|条款)(?=$|[自从于推延暂])"
)
ARTICLE = re.compile(r"第[一二三四五六七八九十百零〇\d]+条")
AGAIN = re.compile(r"再次|再度|第[二三四]次|进一步|继续(?:延|推)|又(?=延|推|改|调)")
# 第十条规定的施行日期, 第十条中的"自D起施行": the clause that sets the day of the whole
# 对《A》第十条予以修改, 将施行日期改为D: its clause on the day, not a part of it
ITS_CLAUSE = re.compile(
    r"(?<=[\ue000-\ue7ff])的?第[一二三四五六七八九十百零〇\d]+(?:条|部分)"
    rf"(?:予以|进行|作出?|做出?)(?:修改|调整|修订)，(?=[将把]?{FIELD}(?:由{D})?{MOVE})"
)
# 原定D施行, 后调整为D, 现再调整为D: the day given up now is the one in between
IN_BETWEEN = re.compile(
    rf"，(?:后来?|随后|此后|之后|又|曾)(?:又|再|曾|经[^，]{{0,12}}?)?(?:{MOVE})[^，由从]{{0,6}}?({D})[^，]{{0,4}}"
    rf"(?=，(?:现|本次|此次|今)[^，]{{0,12}}(?:{MOVE})[^，]*{D})"
)
# 施行日期已由《通知》调整为D
BY_WHOM = re.compile(rf"({FIELD}已经?)由[\ue000-\ue7ff](?={MOVE})")
# 关于《A》何时施行的问题
WHEN_IT_TAKES = re.compile(
    rf"(?<=[\ue000-\ue7ff])的?(?:何时|什么时候)(?:正式)?{TAKE}(?=的(?:问题|事宜|事项))"
)
# 推迟至D施行, 施行日期…推迟至D
MOVES_IT = re.compile(
    rf"(?:{MOVE})[至到]?(?:自|从)?{D}起?(?:正式|开始)?(?:施行|实施|生效)|{FIELD}[^，]{{0,8}}(?:{MOVE})[至到为]?{D}"
)
# 《A》实施细则: another document
ITS_RULES = re.compile(rf"[\ue000-\ue7ff]的?(?:配套|实施)?[^，\ue000-\uf8ff]{{0,6}}{GENRE}")
# D《A》暂不施行
NOT_THEN = re.compile(rf"^[^，]{{0,4}}(?:暂不|暂缓|暂停|尚不|(?<!再)不(?:能|会|予)?){TAKE}")
# 以下列日期为准, then D
SEE_BELOW = re.compile(rf"以(?:下列|如下|以下|下述)(?:{FIELD}|日期|时间)为准：?(?={D})")
# 《通知》所称另行通知的施行日期
AS_TOLD = re.compile(rf"(?:所称|所指|提到)的?(?:另行|再行)(?:通知|公布|明确|确定)的(?={FIELD})")
# D至D期间仍执行原办法: what holds until then
MEANWHILE = re.compile(
    rf"，(?:自|从|在)?{D}起?至{D}(?:期间|止)?(?:仍|继续|暂|按|执行|沿用|适用|过渡)[^，]*"
)
# 此前两次推迟
TIMES = re.compile(
    rf"(此前|之前|先前|前期|(?<!未)已经?|(?<!未)曾经?)(?:已经?|曾经?)?[两二三四多]次(?={MOVE}|{HALT})"
)
# 较原定日期推迟六个月
COMPARED = re.compile(
    rf"(?:较|比)(?:原[先来定]?|此前|之前)[^，]{{0,8}}(?:{MOVE}|晚|早|后)"
    rf"|宽限[^，]{{0,8}}[年月周天日]|延长[^，]{{0,12}}(?:{TAKE}准备|过渡)期，(?=[^，]*{TAKE})|再(?:正式)?{TAKE}(?=[，。；]|$)"
    rf"|原(?:定|有|来)?的?(?:{FIELD}|日期|时间)[^，]{{0,4}}(?:作废|废止|停止执行|不再执行|不再适用)"
    rf"|(?:明确|确定)[^，]{{0,3}}{M}的?{FIELD}为|{FIELD}，[^：]{{0,12}}(?:明确|确定)为"
    rf"|{FIELD}[^，]{{0,3}}(?:需|须|应)[^，]{{0,3}}调整(?=，|$)|(?:^|，)调整后(?=，)"
    r"|(?:此前|在此之前)，?(?:仍|继续)[^，]{0,6}(?:旧|原|现行)"
)
# 推迟到D后, 今年…仍: looks back on the change; 推迟到D后施行 leaves the day open
ONCE_MOVED = re.compile(rf"(?<=[至到为]{D})后(?=，(?![^，]{{0,5}}{TAKE}))")
# 自D起执行新的清单: another thing takes effect
TAKES_UP = re.compile(
    rf"^(?:自|从|于){D}起?(?:正式)?{TAKE}新的?(?!规定|标准|办法|{FIELD})[^，]{{2,}}$"
)
OWN_CLAUSE = re.compile(
    rf"^(?!原){OF_IT}(?={FIELD})(?!(?:开始|起始)日期)"
    rf"|^的?(?:第[一二三四五六七八九十百零〇\d]+(?:条|部分)|附则|末条|最后一条)[^，]{{0,4}}?(?=(?:自|从|于)?{D}起?{TAKE}?[^，]{{0,6}}?(?:有误|错误|笔误))"
    rf"|^的?(?:第[一二三四五六七八九十百零〇\d]+(?:条|部分)|附则|末条|最后一条)(?:关于|有关)?(?={FIELD}的?(?:规定|条款|表述|内容))"
    r"|^的?(?:第[一二三四五六七八九十百零〇\d]+(?:条|部分)|附则|末条|最后一条)(?:第[一二三四五六七八九十\d]+款)?"
    r"(?:(?:所|中|内|里|关于)*(?:规定|载明|写明|明确|确定|公布|提出|列|定)?的?)"
    rf"(?:(?<!条)(?<!款)(?<!条的)(?<!款的)(?:原|关于)?(?={FIELD}|(?:自|从|于)?{D}起?(?:正式)?{TAKE})"
    rf"|(?=(?:自|从|于)?{D}起?(?:正式)?{TAKE}{MOVE}为))"
    rf"|^的?(?:原定?)?自(?:印发|发布|公布|下发)之日起?(?:正式)?{TAKE}(?=(?:调整|变更|更改|修改|改)为)"
    rf"|^的?(?:中|内|所称)的?(?:关于|有关)?(?=(?:自|从|于)?{D}起?(?:正式)?{TAKE})"
)
PLACES = (
    r"(?:省|市|县|区|[江河路]段|流域|镇|乡|街道|岛|港|试点(?:地区|单位|范围)?|地区|区域|范围内)"
)
AREA = re.compile(
    rf"(?:先|率先|仅|只)?(?:在|于|对|除)?(?![全本的所])[^，\ue000-\uefff]{{0,16}}?{PLACES}"
    r"(?:内|外|以外|范围内|辖区)?(?:自|从|于|将|仍|先|率先|暂)*"
)
WHOLE_AREA = re.compile(r"(?:在|于)?(?:全[省市县国区州]|本[省市县区]|我[省市县区])(?:范围)?(?:内)?")
REST = re.compile(
    r"^(?:其[他它余]|另外|请|各|本(?:通知|公告|决定|通告|函)|此前|配套|过渡|申报|申请|报名|受理"
    r"|特此|有关(?!方面|部门)|相关(?!部门)|原有|截止|自(?:发布|印发|公布|下发)之日)"
)
# 其他区自D起施行: another day for the rest of the policy's area
REST_OF_AREA = re.compile(
    rf"^其[他它余](?!条|章|内容|规定|部分|文件|制度|事项|附|{GENRE})[^，《]{{0,10}}?{D}[^，]*{TAKE}"
)
REASON = re.compile(
    r"^(?:现?因|由于|鉴于|考虑到|根据|按照?|依据|为[^，]{2}|经)(?![^，]*(?:起|之日))[^，]*$"
)
THING = re.compile(
    r"^(?:的|所|规定|明确|确定(?!为)|载明|中(?!止)|内(?!容)|涉及|配套|相关|有关|项下|实施细则"
    r"|办理|等级|政策解读)"
    r"|(?:工作|标准|期限|(?<!近)期|时间|日期|系统|平台|截止|申报|受理|培训|名单|项目|资金|会议|考试"
    r"|补[助贴]|奖励|征[集求]|办理|报名|活动|有效期|窗口|会|班|课程|讲座|论坛|评选|验收|检查"
    rf"|调查|评估|材料|手册|软件|设备|工程|招标|采购|仪式|试点|测试|合同|许可证|电话|印制|发放|兑付|拨付|报送|督查|巡查|普查|排查|整改|公示|安装|改造|{GENRE})$"
)
# 整改期限放宽至D: what stands between the thing and its date
EXTENDED = re.compile(r"(?:放宽|延长|延续|截止|缩短|宽限|限定|统一)*(?:至|到|为|于|自|从|在|由)*$")
ADVERB = re.compile(
    r"^(?:等?(?:上述|这)?[一二两三四五六七八九十\d]*[份个项部]?(?:文件|制度)的?"
    rf"|(?:该|此|本|这[份个项]|上述|前述)(?:文件|制度|{GENRE})"
    rf"|(?:随同?|跟随|[与同和跟]){M}|新的?|具体|何时|什么时候|现行?|已经?|此前|之前|先前|(?<!未)曾经?|将|拟|经[^，]{{0,24}}?(?:同意|研究|批准|审议通过|审定|决定)|经|决定|统一|一律"
    r"|(?:该|同|此|上述|前述)(?:日期?|时间)起?|因此|为此|据此|故|遂|分别|一并|全部|全文|整体|均|都|也|亦|并|且|即|同步|同时|随之|相应|再次?|继续|进一步|正式|仍然?"
    r"|(?:印发|发布|公布|制定)时(?=误)|误将?|[本此这]次|第[一二两三四五]次"
    r"|依然|而非|而不是|并非|而|需要?|确定|(?:以?及|和|与)其?(?:配套|相关|有关)*[^，]{0,4}?(?:表格|附件|文件|材料|说明|细则)|(?:以?及|和|与)其(?:配套|相关|有关)的?[^，]{1,6}?(?=自|从|于|推|延|暂|的?施行|的?实施|均|统|$)|分[一二两三四五六\d]+个?[批步期阶段]+次?|一同|一起|一道|同期|一体|予以|予(?=[更调修变])|给予|作出?|做出?|进行|同意|批准|不?存在|暂时?|原(?!则)(?:定|计划|拟)?|预计|自动|由|自|从|于|在|至|到|确定为|明确为|[定订]于|定为|为|是|须"
    rf"|原则上|应当?|应|可|不能|不会|不再|不得|不予|不|未能|未|没有|无法|：|因(?:故|[^，]{1,20}?(?:原因|需要|影响))?"
    r"|为[^，]{1,20}|鉴于[^，]*|考虑到[^，]*|根据[^，]*|按照?[^，]*)"
)
CUE = re.compile(
    rf"{FIELD}|{MOVE}|{HALT}|{TAKE}|{D}|不变|按期|如期|照常|{NO}(?={MOVE}|{HALT}|{TAKE})"
    r"|恢复|维持|沿用|另行|另作|待|日期|时间|[不未]受"
)
# what stands between 施行 and the change, when it is the policy that is changed
# 施行前完成公示栏更换
WHILE = re.compile(
    r"^(?:之?前|之?后|以来|期间|过程中?|[首当][年月日周]|第[一二三四五][年月周])[^，]{2,}$"
)
# 施行日期应为D; 特此更正
SHOULD_BE = re.compile(rf"{FIELD}[^，]{{0,4}}应当?[为是](?={D})")
# 现明确如下: announces what follows, and says nothing
ANNOUNCES = re.compile(
    r"^(?:现|特|兹|并|将|就|有关|相关|具体|情况|事项|事宜|内容|予以|作出?|做出?)*"
    r"(?:明确|通知|公告|说明|规定|通告|函复|答复|决定|安排)如下$"
)
CORRECTS = re.compile(r"^(?:现|特此|予以?|作)*(?:更正|勘误)$")
WORK = re.compile(r"^(?:工作|事宜|事项|安排|计划|起|之日起?|期限?|前|后|以来|的)*$")

# --- dates -------------------------------------------------------------------------- #
EVENT_DATE = re.compile(
    r"^(?:[^，]{0,14}?)(?:印发|发布|公布|出台|下发|制定|通过|颁布|签发|修订)(?![^，]*?(?:至|到))"
)
FORMER = re.compile(
    rf"(?:原(?:定|自|于|计划|拟|来|先)*(?:的)?(?:{FIELD})?(?:为|是|于|自|从|在)?"
    rf"|原(?:来|先|定|计划)?(?:{MOVE}|{HALT})(?:至|到|为)?(?:自|从)?"
    r"|误[^，]{0,10}?[写印作植录标]?[为成]"
    r"|(?:而非|而不是|并非|不是)(?:自|从|于)?|不再?(?:自|于|从|在|按照?|是|为|以))$"
)
DROPPED = re.compile(
    r"(?:(?:不再|停止)(?:执行|适用|采用|沿用)(?:原[定先来]?的?)?|不(?:再|会|能|宜)*(?:自|于|从|在|按照?|是|为|以)(?:原[定先来]?的?)?|(?:而非|而不是|并非|不是)(?:自|从|于)?)$"
)
# 此前延期的《A》: a change that was made before, by which the policy is only named
CHANGED_BEFORE = re.compile(
    rf"(?:原|已|曾|此前|前期|前次|上次|之前|先前)[^，]*(?:{MOVE}|{HALT})[^，]*的$"
)
# 原推迟至D施行的《A》
FORMER_AHEAD = re.compile(rf"(?:原|已|曾|此前)[^，]*?(?P<d>{D})[^，]*的$")
FROM = re.compile(r"(?:由|从)$")


def one_of_several(left: str, right: str) -> bool:
    """D或者平台上线之日: a date that is only one of those that may be meant."""

    return right.startswith("或") or EITHER.search(left) is not None


FROM_ON = re.compile(rf"^(?:起|开始|(?:正式)?{TAKE}(?!{MOVE}))")
# “自D起施行”的表述, which is then replaced
PHRASE = re.compile(rf"^起?(?:正式)?{TAKE}的?(?:表述|规定|内容|字样|条款|条件)")
NOT_ON = re.compile(
    rf"^起?(?:暂缓|暂停){TAKE}(?=，|$)|"
    rf"^起?(?:不能|无法|难以|未能|不会|不再)(?:如期|按期|按时|正常)?{TAKE}"
    rf"|^的?{FIELD}[^，]{{0,4}}(?:取消|作废|撤销|废止|失效|不再)"
    rf"|^起?(?:正式)?{TAKE}的?(?:安排|计划|决定|规定)[^，]{{0,4}}(?:取消|作废|撤销|不再|停止|废止)"
    rf"|^(?:起|日)?(?:{NO}|暂不){TAKE}|^(?:即|同时|随之)?(?:不再作为|作废|取消)"
)
BY_THIS = re.compile(
    rf"以(?:本|此|这)次?(?:通知|公告|决定|通告|函)(?:(?:所|中)?(?:确定|规定|载明|明确|公布|列)?的?(?:{D}|{FIELD}))?为准"
)
# “自D起施行”有误
MISTAKE = re.compile(rf"{FIELD}[^，]{{0,6}}(?:有误|错误|笔误|不准确)")
MISTAKEN = re.compile(rf"^起?(?:正式)?{TAKE}?[^，]{{0,6}}(?:有误|错误|笔误|不准确)")
CHANGED_TO = re.compile(r"(?:(?:至|到|为|→)(?:自|从|于)?)$")
TOWARDS = re.compile(r"(?:至|到|为|是|于|自|从|在|：|以|定)$")
# D至9月30日为过渡期: a span of time that is something else
SPAN = re.compile(r"^[^，]{0,14}为[^，]{0,8}(?:期|期间|阶段)$")
BOUND = re.compile(r"^(?:之?前|以前|之?后|以后|左右|前后)")
# 平台上线之日或者D起施行
EITHER = re.compile(r"(?:之日|后|时|[年月日])或者?(?:自|从|于)?$")
ENDS_ON = re.compile(rf"(?:继续|延续|有效|{TAKE})(?:期限?)?(?:至|到)$")

# --- around a name ------------------------------------------------------------------ #
BASIS = re.compile(
    r"(?:依据|根据|按照|依照|遵照|参照|按|依|落实|贯彻|贯彻执行|学习|宣传|学习宣传|基于|结合|违反"
    r"|符合|遵守|制定|认真执行|严格执行|抓好|(?<!作)为|受到?)(?:[^，决将对]{0,4}?)$"
)
# 按照《A》调整后的施行日期: the basis is a commencement that has been changed
CHANGED_BASIS = re.compile(
    rf"^的?(?:已经?)?(?:{MOVE}|{HALT})[^，]{{0,4}}?(?:{FIELD}|{TAKE})"
    rf"|^的?{FIELD}(?:已经?)?(?:的)?{MOVE}"
)
CHANGED_AHEAD = re.compile(
    rf"(?:按照?|根据|依照|依据)[^，]{{0,8}}?(?:{MOVE}|{HALT})[^，]{{0,4}}?(?:{FIELD}|日期|时间)"
    rf"(?:[^，]*，|[^，]{{0,4}}(?:执行|施行|实施|落实)(?={M}))"
)
# 《A》按调整后的施行日期执行
AS_CHANGED = re.compile(
    rf"^(?:请|应当?|须|仍|均|严格|一律)*(?:按照?|依照?|依据|根据|以|执行)"
    rf"[^，]{{0,6}}?(?:{MOVE}|{HALT})[^，]{{0,4}}?(?:{FIELD}|日期|时间)(?!.*{D})"
)
EXCEPT = re.compile(r"除(?:了)?$")
# 自D起(施行)《A》: the day stands before the name
DAY_BEFORE = re.compile(rf"(?:自|从|于)?{D}(?:起|开始)?(?:正式|开始)?(?:{TAKE})?$")
# 除青山区外, 对小型灌区: the sentence holds for a part of what the policy covers
# 《B》及与其同步施行的《A》
JOINED_BY = re.compile(
    rf"(?:以及|及|和|与)(?:与其|与之)?(?:同步|同时|一并|配套)(?:{TAKE})?的(?={M})"
)
SCOPE = re.compile(
    r"^(?:除[^，]*(?:以?外|之外)|(?:对|对于|针对|就)[^，]{2,}|(?:在|于)[^，]*(?:内|范围|地区))$"
)
BUT_A_PART = re.compile(rf"^除[^，]*(?:{PART.pattern})[^，]*外$")  # 除第三条外: all the rest
BEFORE_NAME = re.compile(
    rf"(?P<verb>(?:(?:不得|严禁|禁止|切勿)[^，]{{1,8}}|{NO})?(?:再次?|擅自|随意|继续|同步)*(?:{MOVE}|{HALT}|恢复|提前)"
    rf"(?:[至到于为]?(?:自|从)?{D}起?(?:再|正式|开始)?)?{TAKE}?(?:日期|时间)?的?)"
    r"(?:[^，]{0,16}(?:印发|发布|公布|制定|出台|下发)的)?$"
)
LIST_AHEAD = re.compile(
    r"(?:将|对|决定|现|经研究)*(?:下列|以下|如下|下述|上述|两[个份]|附件?[表件]?所列)[^，：]{0,6}?"
    rf"(?:文件|制度|{GENRE})(?:的)?"
)
GROUP = re.compile(rf"{M}(?:(?:[、，]?(?:和|与|及|以及|、|，|暨|并))?{M})*")
WITHDRAWN = re.compile(r"(?:撤销|撤回|废止|取消|收回|停止执行|终止)[^，]{0,4}$")
# 《关于延期施行〈A〉的通知》确定的…: what the notice says, and how that changes
OF_THE_ACT = re.compile(
    rf"^(?:通知|公告|决定|文件?)?"
    rf"(?:的?第[一二三四五六七八九十\d]+[条款项段](?=(?:{OF_IT})?(?:{FIELD}|{D})))?"
    rf"(?:{OF_IT}(?![^，{D[1:-1]}{M[1:-1]}]{{1,12}}(?:{MOVE}|{HALT}))|{OF_IT}(?={FIELD}|{TAKE}|{MOVE}|{HALT}|{NO}|现|再))?"
)
# 现决定, in whatever clause
DECIDES_NOW = re.compile(
    r"(?:^|，)(?:现(?!行|有)|本次|此次|这次)|(?:^|，)经[^，]{0,12}(?:研究|同意|批准)，?(?:现)?决定"
)
# 相关职责尚待划转, 决定推迟施行: back to the policy after its reasons
RESUMES = re.compile(
    rf"^(?:现|故|因此|为此|据此|经研究|特)*(?:决定|同意)(?:将其|对其)?(?:{MOVE}|{HALT})[^，]*(?:{TAKE}|{D})"
)
# a reason that by itself also means that the policy does not apply yet
UNREADY = re.compile(
    rf"^(?:目前|现|尚|暂|还|仍|均|都)*(?:不(?:具备|满足|符合)|没有|缺乏){TAKE}的?条件$"
)
# 《关于…的通知》关于推迟施行《A》的内容
ITS_CHANGE = re.compile(
    rf"关于[^，]{{0,20}}(?:{MOVE}|{HALT}|{FIELD})[^，]{{0,20}}(?:内容|规定|安排|决定)"
)
WITHDRAWS = re.compile(
    r"^(?:通知|文件?)?(?:中|里|内)?的?关于[^，]{0,30}(?:内容|规定|部分|决定|安排|条款|事项)"
    r"(?:予以|同时|即行|一并|相应)*(?:废止|作废|撤销|失效|撤回|终止)"
    rf"|^(?![^，]*{FIELD})[^，]{{0,12}}(?:废止|作废|撤销|失效|停止执行|不再执行|撤回|收回|终止)"
)

# --- policies that take effect together --------------------------------------------- #
JOINT = r"(?:同步|同时|同期|一并|一同|一起|同日|(?:在|于)?同一[天日]|一道|一体)"
TOGETHER = re.compile(
    rf"{JOINT}(?!印发|发布|公布|公开|修订|废止|停止|暂|宣传|培训|学习|征求)[^，]{{0,6}}?{TAKE}(?!工作)"
    rf"|{FIELD}.{{0,9}}(?:一致|相同|同步|同一[天日])|(?:一致|相同|同一[天日]?)的?{FIELD}"
)
NOT_TOGETHER = re.compile(rf"(?:{NO})[^，]{{0,6}}(?:{JOINT}|一致|相同|同一)")
FROM_DAY_OF = re.compile(
    rf"(?:自|从|于|以)(?P<b>{M})(?:正式|开始)?{TAKE}(?:之日|当日|之时|日)(?:起|开始|为)?"
    r"(?P<rest>[^，]*)"
)
WHEN_IN_FORCE = re.compile(
    rf"(?:待|在|于|等)?(?P<b>{M})(?:正式|开始)?{TAKE}(?:后|之后|时|同时|的(?:前提|条件|基础)[下上])"
)
# 待《B》施行后, 再施行《A》
ONCE_IN_FORCE = re.compile(
    rf"(?:待|等)(?P<b>{M})(?:正式)?{TAKE}(?:之?后)?，"
    rf"|(?P<d>{M})(?:正式)?{TAKE}(?:的同时|之日|当日|时)，(?=[^，]*{M}[^，]*{TAKE}$)"
    rf"|(?P<c>{M})(?:正式)?{TAKE}(?:之?后)，(?=[^，]*{M}[^，]*(?:方|再|才))"
)
# 不影响《A》施行
SPARED = re.compile(r"(?:不|未)(?:会)?影响$")
UNMOVED_BY = re.compile(r"(?:不|未)受[^，]*影响")
# 宣贯活动因天气原因延期
CAUSE = re.compile(r"(?<=.)(?:因|由于|受)[^，]*$")
# 《A》的施行以《B》施行为前提
CONDITIONAL_ON = re.compile(
    rf"(?<!不)(?<!不需)(?<!无需)以(?P<b>{M})[^，]{{0,6}}?{TAKE}[^，]{{0,4}}为(?:前提|条件|基础|准)"
)
# 《B》何时施行, 《A》即何时施行
WHENEVER = re.compile(rf"(?P<b>{M})(?:何时|哪天|什么时候){TAKE}，")
UNAFFECTED = re.compile(rf"(?:不|未)受(?:到)?{M}[^，]{{0,12}}影响")
# 《A》的施行日期, 见另一通知
ELSEWHERE = re.compile(r"^(?:请?(?:详|参)?见|请?(?:关注|查阅|查看)|以)")
# 将其施行日期推迟
ITS = re.compile(rf"其(?=的?{FIELD}|的?{TAKE})|{FIELD}[^，]{{0,6}}(?:{MOVE}|{HALT})")
AFTER_LEADER = re.compile(rf"(?:随|随同|跟随|依)(?:着)?(?P<b>{M})")
