"""Ways of saying the same about a commencement, brought to the words the rules know."""

from __future__ import annotations

import re
from collections.abc import Callable

# one character stands for each name and for each date of a sentence
M, D = "[\ue000-\ue7ff]", "[\ue800-\uefff]"
TAKING = r"(?:施行|实施|执行|生效)"
MOVING = r"(?:延期|延迟|延后|推迟|推后|顺延|暂缓|提前|调整)"


def _each(found: re.Match[str]) -> str:
    """《A》和《B》的施行日期分别调整为D和D: the first day is that of the first."""

    names, days = re.findall(M, found["n"]), re.findall(D, found["d"])
    if len(names) != len(days):
        return found.group()
    return "，".join(
        f"{name}{found['f']}{found['v']}{day}" for name, day in zip(names, days, strict=True)
    )


def plainly(shape: str) -> str:
    """暂缓组织施行 is 暂缓施行, 再行推迟 is 再次推迟, 变更前D and 变更后D are 由D调整为D."""

    for written, plain in _PLAINLY:
        shape = written.sub(plain, shape)
    return shape


_PLAINLY: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (
        re.compile(
            rf"(?P<n>{M}(?:[、，]?[和与及]?{M})+)(?P<f>的?{TAKING}(?:日期|时间))分别(?P<v>[^{D[1:-1]}，。；]{{2,6}})"
            rf"(?P<d>{D}(?:[、，]?[和与及]?{D})+)"
        ),
        _each,
    ),
    # 《A》D起方可施行
    (re.compile(rf"({D})起?(?:方可|方能|才能?|始得?)(?={TAKING})"), r"推迟至\1起"),
    # “D”改“D”
    (re.compile(rf"(?<={D})改(?={D})"), "改为"),
    # 施行日期不早于D
    (re.compile(rf"(?<=日期|时间)(?:不得?(?:早|晚|迟)于|最[早迟晚][于在为]?){D}(?!之?前)"), "待定"),
    # 先不要施行《A》
    (re.compile(rf"(?:先|暂)?(?:不要|不得?先)(?={TAKING}(?:[，。；]|{M}|$))"), "暂不"),
    # 不再推迟至D, 仍自D起施行
    (re.compile(rf"不再(?:推迟|延期|延后|顺延)[至到]?{D}(?:起?{TAKING})?(?=，)"), "不再延期"),
    (re.compile(r"(?<=不再)(?:另行|继续)(?=延期|推迟|调整)"), ""),
    # 《A》的施行安排变化如下, then 施行日期推迟到D
    (
        re.compile(rf"的?{TAKING}(?:安排|情况|事项)?(?:变化|变更|调整)(?:情况)?如下：(?={TAKING})"),
        "",
    ),
    # 不再于D施行《A》, 《A》无法于D如期施行
    (
        re.compile(
            rf"(?:不再|不会|不予|不能|不宜|无法|难以|未能|不)(?:于|在|自|从){D}起?(?:如期|按期|按时|正式)*"
            rf"(?={TAKING}(?:[，。；]|{M}|$))"
        ),
        "推迟",
    ),
    (
        re.compile(
            rf"(?<!{D})(?:无法|不能|难以|未能|不会|不宜|不便|不)(?:按期|如期|按时|按原定?(?:日期|时间|计划))"
            rf"(?={TAKING}(?:[，。；]|$))"
        ),
        "推迟",
    ),
    # 我局决定将其推迟
    (re.compile(r"(?<![^，。；])[我本][局厅委办市县区省部会](?:研究)?(?=决定)"), ""),
    # 除施行日期外, 其他内容不变
    (
        re.compile(
            rf"除(?:了|上述)?{TAKING}(?:日期|时间)(?:的?(?:调整|变更))?(?:之|以)?外，?(?=其[他它余])"
        ),
        "",
    ),
    # 《A》正文自D起施行
    (re.compile(rf"(?<={M})的?正文(?=[^，]{{0,4}}(?:{D}|{TAKING}))"), ""),
    # 市政府同意我局关于推迟施行《A》的请示, 施行日期调整为D
    (
        re.compile(
            rf"(?<![不未予获])(?:同意|批准|采纳)[^，]{{0,12}}?(?:关于|提出的)?"
            rf"(?P<c>(?:将|把|对)?{M}?{MOVING}[^，]*?)"
            r"的(?:请示|申请|建议|报告|请求)(?=，|$)"
        ),
        r"决定\g<c>",
    ),
    (re.compile(rf"(?:没有|无|不)必要(?={MOVING})"), "不"),
    # 自D起施行《A》第十条
    (
        re.compile(rf"([自从于]{D}起?{TAKING})({M})(第[一二三四五六七八九十百零]+[章节条款])"),
        r"\2\3\1",
    ),
    # D至施行前
    (re.compile(rf"{D}起?[至到](?=(?:正式)?{TAKING}之?前)"), ""),
    # 以D为施行日期
    (re.compile(rf"(?:请|应当?|均|统一)*以({D})[为作]({TAKING}(?:日期|时间))"), r"\2为\1"),
    # 讨论了《A》是否推迟至D施行的问题, 决定
    (re.compile(rf"(?:讨论|研究|审议|商议)了?({M})是否[^，]*，"), r"\1，"),
    (
        re.compile(rf"(?<={M}){TAKING}(?:准备|条件|基础)(?:不足|不够|尚?不充分|尚?不成熟)"),
        "不具备施行条件",
    ),
    # 将晚于原定日期施行
    (
        re.compile(
            rf"(?:晚|迟)于原[定来先]?的?(?:{TAKING}?(?:日期|时间)|计划)(?={TAKING}(?:[，。；]|$))"
        ),
        "推迟",
    ),
    # 暂定D施行, 现定于D施行
    (re.compile(rf"暂定(?=[于在]?{D}起?{TAKING}，现)"), "原定"),
    # 施行日期有误, 正确日期为D
    (re.compile(rf"(?<=有误)，正确的?(?:{TAKING}?(?:日期|时间))?[为是](?={D})"), "，应更正为"),
    # D修订为D
    (re.compile(rf"(?<={D})(?:修订|订正|改写|替换|改定)为(?={D})"), "修改为"),
    # 《A》施行动员会改在6月召开
    (
        re.compile(
            rf"(?<={M})的?{TAKING}(?=(?:宣传|动员|培训|座谈|解读|启动仪式|启动会|方案|专班))"
        ),
        "的",
    ),
    # 施行日期改回D
    (re.compile(rf"(?:改|调|变更?|恢复)回(?:到|为|至)?(?={D})"), "恢复为"),
    (re.compile(r"不要(?=擅自|随意|自行|推迟|延期|提前)"), "不得"),
    # D应为D
    (re.compile(rf"(?<={D})应当?[为是](?={D})"), "更正为"),
    # 《A》设三个月过渡期, 期满后自D起施行
    (
        re.compile(
            rf"(?<={M})[^，的{D[1:-1]}]{{0,3}}[一二三四五六七八九十两半\d]+多?个?[多半]?[年月周天日]的?(?:缓冲|过渡|宽限|准备)期，"
            rf"(?:(?:缓冲|过渡|宽限|准备)?期(?:届?满|结束|过)之?后，?)?"
            rf"(?=(?:自|从|于)?{D}起?(?:正式)?{TAKING}(?:[，。；]|$))"
        ),
        "延期，",
    ),
    (
        re.compile(
            rf"(?<={M})在(?:正式)?{TAKING}前(?:增加|增设|设置|设立)[^，]*(?:缓冲|过渡|宽限|准备)期，"
        ),
        "延期，",
    ),
    # 附则第二项中"自D起施行"
    (
        re.compile(
            rf"(?<=附则)第.{{1,3}}[项款](?=中?的?[自从]{D}起{TAKING}(?:修?改|调整|变更|更正|应))"
        ),
        "",
    ),
    (re.compile(rf"(暂缓|暂停|暂不|停止|推迟)(?:组织|启动|开展|安排|予以)(?={TAKING})"), r"\1"),
    (re.compile(r"再行(?=推迟|延期|延后|顺延|调整|变更|提前)"), "再次"),
    (
        re.compile(
            rf"(?P<f>{TAKING}(?:日期|时间))?(?:(?:变更|调整|更改|修改)情况)?(?:如下)?[：，]?"
            rf"(?P<c>变更|调整|更改|修改|延期|推迟)前(?:的?(?P<g>{TAKING}(?:日期|时间)))?[为是：]?(?P<a>{D})[，；、]"
            rf"(?P=c)后(?:的?{TAKING}(?:日期|时间))?[为是：]?(?P<b>{D})"
        ),
        lambda found: f"{found['f'] or found['g'] or ''}由{found['a']}调整为{found['b']}",
    ),
)
