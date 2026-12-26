"""WP-POL, first package (POL-1): repeal events and whose term a period is.

The frozen public set is scored case by case. The lists below are the author's own checks:
wordings that are not in that set, written while looking for ways to break the rules. They
show no accuracy on real documents. The contract is docs/v2/WP_POL_CONTRACT.md; all texts
are synthetic.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import re
import sys
import time
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.fact_extraction import repeal_nouns as nouns
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.rules import relations as relation_rules
from app.policy_intelligence.fact_extraction.rules import repeals as repeal_rules
from app.policy_intelligence.fact_extraction.rules.repeal_statements import _Reader
from app.policy_intelligence.merge import merge_records
from app.policy_intelligence.models import EffectModality, PolicyRecord, PolicyRelation, RepealScope
from app.policy_intelligence.temporal import (
    CORPUS_CAVEAT,
    PolicyKnowledgeBase,
    StatusAssessment,
    TemporalStatus,
)

REPO = Path(__file__).resolve().parents[3]
DEV_SET = REPO / "data/evaluation/v2/policy_intelligence/pol1_dev_v1.jsonl"
# Codex's sealed sets, each opened after a run on it failed (A on b22d798, B on dae2e1d, C on
# 79315d1, D on 0e3f230); from then on they are regression sets
OPENED = {
    "pol1_codex_a.jsonl": "f71b6d776613c755899f20223e50730d3dbe029a4ce1409ff5b2b5945e39ab4d",
    "pol1_codex_b.jsonl": "b4cbe7049f573ef90a1590d6bfd7d021778d4b0a7cb9e9891515f271f1a14e2d",
    "pol1_codex_c.jsonl": "f17e8b267ca2314be687b3d21b70497818eaf1324011052a66303878ca04bbc5",
    "pol1_codex_d.jsonl": "fdfc53a2eae319efb6cee0f639334cea26010a92fb62b49f636b809b581e9210",
}
SOURCE = "《丙办法》\n本办法自2021年1月1日起施行。"
TARGET = "《丁办法》（甲发〔2015〕1号）\n本办法自2015年1月1日起施行。"
AS_OF = date(2024, 6, 1)


def _load_scorer() -> ModuleType:
    path = REPO / "scripts/eval/policy_semantics_score.py"
    spec = importlib.util.spec_from_file_location("policy_semantics_score", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scorer = _load_scorer()
CASES = [
    json.loads(line)
    for path in (DEV_SET, *(DEV_SET.with_name(name) for name in OPENED))
    for line in path.read_text(encoding="utf-8").split("\n")
    if line
]


def record(text: str, title: str, document_id: str) -> PolicyRecord:
    return PolicyFactExtractor().extract(document_id, text, title=title)


def repeals(statement: str) -> dict[str, PolicyRelation]:
    relations = record(SOURCE + statement, "丙办法", "c").relations
    return {item.target_title: item for item in relations if item.kind.value == "repeals"}


def status(statement: str, as_of: date = AS_OF) -> StatusAssessment:
    """《丁办法》, after another document says ``statement``."""

    documents = [record(SOURCE + statement, "丙办法", "c"), record(TARGET, "丁办法", "d")]
    return PolicyKnowledgeBase(documents).status_as_of("丁办法", as_of)


def own_status(statement: str) -> StatusAssessment:
    """《丁办法》, when its own text goes on with ``statement``."""

    return PolicyKnowledgeBase([record(TARGET + statement, "丁办法", "d")]).status_as_of(
        "丁办法", AS_OF
    )


@pytest.mark.parametrize("case", CASES, ids=[case["case_id"] for case in CASES])
def test_the_frozen_public_set(case: dict[str, Any]) -> None:
    result = scorer.score_case(case)
    assert result["pass"], result


# E1, E2, E5-E7: 《丁办法》 is repealed as a whole
REPEALED = (
    "市政府2015年印发了《丁办法》。过渡期已结束。该办法同时废止。",
    "废止根据省政府要求制定的《丁办法》。",
    "市政府2015年印发了《丁办法》。该办法同时废止。",
    "市政府2015年印发了《丁办法》。各单位应做好衔接。该办法同时废止。",
    "自2022年1月1日起，届时《丁办法》废止。",
    "下列文件予以废止：1.原来的《丁办法》；2.《戊办法》。",
    "下列文件予以废止：1.市发展改革委，市财政局印发的《丁办法》；2.《戊办法》。",
    "《丁办法》（以下简称《原办法》）同时废止。",
    "《丁办法》及其补充通知同时废止。",
    "《丁办法》等有关文件同时废止。",
    "《丁办法》一文同时废止。",
    "特此废止《丁办法》。",
    "本办法施行后，《丁办法》即行废止。",
    "《丁办法》自本办法施行之日起自行失效。",
    "《丁办法》以及《戊办法》一并停止执行。",
    "《丁办法》与本办法不一致的，以本办法为准。《丁办法》同时废止。",
    "本办法自2021年1月1日起施行，《丁办法》同时废止。",
    "本办法自印发之日起施行，原《丁办法》同时作废。",
    "市政府决定，废止《丁办法》等3件规范性文件。",
    "经市政府常务会议研究决定，对《丁办法》等文件予以废止。",
    "一、废止《丁办法》（甲发〔2015〕1号）。",
    "一、予以废止的文件\n1.《丁办法》\n2.《戊办法》",
    "现将《丁办法》《戊办法》宣布废止。",
    "《丁办法》（甲发〔2015〕1号）《戊办法》（甲发〔2016〕3号）、《己办法》（甲发〔2017〕3号）同时废止。",
    "废止以下文件：《戊办法》、《丁办法》。",
    "自本办法施行之日起，下列文件同时废止：（一）《戊办法》；（二）《丁办法》。",
    "自2022年3月1日起停止执行《丁办法》。",
    "《丁办法》自即日起不再执行。",
    "《丁办法》不再有效。",
    "《丁办法》的效力终止。",
    "自本办法施行之日起，《丁办法》失去效力。",
    "我局决定废止《丁办法》。",
    "本办法施行之日起，《丁办法》即告废止。",
    "本办法代替《丁办法》，《丁办法》同时废止。",
    "《丁办法》已不适应工作需要，现予以废止。",
    "鉴于上位法已修改，决定废止《丁办法》。",
    "根据《己条例》，决定废止《丁办法》。",
    "将《丁办法》和《戊办法》一并废止。",
    "凡与本办法不一致的以本办法为准，《丁办法》停止使用。",
    "《丁办法》全文废止。",
    "以下文件自2022年1月1日起废止：\n（一）《戊办法》（甲发〔2016〕3号）\n（二）《丁办法》（甲发〔2015〕1号）",
    "附件所列《丁办法》等文件同时废止。",
    "此前印发的《丁办法》同时废止。",
    "市财政局2015年印发的《丁办法》同时废止。",
    "《丁办法》同时废止，已受理的申请按原规定办理。",
    "本办法自2021年1月1日起施行，此前发布的《丁办法》、《戊办法》同时废止。",
    "《丁办法》（甲发〔2015〕1号）自2022年1月1日起予以废止。",
    "自2022年1月1日起，《丁办法》不再适用。",
    "本办法自2021年1月1日起施行。原甲发〔2015〕1号《丁办法》同时废止。",
    "本办法施行之日，《丁办法》同时废止。",
    "与此同时，《丁办法》予以废止。",
    "本办法自印发之日起施行，有效期五年，《丁办法》同时废止。",
    "决定对下列文件予以废止：《戊办法》（甲发〔2016〕3号）、《丁办法》（甲发〔2015〕1号）。",
    "市政府决定对以下规范性文件宣布失效：\n一、《戊办法》\n二、《丁办法》",
    "以下3件文件停止执行：1.市财政局《关于印发〈戊办法〉的通知》；2.《丁办法》；3.《己办法》。",
    "《戊办法》、《己办法》及《丁办法》均予废止。",
    "《戊办法》第三条和《丁办法》同时废止。",
    "特废止《丁办法》，望周知。",
    "现决定：废止《丁办法》。",
    "市局研究决定停止执行《丁办法》。",
    "自2021年1月1日起，《丁办法》、《戊办法》不再执行，请遵照执行。",
    "《丁办法》自2022年1月1日零时起废止。",
    "本办法生效后，《丁办法》随即失效。",
    "《丁办法》等5个文件同时废止。",
    "本办法自2021年1月1日起施行，《戊办法》和《丁办法》同时废止，但已签订的合同除外。",
    "废止《戊办法》等文件（含《丁办法》）。",
    "从2022年1月1日起，《丁办法》作废。",
    "即日起停止执行《丁办法》。",
    "经研究，《丁办法》自2022年1月1日起终止执行。",
    "《丁办法》现予废止。",
    "《丁办法》现已不符合实际，予以废止。",
    "决定自2023年1月1日起对《丁办法》予以废止。",
    "市政府关于公布废止文件的决定：决定废止下列文件。\n1.《丁办法》\n2.《戊办法》",
    "附件：废止文件目录\n1.《丁办法》\n2.《戊办法》",
    "决定废止的规范性文件目录：《丁办法》《戊办法》",
    "废止文件清单如下：\n1. 《戊办法》（甲发〔2016〕3号）\n2. 《丁办法》（甲发〔2015〕1号）",
    "《戊办法》（甲发〔2016〕3号，2016年3月1日印发）、《丁办法》（甲发〔2015〕1号，2015年1月1日印发）同时废止。",
    "本办法自2021年1月1日起施行。《丁办法》（甲发〔2015〕1号）\n同时废止。",
    "原《丁办法》（甲发〔2015〕1号）即行废止。",
    "《丁办法》、《戊办法》和其他与本办法不一致的规定同时废止。",
    "《丁办法》及其配套文件同时废止。",
    "废止《丁办法》及其实施细则。",
    "《丁办法》等文件不再执行。",
    "本办法自发布之日起施行，《丁办法》不再实行。",
    "《丁办法》不再继续执行。",
    "《丁办法》停止实施。",
    "《丁办法》停止施行。",
    "《丁办法》终止实施。",
    "《丁办法》终止。",
    "宣布废止《丁办法》。",
    "特作出如下决定：废止《丁办法》。",
    "2021年1月1日起，《丁办法》废止。",
    "《丁办法》于2022年1月1日废止。",
    "《丁办法》于2022年1月1日起废止。",
    "《丁办法》将于2022年1月1日废止。",
    "将于2022年1月1日废止《丁办法》。",
    "《戊办法》停止执行；《丁办法》一并废止。",
    "《丁办法》即行停止执行，《戊办法》继续有效。",
    "自本办法施行之日起，废止《丁办法》，《戊办法》继续有效。",
    "《戊办法》继续有效，《丁办法》废止。",
    "《丁办法》自本办法施行之日起不再执行，过渡期内已受理的事项除外。",
)
# E4, E8: an ending is stated, but not one that decides the status
UNRESOLVED = (
    "据悉，市政府废止《丁办法》。",
    "市政府已发布废止《丁办法》的决定。",
    "届时《丁办法》废止。",
    "已将《丁办法》废止。",
    "市政府将《丁办法》废止了。",
    "可以将《丁办法》废止。",
    "废止《关于印发〈丁办法〉的通知》。",
    "市政府印发了《丁办法》和《戊办法》。该办法同时废止。",
    "市政府印发了《丁办法》。原办法同时废止。",
    "《丁办法》规定的补贴已经发放完毕，现予废止。",
    "本细则与《丁办法》同时废止。",
    "本细则随《丁办法》同时废止。",
    "《丁办法》已于2020年12月31日废止。",
    "《丁办法》早已失效。",
    "经批准后，《丁办法》废止。",
    "新条例出台后，《丁办法》自行废止。",
    "市政府已废止《丁办法》。",
    "据报道，《丁办法》被废止。",
    "《丁办法》退出历史舞台。",
    "《丁办法》的历史使命已经完成，不再沿用。",
    "本办法施行后不再沿用《丁办法》。",
    "以本办法取代《丁办法》。",
    "《丁办法》寿终正寝。",
    "《丁办法》到此为止。",
    "《丁办法》应当废止。",
    "可以废止《丁办法》。",
    "《丁办法》暂停执行。",
    "《丁办法》停止执行三个月。",
    "因《丁办法》已废止，制定本办法。",
    "《丁办法》废止后，按本办法执行。",
    "《丁办法》被本办法所取代。",
    "《丁办法》自全省统一平台上线之日起废止。",
    "如上级另有规定，《丁办法》同时废止。",
    "待新办法印发后，废止《丁办法》。",
    "《丁办法》已由市政府宣布废止。",
    "市政府于2020年废止了《丁办法》。",
    "《丁办法》曾于2018年被宣布失效。",
    "已废止的《丁办法》不再作为依据。",
    "目前《丁办法》已失效。",
    "各部门不再执行《丁办法》的，应当报告。",
    "《丁办法》同本办法合并实施，不再单独执行。",
    "《丁办法》完成使命，自行终结。",
    "《丁办法》并入本办法。",
    "《丁办法》的效力自2022年起存疑，不再作为执法依据。",
    "本办法是对《丁办法》的替换。",
    "用本办法替换《丁办法》。",
    "从此以后，《丁办法》画上句号。",
    "《丁办法》无效。",
    "《丁办法》撤销。",
    "撤销《丁办法》。",
    "《丁办法》不再具备约束力。",
    "《丁办法》第三条废止。《丁办法》退出执行。",
    "《戊办法》等文件（《丁办法》同时废止另行通知）。",
    "《丁办法》运行多年，已不再沿用。",
    "《丁办法》已经市政府批准废止。",
    "《丁办法》业经废止。",
    "在国家另有规定前，《丁办法》暂缓执行，届时废止。",
    "如获批准，废止《丁办法》。",
    "若新系统上线，《丁办法》同时废止。",
    "根据市政府通报，《丁办法》已停止执行。",
    "《丁办法》将被废止。",
    "《丁办法》有望废止。",
    "《丁办法》现处于废止状态。",
    "《丁办法》自然失效。",
    "《丁办法》过期作废。",
    "《丁办法》今后不再使用。",
    "《丁办法》业务由本办法承接，原办法同时废止。",
)
# either reading is right, being in force is not
CAUTIOUS = (
    "《关于废止〈丁办法〉的决定》自发布之日起施行。",
    "对原有的《丁办法》作废止处理。",
    "《丁办法》作废止处理。",
    "清理结果：《丁办法》，废止；《戊办法》，保留。",
    "清理结果：废止《丁办法》，保留《戊办法》。",
)
# E2-E5: nothing here ends 《丁办法》 as a whole
IN_FORCE = (
    "下列文件予以废止：1.《戊办法》；2.继续执行的《丁办法》。",
    "下列文件予以废止：附件1所列文件。《丁办法》继续有效。",
    "下列文件予以废止：1.《丁办法》第三条；2.《戊办法》。",
    "下列文件予以废止：\n1.《戊办法》。\n《丁办法》继续有效。",
    "下列文件予以废止：\n1.《戊办法》\n《丁办法》继续有效",
    "废止《丁办法》核发的许可证。",
    "停止执行《丁办法》规定的收费项目。",
    "尚未将《丁办法》废止。",
    "不将《丁办法》废止。",
    "建议尽快废止《丁办法》。",
    "拟于2022年1月1日废止《丁办法》。",
    "计划废止《丁办法》。",
    "关于废止《丁办法》的建议正在征求意见。",
    "《丁办法》不废止。",
    "《丁办法》并未废止。",
    "不得以任何理由停止执行《丁办法》。",
    "《丁办法》继续执行，《戊办法》同时废止。",
    "《丁办法》继续有效，废止《戊办法》。",
    "《丁办法》第五条同时废止。",
    "《丁办法》附件2停止使用。",
    "《丁办法》中关于补贴标准的规定不再执行。",
    "废止《丁办法》第三条、第五条。",
    "《戊办法》废止后，按照《丁办法》执行。",
    "《戊办法》停止执行，改按《丁办法》执行。",
    "废止《戊办法》，执行《丁办法》。",
    "按照《丁办法》的规定，废止《戊办法》。",
    "《丁办法》施行前印发的《戊办法》同时废止。",
    "自《丁办法》施行之日起，《戊办法》同时废止。",
    "废止依据《丁办法》制定的《戊办法》。",
    "依据《丁办法》核发的许可证同时作废。",
    "按照《丁办法》签订的合同终止。",
    "《丁办法》规定的审批事项取消。",
    "取消《丁办法》设定的审批事项。",
    "违反《丁办法》的，撤销其资格。",
    "《丁办法》规定的证书到期后应当换发。",
    "根据《丁办法》，申请期满未提交材料的，终止审核。",
    "有下列情形之一的，依照《丁办法》取消资格。",
    "《丁办法》附件所列的《戊办法》同时废止。",
    "任何部门不得废止《丁办法》。",
    "《丁办法》仍然有效，不再另行制定办法。",
    "企业注销的，按照《丁办法》办理。",
    "《丁办法》适用于已停用的设备。",
    "除《丁办法》外，其他文件一律废止。",
    "本办法与《丁办法》同时执行。",
    "本办法参照《丁办法》制定，《戊办法》同时废止。",
    "《戊办法》由《丁办法》替代，同时废止《戊办法》。",
    "下列文件继续有效：《丁办法》。下列文件废止：《戊办法》。",
    "下列文件予以废止：\n1.《戊办法》\n2.《己办法》\n下列文件继续有效：\n1.《丁办法》",
    "《丁办法》期满前应当开展评估。",
    "《丁办法》未被废止，继续有效。",
    "目前没有废止《丁办法》的计划。",
    "《丁办法》不得废止。",
    "暂不废止《丁办法》。",
    "有意见提出废止《丁办法》，未予采纳。",
    "市局拟废止《丁办法》。",
    "市局建议停止执行《丁办法》。",
    "《丁办法》拟于2023年1月1日废止。",
    "《丁办法》计划废止。",
    "《丁办法》部分条款同时废止。",
    "《丁办法》第二章停止执行。",
    "《丁办法》有关收费的条款停止执行。",
    "废止《丁办法》附件1。",
    "废止《丁办法》中有关收费的规定。",
    "根据《丁办法》和《己条例》，《戊办法》同时废止。",
    "为贯彻落实《丁办法》，废止《戊办法》。",
    "与《丁办法》相抵触的文件一律废止。",
    "与《丁办法》不一致的，停止执行。",
    "《戊办法》同时废止，相关事项按《丁办法》办理。",
    "《戊办法》自《丁办法》施行之日起废止。",
    "《戊办法》废止，由《丁办法》替代。",
    "用《丁办法》取代《戊办法》，《戊办法》废止。",
    "《丁办法》规定的许可证作废。",
    "按《丁办法》发放的旧证自2022年1月1日起停用。",
    "企业不再符合《丁办法》规定条件的，取消资格。",
    "不再符合《丁办法》条件的企业应当退出。",
    "依照《丁办法》予以撤销、注销的，公告作废。",
    "因违反《丁办法》被终止合同的，不得申报。",
    "《丁办法》所附表格停止使用。",
    "本办法未规定的事项，适用《丁办法》。合同到期后终止。",
    "《丁办法》继续有效。《戊办法》停止执行。",
    "列入《丁办法》目录的淘汰设备停止使用。",
    "停止执行《戊办法》，恢复执行《丁办法》。",
    "参照《丁办法》第十条终止合作协议。",
    "申报材料按照《丁办法》提交，逾期作废。",
    "《丁办法》有效期届满前，各单位应当评估。",
    "《丁办法》不因《戊办法》废止而失效。",
    "《丁办法》自2016年1月1日起施行，《戊办法》同时废止。",
    "《丁办法》已于2015年1月1日起施行，《戊办法》同时废止。",
    "废止《戊办法》等文件（《丁办法》除外）。",
    "废止《戊办法》，《丁办法》除外。",
    "《丁办法》印发后，《戊办法》停止执行。",
    "清理结果：《戊办法》，废止；《丁办法》，保留。",
    "不同意废止《丁办法》。",
    "请各单位就是否废止《丁办法》提出意见。",
    "目前不考虑废止《丁办法》。",
    "《丁办法》尚未到期，继续执行。",
    "防止擅自停止执行《丁办法》。",
    "《丁办法》长期有效，不因机构改革而失效。",
    "任何单位和个人不得擅自停止执行《丁办法》。",
    "我局没有废止《丁办法》。",
    "建议市政府废止《丁办法》。",
    "提请市政府审议废止《丁办法》。",
    "《丁办法》确定的收费项目停止执行。",
    "《丁办法》确定的收费项目自2022年1月1日起取消。",
    "《丁办法》附表一同时作废。",
    "废止《丁办法》附表一。",
    "《丁办法》除第三条废止外，其余条款继续有效。",
    "除《丁办法》继续执行外，其余文件一律废止。",
    "本办法与《丁办法》不一致的，《戊办法》同时废止。",
    "以《丁办法》为依据制定的《戊办法》同时废止。",
    "《戊办法》（依据《丁办法》制定）同时废止。",
    "经《丁办法》批准的项目终止。",
    "按照《丁办法》取得的资格，自本办法施行之日起失效。",
    "《丁办法》施行后，《戊办法》自行失效。",
    "《丁办法》第十条所称证书作废。",
    "《丁办法》中“三年”修改为“五年”，《戊办法》废止。",
    "将《丁办法》第三条废止。",
    "对《丁办法》第三条予以废止。",
    "《丁办法》规定的过渡期结束后，《戊办法》停止执行。",
    "企业应当按《丁办法》申报，不再报送纸质材料。",
    "《丁办法》所称停用，是指设备停止使用。",
    "有关《丁办法》的执行情况报送完毕后，相关台账销毁，电子版作废。",
    "已按《丁办法》享受补贴的企业，不再重复享受。",
    "《丁办法》印发以来，取消审批事项三项。",
    "《丁办法》明确，违规企业应当退出。",
)
# V2, V4: the term of the policy itself, over by 2024
OWN_TERM = (
    "许可证由市局核发\n自发布之日起施行，有效期三年。",
    "市发展改革委\n遵照执行，有效期三年。",
    "市发展改革委：\n有效期三年。",
    "许可证由市局核发。各单位遵照执行，有效期三年。",
    "许可证由市局核发。\n自发布之日起施行，有效期三年。",
    "许可证由市局核发。请遵照执行。有效期五年。",
    "各区县人民政府、市有关部门：\n现印发给你们，有效期三年。",
    "第八章 附则\n第三十条 有效期三年。",
    "三、实施时间\n有效期三年。",
    "现下发给你们，有效期三年。",
    "具体解释工作由市局承担，有效期三年。",
    "此前规定与本办法不一致的，按本办法执行。有效期三年。",
    "各县可制定实施细则。有效期三年。",
    "本市行政区域内适用，有效期三年。",
    "试点期间，有效期三年。",
    "试行有效期两年。",
    "关于印发《丁办法》的通知有效期三年。",
    "该办法有效期三年。",
    "本办法有效期限为三年。",
    "有效期五年。",
    "本办法由市财政局负责解释，有效期五年。",
    "本办法有效期自发布之日起五年。",
    "第三十条 本办法自2015年1月1日起施行，有效期5年。",
    "本办法试行三年。",
    "本办法试行期限为三年。",
    "本办法执行至2019年12月31日。",
    "本办法有效期截至2019年12月31日。",
    "本办法施行期限至2019年12月31日。",
    "自2015年1月1日至2019年12月31日执行。",
    "本办法由市局负责解释。有效期五年。",
    "本办法解释权归市局，有效期五年。",
    "本办法原则上有效期五年。",
    "本政策有效期五年。",
    "本办法暂定有效期三年。",
    "本办法自印发之日起有效期五年。",
    "本办法（试行）有效期两年。",
    "本办法实施期限三年。",
    "本办法有效期5年，由市财政局负责解释。",
    "证书有效期十年，本办法有效期三年。",
    "本办法自2015年1月1日起施行，试行期两年。",
    "本办法自2015年1月1日起试行，试行期限三年。",
    "本办法自发布之日起施行，有效期至2019年12月31日。",
    "本办法自2015年1月1日起施行，至2019年12月31日止，有效期五年。",
    "《丁办法》试行期为一年。",
    "第二十条 本办法由市财政局会同市科技局负责解释。\n"
    "第二十一条 本办法自2015年1月1日起施行，有效期5年。",
    "本办法由市财政局、市科技局按职责分工负责解释，有效期三年。",
    "本办法适用于全市各类企业，有效期三年。",
    "本办法共三十条，有效期三年。",
    "本文有效期三年。",
    "本文件执行期限为2015年1月1日至2019年12月31日。",
    "本办法有效期为：三年。",
    "执行期限三年。",
    "本办法自2015年1月1日起执行，执行期三年。",
    "本办法有效期三年，期满自动失效。",
    "本办法自2015年1月1日起施行，至2019年12月31日止。",
    "本办法有效期三年，其中第五条规定的补贴有效期一年。",
    "文件有效期：5年",
    "本办法的执行期限自2015年1月1日至2019年12月31日。",
    "本办法自2015年1月1日起施行，《乙办法》同时废止，有效期五年。",
    "本办法在全市范围内试行三年。",
    "本办法自公布之日起30日后施行，有效期5年。",
    "本办法有效期3年（自2015年1月1日至2017年12月31日）。",
    "本办法试行期一年，试行期满后另行修订。",
    "本办法有效期为5年。许可证有效期为2年。证书有效期至2030年12月31日。",
    "《丁办法》自2015年1月1日起施行，有效期三年。",
    "本规定有效期三年。",
    "（三）本办法有效期三年。",
)
# V1: the term of something else
OTHER_TERM = (
    "《戊办法》\n自2015年1月1日起施行，有效期三年。",
    "许可证有效期三年，期满前可申请延续。",
    "备案凭证有效期限为二年。",
    "专家库成员聘期三年。",
    "第六条 认定证书有效期五年。",
    "取得的资质，有效期三年。",
    "企业凭证明申领补贴，证明有效期6个月。",
    "本办法所指合格证有效期为2年。",
    "本办法规定的优惠执行期限为三年。",
    "营业执照有效期限届满的，应当换照。",
    "通过认定的企业，其资格有效期为三年。",
    "报名有效期至2016年3月1日。",
    "项目实施期限为两年。",
    "申报通知有效期一年。",
    "认定有效期为三年。",
    "标准有效期五年。",
    "贷款期限三年。",
    "有效期三年的许可证应当年检。",
    "对有效期五年以上的合同，另行规定。",
    "第八条 许可证的有效期限为三年，自发证之日起计算。",
    "许可证有效期自发证之日起三年。",
    "评审专家资格，有效期三年。",
    "本办法所称备案证明，是指市局出具的文件，有效期三年。",
    "市局核发许可证，有效期三年。",
    "企业取得许可证后，有效期三年。",
    "申请人应当自受理之日起提交材料，材料有效期三个月。",
    "证书自颁发之日起生效，有效期三年。",
    "许可证实行有效期管理，有效期为5年。",
    "补贴标准试行两年。",
    "该项目执行至2019年12月31日。",
    "合同执行至2019年12月31日。",
    "本办法规定的收费标准执行至2019年12月31日。",
    "政府采购合同履行期限三年。",
    "试用期三个月。",
    "临时许可证有效期至2016年12月31日止。",
    "检验报告在有效期内的，有效期不少于六个月。",
    "资格证书有效期满三年的，应当重新申请。",
    "本办法规定的资格认定有效期为三年。",
    "依据本办法核发的证书有效期三年。",
    "本办法附件中的证书有效期三年。",
    "有效期为三年的证书，期满作废。",
    "信用等级评价结果，有效期1年。",
    "投标有效期90天，合同有效期一年。",
    "入选企业名单有效期三年。",
    "第十条 许可证的有效期为三年。有效期届满需要延续的，应当提前申请。",
    "第八条 培训合格证书有效期三年；特种作业证有效期六年。",
    "持证人应当在有效期三年届满前申请延续。",
    "对取得许可证的企业，有效期三年内免于检查。",
    "补助资金执行期限至2019年12月31日。",
    "本办法规定的认定证书，由市局颁发，有效期三年。",
    "本办法所称试点，是指在园区试行三年的改革。",
    "聘任合同有效期限为三年。",
    "列入名录的企业有效期三年。",
    "备案有效期五年。",
    "本办法所列优惠政策有效期三年。",
    "优惠政策有效期三年。",
    "优惠政策执行至2019年12月31日。",
    "公示有效期七个月。",
    "前款规定的证书有效期三年。",
    "首次注册有效期三年，延续注册有效期五年。",
)
# V3: whose term it is cannot be told
UNKNOWN_TERM = (
    "该有效期为三年。",
    "现将有关事项通知如下。该办法有效期三年。",
    "补贴资金由市财政承担，有效期三年。",
    "公示期为7天，有效期三年。",
    "许可证由市局核发。有效期三年。",
    "许可证由市局核发。有效期限三年。",
)


@pytest.mark.parametrize("statement", REPEALED)
def test_e1_e7_a_repeal_is_read_in_any_word_order(statement: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert any(item.document_id == "c" for item in result.evidence)


@pytest.mark.parametrize("statement", UNRESOLVED)
def test_e4_e8_an_ending_that_is_not_decided_is_said_and_quoted(statement: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any(item.document_id == "c" for item in result.evidence)
    assert not any(CORPUS_CAVEAT in note for note in result.notes)


@pytest.mark.parametrize("statement", CAUTIOUS)
def test_e8_a_doubtful_statement_never_leaves_the_policy_in_force(statement: str) -> None:
    assert status(statement).status in {
        TemporalStatus.REPEALED_PER_STATEMENT,
        TemporalStatus.REPEAL_UNRESOLVED,
    }


@pytest.mark.parametrize("statement", IN_FORCE)
def test_e2_e5_another_role_a_negation_or_a_part_is_no_repeal(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("statement", OWN_TERM)
def test_v2_v4_the_term_of_the_policy_itself(statement: str) -> None:
    assert own_status(statement).status is TemporalStatus.EXPIRED_PER_VALIDITY


@pytest.mark.parametrize("statement", OTHER_TERM)
def test_v1_the_term_of_something_else_is_not_used(statement: str) -> None:
    assert own_status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("statement", UNKNOWN_TERM)
def test_v3_a_term_of_unknown_holder_is_quoted_and_not_used(statement: str) -> None:
    result = own_status(statement)
    assert result.status is TemporalStatus.UNKNOWN
    assert any("有效期" in item.quote for item in result.evidence)
    assert any("无法确定属于本文件还是其他事物" in note for note in result.notes)


@pytest.mark.parametrize(
    "statement",
    [
        "自2023年1月1日起，废止《丁办法》、《戊办法》，但已批准的项目除外。",
        "《丁办法》、《戊办法》自2023年1月1日起同时废止，但已批准的项目除外。",
        "自2023年1月1日起，市政府决定废止《丁办法》和《戊办法》，但已批准的项目除外。",
    ],
)
def test_e1_a_coordination_shares_date_and_exceptions(statement: str) -> None:
    found = repeals(statement)
    assert set(found) == {"丁办法", "戊办法"}
    for item in found.values():
        assert (item.modality, item.effective_from) == (EffectModality.DEFINITE, date(2023, 1, 1))
        assert ["已批准的项目除外" in note.quote for note in item.exceptions] == [True]
    before, on = date(2022, 12, 31), date(2023, 1, 1)
    assert status(statement, before).status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert status(statement, on).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "statement",
    [
        "废止《丁办法》，自2023年1月1日起生效。",
        "决定自2023年1月1日起对《丁办法》予以废止。",
        "将于2023年1月1日废止《丁办法》。",
        "下列文件自2023年1月1日起停止执行：\n1.《戊办法》\n2.《丁办法》",
    ],
)
def test_e6_the_date_is_found_on_either_side_and_quoted(statement: str) -> None:
    assert repeals(statement)["丁办法"].effective_from == date(2023, 1, 1)
    result = status(statement)
    assert "2023年1月1日" in " ".join(item.quote for item in result.evidence)


def test_e5_a_part_belongs_to_the_title_it_follows() -> None:
    found = repeals("废止《丁办法》第三条和《戊办法》。")
    assert (found["丁办法"].scope, found["丁办法"].parts) == (RepealScope.PARTIAL, "第三条")
    assert found["戊办法"].scope is RepealScope.WHOLE
    found = repeals("《丁办法》和《戊办法》第三条同时废止。")
    assert found["丁办法"].scope is RepealScope.WHOLE
    assert found["戊办法"].scope is RepealScope.PARTIAL


@pytest.mark.parametrize(
    ("statement", "modality", "parts"),
    [
        ("关于废止《丁办法》的建议正在征求意见。", EffectModality.PROPOSED, None),
        ("本办法施行时废止了《丁办法》。", EffectModality.REPORTED, None),
        ("已废止的《丁办法》不再作为依据。", EffectModality.REPORTED, None),
        ("废止《丁办法》中有关补贴的规定。", EffectModality.DEFINITE, "中有关补贴的规定"),
        ("《丁办法》所附表格停止使用。", EffectModality.DEFINITE, "所附表格"),
        ("《丁办法》中关于补贴的规定停止执行。", EffectModality.DEFINITE, "中关于补贴的规定"),
    ],
)
def test_e4_e5_the_mood_and_the_part_are_kept(
    statement: str, modality: EffectModality, parts: str | None
) -> None:
    found = repeals(statement)["丁办法"]
    assert (found.modality, found.parts) == (modality, parts)


@pytest.mark.parametrize("title", ["关于废止《丁办法》的决定", "关于废止〈丁办法〉的决定"])
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("现予废止，自2022年1月1日起执行。", TemporalStatus.REPEALED_PER_STATEMENT),
        ("决定废止《丁办法》，自2022年1月1日起执行。", TemporalStatus.REPEALED_PER_STATEMENT),
        ("决定废止《丁办法》。", TemporalStatus.REPEAL_UNRESOLVED),  # no date at all
        ("许可证自行作废。", TemporalStatus.EFFECTIVE_NO_END_STATED),
    ],
)
def test_e1_an_act_of_repeal_is_not_the_document_it_repeals(
    title: str, body: str, expected: TemporalStatus
) -> None:
    documents = [record(body, title, "c"), record(TARGET, "丁办法", "d")]
    result = PolicyKnowledgeBase(documents).status_as_of("丁办法", AS_OF)
    assert result.status is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("关于废止〈丁办法〉部分条款的决定", TemporalStatus.EFFECTIVE_NO_END_STATED),
        ("关于不予废止〈丁办法〉的决定", TemporalStatus.EFFECTIVE_NO_END_STATED),
        ("关于废止〈丁办法〉的说明", TemporalStatus.EFFECTIVE_NO_END_STATED),
        ("关于废止〈丁办法〉的决定", TemporalStatus.REPEAL_UNRESOLVED),
    ],
)
def test_e8_the_title_of_an_act_is_not_passed_over(title: str, expected: TemporalStatus) -> None:
    documents = [record(f"《{title}》\n特此通知。", title, "c"), record(TARGET, "丁办法", "d")]
    assert PolicyKnowledgeBase(documents).status_as_of("丁办法", AS_OF).status is expected


def test_e4_a_draft_proposes_even_what_is_not_understood() -> None:
    text = "《丙办法（征求意见稿）》\n本办法自2021年1月1日起施行。《丁办法》退出执行。"
    documents = [record(text, "丙办法（征求意见稿）", "c"), record(TARGET, "丁办法", "d")]
    result = PolicyKnowledgeBase(documents).status_as_of("丁办法", AS_OF)
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED


def test_e8_a_statement_that_is_clear_elsewhere_decides() -> None:
    statement = "《丁办法》已完成历史使命。自2023年1月1日起，废止《丁办法》。"
    assert status(statement).status is TemporalStatus.REPEALED_PER_STATEMENT
    partial = "《丁办法》第三条废止。《丁办法》退出执行。"
    assert status(partial).status is TemporalStatus.REPEAL_UNRESOLVED


def test_v3_a_term_with_a_clear_holder_in_another_document_is_used() -> None:
    unclear = record("《丁办法》\n许可证由市局核发。有效期十年。", "丁办法", "a")
    clear = record(TARGET + "本办法有效期三年。", "丁办法", "b")
    for documents in ([unclear, clear], [clear, unclear]):
        merged = merge_records(documents)
        assert merged.facts["validity_period"].value == {"years": 3, "months": 0}


# --- several titles in one statement: which of them the predicate is about ---------------
# Found by the independent review of 5a93336 (the first two kinds) and while following it up.
THREE = ("南泽生态修复办法", "河川供水管理规定", "临港物流补贴细则")
PLAN = "《河谷联合工作方案》\n本方案自2021年3月1日起施行。"
SHORT = {"R": "repealed_per_statement", "E": "effective_no_end_stated", "U": "repeal_unresolved"}


def three(statement: str) -> str:
    """The status of 甲, 乙 and 丙 in ``statement``, one letter each, in both document orders."""

    for mark, title in zip("甲乙丙", THREE, strict=True):
        statement = statement.replace(mark, f"《{title}》")
    source = record(PLAN + statement, "河谷联合工作方案", "s")
    letters = {value: letter for letter, value in SHORT.items()}
    found = ""
    for title in THREE:
        own = f"《{title}》\n本{title[-2:]}自2019年1月1日起施行。"
        target = record(own, title, "t")
        results = {
            PolicyKnowledgeBase(order).status_as_of(title, date(2025, 12, 1)).status.value
            for order in ([source, target], [target, source])
        }
        assert len(results) == 1
        found += letters[results.pop()]
    return found


@pytest.mark.parametrize("lead", ["", "现将", "决定将", "二、", "下列文件：\n", "市财政局印发的"])
@pytest.mark.parametrize("line", ["\n", "\n\n", "；\n", "；", " \n\u3000\u3000", "，\n", "、\n"])
@pytest.mark.parametrize(
    "ending",
    [
        "一并废止。",
        "\n同时废止。",
        "\n自2022年1月1日起，一并废止。",
        "均停止执行。",
        "\n上述文件同时废止。",
    ],
)
def test_e1_one_predicate_after_titles_on_several_lines(lead: str, line: str, ending: str) -> None:
    assert three(f"{lead}甲{line}乙{line}丙{ending}") == "RRR"


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("\n1.甲\n2.乙\n3.丙一并废止。", "RRR"),
        ("\n（一）甲；\n（二）乙；\n（三）丙一并废止。", "RRR"),
        ("\n①甲\n②乙\n③丙同时废止。", "RRR"),
        ("\n1 甲\n2 乙\n3 丙\n同时废止。", "RRR"),
        ("\n1.甲。\n2.乙。\n3.丙。\n以上3件文件同时废止。", "RRR"),
        ("甲（甲发〔2015〕1号）\n乙（甲发〔2015〕2号）\n丙一并废止。", "RRR"),
        ("甲 甲发〔2015〕1号\n乙，甲发〔2015〕2号\n丙一并废止。", "RRR"),
        ("甲及其实施细则\n乙\n和丙一并废止。", "RRR"),
        ("根据《戊条例》，甲\n乙\n丙一并废止。", "RRR"),
        ("甲\n乙\n丙第三条废止。", "RRE"),
        ("甲\n乙\n丙已被废止。", "UUU"),
        ("甲\n乙\n丙已由新规取代。", "UUU"),
        ("甲\n乙\n丙不予废止。", "EEE"),
        ("建议将甲\n乙\n丙废止。", "EEE"),
        ("不得将甲\n乙\n丙擅自废止。", "EEE"),
        ("甲\n乙\n丙核发的许可证一并废止。", "EEE"),
        ("现将甲\n乙\n印发给你们，丙同时废止。", "EER"),
        ("将甲\n乙\n一并废止\n丙继续有效。", "RRE"),
        ("甲\n乙\n一并废止\n丙\n继续有效。", "RRE"),
        ("甲继续有效；\n乙\n丙废止。", "ERR"),
        ("废止甲\n乙\n丙。", "RRR"),
        ("现予废止\n甲\n乙\n丙\n特此通知。", "RRR"),
        ("现予公布\n甲\n乙\n丙\n特此通知。", "EEE"),
        ("废止甲\n乙由市局负责解释。", "REE"),
        ("废止甲\n乙\n丙由市局负责解释。", "RUE"),
        ("现印发下列文件：\n甲\n乙\n丙同时废止。", "EUR"),
        ("涉及甲\n乙同时废止。", "URE"),
        ("甲、乙附件废止。", "REE"),
        ("甲\n乙所附目录废止。", "UEE"),
        ("根据甲废止。", "EEE"),
        ("根据甲附件停止执行。", "EEE"),
        ("现印发甲。原乙。该文件同时废止。", "ERE"),
        ("市政府印发了甲。2016年印发了乙。上述文件同时废止。", "URE"),
        ("根据甲制定本方案。2016年印发了乙。上述文件同时废止。", "ERE"),
    ],
)
def test_e1_e8_the_lines_of_a_list_and_what_stands_around_it(statement: str, expected: str) -> None:
    assert three(statement) == expected


@pytest.mark.parametrize("opening", ["根据", "按照", "现印发", "现发布", "市政府制定", "修订"])
@pytest.mark.parametrize(
    ("rest", "expected"),
    [
        ("甲，乙同时废止。", "ERE"),
        ("甲\n乙同时废止。", "ERE"),
        ("甲；乙同时废止。", "ERE"),
        ("甲，乙、丙同时废止。", "ERR"),
        ("甲、乙，丙同时废止。", "EER"),
        ("甲，乙\n丙同时废止。", "ERR"),
        ("甲，乙，丙同时废止。", "EUR"),
        ("甲，同时废止乙。", "ERE"),
        ("甲\n废止乙。", "ERE"),
        ("甲，废止乙\n丙。", "ERR"),
    ],
)
def test_e2_what_is_issued_or_relied_on_is_not_repealed_with_the_next_title(
    opening: str, rest: str, expected: str
) -> None:
    assert three(opening + rest) == expected


@pytest.mark.parametrize("before", ["在", "于", "待", ""])
@pytest.mark.parametrize("moment", ["施行前", "生效后", "公布之前", "施行之日起", "修订后"])
@pytest.mark.parametrize(
    "ending",
    ["废止乙", "停止执行乙", "现废止乙", "废止乙、丙", "取消乙", "乙不再执行", "废止旧规定"],
)
def test_e2_a_title_that_names_the_moment_is_not_ended(
    before: str, moment: str, ending: str
) -> None:
    assert three(f"{before}甲{moment}，{ending}。")[0] == "E"


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("在甲施行前，废止乙。", "ERE"),
        ("在甲施行前废止乙。", "ERE"),
        ("甲运行多年，不再沿用。", "UEE"),
        ("甲已不适应实际，废止该办法。", "UEE"),
    ],
)
def test_e2_e8_the_moment_and_the_ending_of_the_title_itself(statement: str, expected: str) -> None:
    assert three(statement) == expected


# --- what the title after "废止" is to the next one ---------------------------------------
# The first kind was found by the independent review of a8802d6: 甲 only holds 乙.
HOLDING = [
    "附件所列的",
    "附件所列",
    "的附件中列明的",
    "附件1中的",
    "第三条规定的",
    "所附的",
    "目录中的",
    "附件1和附件2所列的",
]


@pytest.mark.parametrize("held", HOLDING)
@pytest.mark.parametrize("verb", ["废止", "同时废止", "自2022年1月1日起停止执行"])
@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{verb}甲{held}乙。", "ERE"),
        ("{verb}甲{held}乙、丙。", "ERR"),
        ("{verb}甲{held}乙\n丙。", "ERR"),
        ("{verb}甲{held}乙，由市局负责解释。", "ERE"),
        ("{verb}乙\n甲{held}丙。", "ERR"),
        ("{verb}乙和甲{held}丙。", "EUR"),
        ("{verb}下列文件：\n1.甲{held}乙\n2.丙", "ERR"),
        ("{verb}甲\n{held}乙。", "ERE"),
        ("{verb}甲{held}乙核发的许可证。", "EEE"),
        ("{verb}甲{held}乙第三条。", "EEE"),
        ("建议{verb}甲{held}乙。", "EEE"),
        ("甲{held}乙{verb}。", "ERE"),
        ("甲{held}乙、丙{verb}。", "ERR"),
        ("现将甲{held}乙予以废止。", "ERE"),
        ("取消甲{held}乙。", "EUE"),
        ("甲{held}乙继续有效。", "EEE"),
    ],
)
def test_e2_a_document_that_only_lists_another_is_not_repealed_with_it(
    template: str, verb: str, held: str, expected: str
) -> None:
    statement = template.format(verb=verb, held=held)
    assert three(statement) == expected
    holder = record(f"《{THREE[0]}》\n本办法自2019年1月1日起施行。", THREE[0], "t")
    for mark, title in zip("甲乙丙", THREE, strict=True):
        statement = statement.replace(mark, f"《{title}》")
    source = record(PLAN + statement, "河谷联合工作方案", "s")
    result = PolicyKnowledgeBase([source, holder]).status_as_of(THREE[0], date(2025, 12, 1))
    assert not any("部分内容" in note for note in result.notes)


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("废止甲和市财政局印发的乙。", "RRE"),
        ("废止甲、市财政局印发的乙和市教育局印发的丙。", "RRR"),
        ("甲以及2015年印发的乙自2022年1月1日起废止。", "RRE"),
        ("废止甲及其附件所列的乙。", "RRE"),
        ("废止甲附件乙。", "ERE"),
        ("废止甲附件和乙。", "ERE"),
        ("废止甲附件所列的乙的附件所列的丙。", "EER"),
        ("废止根据甲制定的乙。", "ERE"),
        ("废止依据甲第三条制定的乙、丙。", "ERR"),
        ("废止甲后印发的乙。", "UUE"),
        ("关于废止甲等文件的乙自印发之日起施行。", "UEE"),
        ("废止甲及其附件。", "REE"),
        ("甲及附件同时废止。", "REE"),
        ("废止甲并公布乙。", "REE"),
        ("废止甲，执行乙规定的标准。", "REE"),
        ("废止甲，但乙附件所列的项目除外。", "REE"),
        ("废止甲附件所列的文件。", "EEE"),
        ("废止甲的附件所列文件。", "EEE"),
        ("甲附件所列的乙退出执行。", "EUE"),
        ("不再废止甲附件所列的乙。", "EEE"),
        ("甲附件所列的乙已被废止。", "EUE"),
        ("甲附件所列的文件同时废止。", "EEE"),
        ("甲附件所列的乙同时废止，甲继续有效。", "ERE"),
        ("甲同时废止，甲附件所列的乙一并废止。", "RRE"),
        ("根据甲附件所列的丙，废止乙。", "ERE"),
        ("根据甲和市财政局印发的丙，废止乙。", "ERE"),
        ("废止根据甲和丙制定的乙。", "ERE"),
        ("甲和市教育局根据丙制定的乙同时废止。", "RRE"),
        ("废止甲、市教育局根据丙制定的乙。", "RRE"),
        ("不得废止根据甲制定的乙。", "EEE"),
        ("废止与甲不一致的乙。", "ERE"),
        ("废止甲及市财政局、市教育局联合印发的乙。", "RRE"),
        ("废止甲第三条和市财政局印发的乙。", "ERE"),
        ("废止甲，市财政局印发的乙。", "RRE"),
        ("废止甲\n市财政局印发的乙。", "RRE"),
        ("废止甲；以及2015年印发的乙。", "RRE"),
        ("废止甲，执行市财政局印发的乙。", "REE"),
        ("废止甲，按照市财政局印发的乙执行。", "REE"),
        ("废止甲，市财政局印发的乙继续有效。", "REE"),
        ("废止甲\n市财政局印发的乙继续有效。", "REE"),
        ("甲同时废止，市财政局印发的乙自2022年1月1日起施行。", "REE"),
        ("下列文件予以废止：\n一、甲\n二、市教育局印发的乙\n三、丙", "RRR"),
        ("废止下列文件：\n1.市财政局根据甲制定的乙\n2.丙", "ERR"),
    ],
)
def test_e1_e2_the_relation_between_two_titles_decides(statement: str, expected: str) -> None:
    assert three(statement) == expected


@pytest.mark.parametrize(
    ("statement", "partly"),
    [
        ("废止《丁办法》的附件所列文件。", False),
        ("废止《丁办法》中所列的文件。", False),
        ("《丁办法》附件所列的文件同时废止。", False),
        ("废止《丁办法》中关于补贴的规定。", True),
        ("废止《丁办法》中不合理的内容。", True),
        ("废止《丁办法》附件1和附件2。", True),
        ("废止《丁办法》中的附件。", True),
    ],
)
def test_e5_documents_listed_in_a_title_are_not_a_part_of_it(statement: str, partly: bool) -> None:
    source = record("《丙办法》\n本办法自2021年3月1日起施行。" + statement, "丙办法", "s")
    target = record("《丁办法》\n本办法自2019年1月1日起施行。", "丁办法", "t")
    result = PolicyKnowledgeBase([source, target]).status_as_of("丁办法", date(2025, 12, 1))
    assert result.status.value == "effective_no_end_stated"
    assert any("部分内容" in note for note in result.notes) is partly


DESCRIBED = {  # how a title is named: "@" stands for it, "#" for a title that describes it
    "bare": "@",
    "issued": "市财政局印发的@",
    "dated": "2015年印发的@",
    "held": "#附件所列的@",
    "founded": "根据#制定的@",
}
ORDERS = [
    "废止{}。",
    "自2022年1月1日起废止{}。",
    "{}同时废止。",
    "现将{}予以废止。",
    "{}自2022年1月1日起停止执行。",
]


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("link", ["、", "和", "以及", "，", "\n", "；\n"])
@pytest.mark.parametrize("second", DESCRIBED)
@pytest.mark.parametrize("first", ["bare", "issued", "founded"])
def test_e1_e2_every_description_in_every_order(
    first: str, second: str, link: str, order: str
) -> None:
    """The same documents are repealed whatever describes them, links them or comes first."""

    objects = DESCRIBED[first].replace("@", "甲").replace("#", "《芦湾渔业管理办法》") + link
    objects += DESCRIBED[second].replace("@", "乙").replace("#", "丙")
    # "甲和丙附件所列的乙": the annexes may be those of both
    shared = second == "held" and "\n" not in link
    assert three(order.format(objects)) == ("URE" if shared else "RRE")


BLANKS = [
    "\n",
    "\r\n",
    "\n\u3000\u3000",
    " \n\n",
    " ",
    "\u3000",
    " " * 28,
    " " * 29,
    " " * 400,
    " " * 1600,
]
WRAPPED = {  # "|" marks where a line may end inside a phrase
    "废|止甲附|件|所|列|的|乙。": "ERE",
    "废止|甲|附件所列的乙|和|丙。": "ERR",
    "甲附件|所列的|乙同|时|废|止。": "ERE",
    "现将甲附件|所列的乙|予以|废止。": "ERE",
    "废止根|据甲|制|定|的|乙。": "ERE",
    "根据甲|制定的|乙同时|废止。": "ERE",
    "废止|市财政局|印|发|的甲|及|其附|件。": "REE",
    "废止甲|、|市财政局印发|的乙。": "RRE",
    "废止甲中|关于|补贴的|规定。": "EEE",
    "不|得|废止甲。": "EEE",
    "建|议|废止甲、|乙。": "EEE",
    "废止市水务局|印发的|下|列|文|件|：\n1.甲\n2.乙。": "RRE",
    "废止丙附件|所列的下列|文件：甲、|乙。": "RRE",
    "现将根据丙|制定的|下列|文件|予以|废止：\n（一）甲\n（二）乙。": "RRE",
}


@pytest.mark.parametrize(
    "blank", BLANKS, ids=[ascii(blank[:4]) + str(len(blank)) for blank in BLANKS]
)
@pytest.mark.parametrize("statement", WRAPPED)
def test_e2_g6_the_layout_inside_a_phrase_changes_nothing(statement: str, blank: str) -> None:
    pieces, expected = statement.split("|"), WRAPPED[statement]
    assert three("".join(pieces)) == expected
    for cut in range(1, len(pieces)):
        wrapped = "".join(pieces[:cut]) + blank + "".join(pieces[cut:])
        assert three(wrapped) == expected, repr(wrapped)
    assert three(blank.join(pieces)) == expected


@pytest.mark.parametrize(
    "blank", BLANKS, ids=[ascii(blank[:4]) + str(len(blank)) for blank in BLANKS]
)
@pytest.mark.parametrize(
    "template",
    [
        "废止《雁山水域保护办法》附件{}所列的《澄江渡运管理规定》。",
        "《雁山水域保护办法》附件{}所列的《澄江渡运管理规定》同时废止。",
        "废止根据《雁山水域保护办法》{}制定的《澄江渡运管理规定》。",
        "废止市水务局{}印发的《澄江渡运管理规定》。",
    ],
)
def test_g6_the_object_the_scope_and_the_quotation_survive_the_layout(
    template: str, blank: str
) -> None:
    text = SOURCE + template.format(blank)
    source = record(text, "丙办法", "c")
    (relation,) = [item for item in source.relations if item.kind.value == "repeals"]
    assert relation.target_title == "澄江渡运管理规定"
    assert relation.scope is RepealScope.WHOLE and relation.modality is EffectModality.DEFINITE
    evidence = relation.evidence
    assert text[evidence.start : evidence.end] == evidence.quote
    assert "废止" in evidence.quote and "《澄江渡运管理规定》" in evidence.quote
    holder = record("《雁山水域保护办法》\n本办法自2019年1月1日起施行。", "雁山水域保护办法", "t")
    result = PolicyKnowledgeBase([source, holder]).status_as_of("雁山水域保护办法", AS_OF)
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert not any("部分内容" in note for note in result.notes)


@pytest.mark.parametrize(
    ("statement", "expected"),
    [  # a line break that does end something
        ("甲同时废止\n市财政局印发的乙自2022年1月1日起施行。", "REE"),
        ("甲同时废止\n市财政局印发的乙继续有效。", "REE"),
        ("废止甲。\n附件所列的乙继续有效。", "REE"),
        ("废止甲\n第三条 本方案由市局负责解释。", "REE"),
        ("废止甲\n附件：废止文件目录", "REE"),
        ("废止甲\n根据乙制定的标准另行公布。", "REE"),
        ("废止甲\n由市财政局根据乙办理。", "REE"),
        ("废止甲附件\n乙。", "ERE"),
        ("废止甲附件\n2015年印发的乙。", "ERE"),
        ("执行甲\n停止执行乙。", "ERE"),
        ("一、废止甲\n二、执行乙", "REE"),
        ("甲自印发之日起施行\n乙同时废止。", "ERE"),
        ("1.甲\n2.乙\n停止收取相关费用。", "EEE"),
        ("关于有关事项的建议\n一、废止甲。", "REE"),
        ("废止市水务局印发的下列文件：\n1.甲\n2.乙\n丙继续有效。", "RRE"),
        ("根据丙制定的下列文件继续有效：\n1.甲\n2.乙", "EEE"),
        ("废止丙的下列规定：\n1.第三条\n2.第五条", "EEE"),
        ("废止丙和市水务局印发的下列文件：\n1.甲\n2.乙", "RRR"),
        ("废止丙以及下列文件：甲、乙。", "RRR"),
        ("废止附件所列的\n下列文件：\n乙", "ERE"),
        ("经市政府同意，废止\n甲第三条。", "EEE"),
        ("经市政府同意，废止\n甲第三条中列明的乙。", "ERE"),
    ],
)
def test_e1_e2_a_line_break_that_ends_something_is_kept(statement: str, expected: str) -> None:
    assert three(statement) == expected


@pytest.mark.parametrize(
    "statement", ["废止《丁办法》附件。", "废止《丁办法》\n附件。", "废止《丁办法》附\n件。"]
)
def test_e5_the_annex_alone_is_still_a_part(statement: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert any("部分内容" in note for note in result.notes)


@pytest.mark.parametrize("blank", ["\n", "\r\n", "\n\u3000\u3000", " \n\n", " ", " " * 60])
def test_e6_g6_the_date_and_the_moment_survive_the_layout(blank: str) -> None:
    pieces = ["自2", "02", "2年", "1月", "1日", "起", "废止《丁办法》。"]
    for cut in range(1, len(pieces)):
        wrapped = "".join(pieces[:cut]) + blank + "".join(pieces[cut:])
        (relation,) = repeals(wrapped).values()
        assert relation.modality is EffectModality.DEFINITE, repr(wrapped)
        assert relation.effective_from == date(2022, 1, 1), repr(wrapped)
    pieces = ["本", "办", "法", "施", "行", "后", "，", "《丁办法》同时废止。"]
    for cut in range(1, len(pieces)):
        wrapped = "".join(pieces[:cut]) + blank + "".join(pieces[cut:])
        assert status(wrapped).status is TemporalStatus.REPEALED_PER_STATEMENT, repr(wrapped)


@pytest.mark.parametrize("blank", ["\n", "\r\n", "\n\u3000\u3000", " ", " " * 60, " " * 400])
@pytest.mark.parametrize(
    "statement",
    [  # "|" marks where a line may end
        "待|新|系|统|上|线|后，废止《丁办法》。",
        "新平台建|成|后，《丁办法》同时废止。",
        "如|国|家|出台|新规|定，《丁办法》同时废止。",
        "《丁办法》自|平台|建|成|之日|起废止。",
        "经市政|府|批|准|后，《丁办法》废止。",
        "除|第|三|条|外，《丁办法》同时废止。",
        "废止《丁办法》，第三|条除|外。",
        "《丁办法》废止，自20|23年1月|1日起|生|效。",
        "《丁办法》已|于|2020|年废止。",
    ],
)
def test_e6_g6_the_condition_and_the_exception_survive_the_layout(
    statement: str, blank: str
) -> None:
    """A condition that is lost makes a definite repeal out of a conditional one."""

    def read(text: str) -> tuple[object, ...]:
        (relation,) = repeals(text).values()
        exceptions = ["".join(item.quote.split()) for item in relation.exceptions]
        return relation.modality, relation.condition, relation.effective_from, exceptions

    pieces = statement.split("|")
    expected = read("".join(pieces))
    for cut in range(1, len(pieces)):
        wrapped = "".join(pieces[:cut]) + blank + "".join(pieces[cut:])
        assert read(wrapped) == expected, repr(wrapped)


@pytest.mark.parametrize(
    "heading",
    [
        "办理流程如下\n经研究，",
        "工作要求\n今后，",
        "若干规定\n经研究决定，",
        "自来水公司\n本办法施行后，",
        "如皋市人民政府\n经研究，",
        "经济发展局\n经研究，",
        "各单位做好衔接\n此时，",
        "除夕值班安排\n经研究，",
        "各项工作完成\n一、",
    ],
)
def test_e4_e6_a_heading_above_makes_no_condition(heading: str) -> None:
    (relation,) = repeals(f"\n{heading}废止《丁办法》。").values()
    assert relation.modality is EffectModality.DEFINITE and relation.condition is None


LIST_HEADS = {
    "bare": "下列文件",
    "counted": "以下2件文件",
    "issued": "市水务局印发的下列文件",
    "held": "丙附件所列的下列文件",
    "founded": "根据丙制定的下列规范性文件",
    "both": "市水务局根据丙制定的下列文件",
    "compared": "与丙不一致的下列文件",
}
LIST_LAYOUTS = [
    "甲、乙。",
    "\n1.甲\n2.乙。",
    "\n（一）甲；\n（二）乙。",
    "\n甲\n乙。\n四、本方案由市局负责解释。",
    "\n1.市财政局印发的甲\n2.市财政局印发的乙。",
]


@pytest.mark.parametrize("layout", LIST_LAYOUTS)
@pytest.mark.parametrize("head", LIST_HEADS)
@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("废止{}：", "RRE"),
        ("经市政府同意，现决定废止{}：", "RRE"),
        ("自2022年1月1日起停止执行{}：", "RRE"),
        ("{}同时废止：", "RRE"),
        ("现将{}予以废止：", "RRE"),
        ("不得废止{}：", "EEE"),
        ("建议废止{}：", "EEE"),
    ],
)
def test_e1_e2_words_that_describe_a_whole_list(
    order: str, expected: str, head: str, layout: str
) -> None:
    assert three(order.format(LIST_HEADS[head]) + layout) == expected


@pytest.mark.parametrize(
    "unit", ["不得\n", "《丁办法》\n附件", "印发的\n", "下列\n文件", "原\n", "《丁办法》及其\n"]
)
def test_g6_the_time_grows_with_the_number_of_lines(unit: str) -> None:
    def fastest(count: int) -> float:
        text, taken = f"{SOURCE}废止{unit * count}。", []
        for _ in range(3):
            started = time.process_time()
            record(text, "丙办法", "c")
            taken.append(time.process_time() - started)
        return min(taken)

    fastest(100)
    assert fastest(400) < 9 * max(fastest(100), 0.0005)


def test_g6_the_titles_that_are_left_open_are_not_copied_for_each_line() -> None:
    """A count, and no clock: 12,800 lines used to copy 81,913,600 titles."""

    text = (
        f"{SOURCE}废止"
        + "《丁办法》及其\n" * 40
        + "现印发《戊办法》，请遵照执行。"
        + "《丁办法》及其\n" * 5
    )
    reader = _Reader(ExtractionContext.build("c", text, title="丙办法", kind=None))
    kept, sizes, copied = reader._open, [], 0
    for start, end in reader.sentences():
        before = len(kept)
        reader.read(start, end)
        if reader._open is not kept and reader._open:
            copied += before
        kept = reader._open
        sizes.append(len(kept))
    assert copied == 0
    assert sizes == [0, *range(1, 41), 0, *range(1, 6)]


@pytest.mark.parametrize("broken_at", [None, 0, 1, 150, 299])
@pytest.mark.parametrize("line", ["《第{}号办法》。", "《第{}号办法》。\n"])
def test_g6_only_the_titles_after_a_break_are_left_open(line: str, broken_at: int | None) -> None:
    listed = [line.format(number) for number in range(300)]
    if broken_at is not None:
        listed.insert(broken_at, "现印发《戊办法》，请遵照执行。")
    listed[-1] = listed[-1].replace("。", "；")
    text = f"{SOURCE}{''.join(listed)}自2022年1月1日起废止。"
    found = record(text, "丙办法", "c").relations
    names = [f"第{number}号办法" for number in range(broken_at or 0, 300)]
    assert [item.target_title for item in found] == names
    for item in found:
        assert text[item.evidence.start : item.evidence.end] == item.evidence.quote


def test_g6_fifty_coordinated_documents_and_a_long_sentence_are_read() -> None:
    titles = "、".join(f"《第{number}号办法》（甲发〔2015〕{number}号）" for number in range(50))
    assert len(repeals(f"{titles}同时废止。")) == 50
    assert len(repeals(f"废止{titles}。")) == 50
    listed = record(f"{SOURCE}下列文件予以废止：{titles}。", "丙办法", "c").relations
    assert len(listed) == 50 and max(len(item.evidence.quote) for item in listed) <= 1000
    lines = titles.replace("、", "\n")
    assert len(repeals(f"现将{lines}\n一并废止。")) == 50
    filler = "各有关单位应当做好组织实施工作" * 140
    assert len(filler) > 2000
    assert list(repeals(f"{filler}，《丁办法》同时废止。")) == ["丁办法"]


@pytest.mark.parametrize("blank", ["\n", " ", "\u3000\n"])
@pytest.mark.parametrize(
    "before",
    [
        "",
        "废止",
        "《丁办法》",
        "废止《丁办法》",
        "《丁办法》等",
        "自2022年1月1日起",
        "下列文件",
        "1.",
    ],
)
def test_g6_a_run_of_blanks_is_read_once(before: str, blank: str) -> None:
    """Neighbouring blank matches divided one run in every possible way: seconds for 200
    blanks after "废止", and for 400 after a title. Now each case takes milliseconds, so the
    limit leaves room for a slow machine only."""

    started = time.perf_counter()
    record(f"{SOURCE}\n{before}{blank * 400}继续有效。", "丙办法", "c")
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize("ending", ["继续有效。", "由市局负责解释。", "一并废止。", ""])
@pytest.mark.parametrize("line", ["\n", " \n", "\n\n", "。\n", "；\n"])
def test_g6_a_long_list_takes_no_exponential_time(line: str, ending: str) -> None:
    listed = line.join(f"《第{number}号办法》（甲发〔2015〕{number}号）" for number in range(60))
    started = time.perf_counter()
    record(f"{SOURCE}\n{listed}{ending}", "丙办法", "c")
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize("blank", [" ", "\u3000", "\n"])
@pytest.mark.parametrize(
    "template",
    [
        "《丁办法》{}同时废止。",
        "废止{}《丁办法》。",
        "废止《丁办法》附件{}所列的《戊办法》。",
        "废止《丁办法》{}《戊办法》。",
        "《丁办法》（甲发〔2015〕1号）{}同时废止。",
        "本办法有效期{}三年。",
        "本办法有效期{}继续有效。",
    ],
)
def test_g6_the_time_grows_with_the_length_of_a_run_of_blanks(template: str, blank: str) -> None:
    """Four times the blanks: about 4 times the time, and 16 times if it grew quadratically."""

    def fastest(count: int) -> float:
        text, taken = template.format(blank * count), []
        for _ in range(5):
            started = time.process_time()
            record(text, "丙办法", "c")
            taken.append(time.process_time() - started)
        return min(taken)

    fastest(400)
    assert fastest(1600) < 9 * max(fastest(400), 0.0005)


@pytest.mark.parametrize(
    "unit",
    ["《{}号办法》第三条和", "《{}号办法》中", "根据《{}号办法》和", "《{}号办法》附件所列的"],
)
def test_g6_the_time_grows_with_the_number_of_titles(unit: str) -> None:
    """Four times the titles in one clause: about 4 times the time, 16 times if quadratic."""

    def fastest(count: int) -> float:
        text, taken = "".join(map(unit.format, range(100, 100 + count))) + "同时废止。", []
        for _ in range(3):
            started = time.process_time()
            record(text, "丙办法", "c")
            taken.append(time.process_time() - started)
        return min(taken)

    fastest(50)
    assert fastest(200) < 9 * max(fastest(50), 0.0005)


def _past_the_list(after: str) -> str:
    """How each title read the rest of its list before the titles shared it."""

    listed = re.match(
        rf"(?P<part>{nouns.PARTS.pattern})"
        rf"(?:(?:以及|[、和与及])\s*+《[^《》]*+》(?:{nouns.PARTS.pattern}|\s*+))++",
        after[:2000],
    )
    return after if listed is None else listed.group("part") + after[listed.end() :]


def test_g6_a_list_that_is_read_once_ends_where_it_did() -> None:
    choose = random.Random(3)
    parts = (
        "第三条",
        "的第三条",
        "附件",
        "",
        " ",
        "部分条款",
        "的收费标准",
        "第三条的",
        "\n",
        "乱",
    )
    joined = ("和", "、", "以及", " 与 ", "，", "")
    for _ in range(600):
        clause = "".join(
            f"《{'甲' * choose.choice((1, 3, 40, 200))}》{choose.choice(parts)}"
            f"{choose.choice(joined[:4] if choose.random() < 0.93 else joined)}"
            for _ in range(choose.choice((2, 5, 20, 90)))
        ) + choose.choice(("予以撤销", "第三条予以撤销", "", "同时废止"))
        lists, stop = nouns.ListsAfter(clause), len(clause) - choose.choice((0, 0, 1, 3))
        starts = [mark.end() for mark in re.finditer("》", clause) if mark.end() <= stop]
        choose.shuffle(starts)
        for start in starts[:12]:
            assert lists.without(start, stop) == _past_the_list(clause[start:stop])


def test_g6_the_rest_of_a_list_is_not_read_again_for_each_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """800 titles: 1,429,665 characters when each title read the list, 23,541 now."""

    read = [0]

    class Counted:
        def __init__(self, pattern: re.Pattern[str]) -> None:
            self._pattern = pattern

        def match(self, *arguments: Any) -> re.Match[str] | None:
            found = self._pattern.match(*arguments)
            read[0] += found.end() - found.start() if found else 0
            return found

    for name in ("_FIRST_LISTED", "_NEXT_LISTED"):
        monkeypatch.setattr(nouns, name, Counted(getattr(nouns, name)))
    text = "".join(f"《{number}号办法》第三条和" for number in range(100, 900)) + "同时废止。"
    record(text, "丙办法", "c")
    assert 0 < read[0] < 4 * len(text)


# --- the fourth review: the same causes in other words ------------------------------------


@pytest.mark.parametrize("name", OPENED)
def test_an_opened_set_is_the_one_that_was_sealed(name: str) -> None:
    raw = DEV_SET.with_name(name).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == OPENED[name]


@pytest.mark.parametrize("have", ["发生", "产生", "具有", "拥有", "享有", "发挥"])
@pytest.mark.parametrize("when", ["", "自本办法施行时起", "自本办法施行起", "自2022年1月1日起"])
def test_e7_no_longer_having_effect_is_a_repeal(have: str, when: str) -> None:
    result = status(f"《丁办法》{when}不再{have}法律效力。")
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "ending",
    [
        "不再管用",
        "不再算数",
        "不再起作用",
        "不再约束各单位",
        "不再是办理依据",
        "不再援用",
        "不再对各单位具有约束力",
        "效力归零",
        "效力至此完结",
        "效力灭失",
        "失其约束力",
        "自此不作为依据",
        "不宜再沿用",
        "不予保留",
        "不予沿用",
        "不作现行依据",
        "予以撤下",
        "予以清除",
        "予以剔除",
        "已无实际作用",
        "的使命已告完成",
        "转为历史资料",
        "停摆",
        "让位于本办法",
        "由本办法接替",
    ],
)
def test_e8_an_ending_in_other_words_is_refused_and_quoted(ending: str) -> None:
    result = status(f"《丁办法》{ending}。")
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert f"《丁办法》{ending}" in {item.quote for item in result.evidence}
    assert not any(CORPUS_CAVEAT in note for note in result.notes)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》效力不变。",
        "《丁办法》不影响合同效力。",
        "《丁办法》的效力等级高于本办法。",
        "《丁办法》不再另行公布。",
        "《丁办法》不再重复规定的内容，按本办法执行。",
        "《丁办法》予以保留。",
        "现将《丁办法》予以公布。",
        "《丁办法》核发的证书不再有效。",
        "按《丁办法》签订的协议不再具有约束力。",
        "《丁办法》没有规定的事项，适用本办法。",
    ],
)
def test_e8_words_about_something_else_change_nothing(statement: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》被废止的日期另行确定",
        "《丁办法》废止的时间由市政府另行公布",
        "《丁办法》停止执行的具体安排另行通知",
        "废止《丁办法》的时间另行确定",
        "关于《丁办法》是否废止，另行研究",
        "据悉，《丁办法》已经废止且不再恢复",
    ],
)
def test_e8_a_refusal_quotes_the_whole_sentence(statement: str) -> None:
    result = status(f"{statement}。")
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert statement in {item.quote for item in result.evidence}


@pytest.mark.parametrize("verb", ["适用", "执行", "沿用", "按照", "启用", "改用", "以"])
@pytest.mark.parametrize("which", ["", "市水务局印发的", "2015年印发的", "新的"])
@pytest.mark.parametrize("mark", ["，", "；", "、"])
@pytest.mark.parametrize("lead", ["", "《戊细则》施行后", "自2022年1月1日起"])
def test_e2_the_document_that_applies_instead_is_not_repealed(
    lead: str, verb: str, which: str, mark: str
) -> None:
    statement = f"{lead}{verb}{which}《丁办法》{mark}《己标准》同时废止。"
    found = status(statement).status
    assert found is not TemporalStatus.REPEALED_PER_STATEMENT
    if mark != "、":
        assert found is TemporalStatus.EFFECTIVE_NO_END_STATED
        assert repeals(statement)["己标准"].modality is EffectModality.DEFINITE


@pytest.mark.parametrize("ended", ["停止执行", "停止适用", "不再适用", "停止使用"])
def test_e2_ending_the_use_of_a_document_is_no_such_role(ended: str) -> None:
    result = status(f"{ended}市水务局印发的《丁办法》、《己标准》。")
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "statement",
    ["《丁办法》\n附件停止使用\n《戊细则》继续有效。", "《丁办法》\n第三条废止\n《戊细则》"],
)
def test_e5_a_line_with_a_predicate_is_no_lone_part(statement: str) -> None:
    assert repeals(statement)["丁办法"].scope is RepealScope.PARTIAL


THINGS = [
    "所涉运输协议",
    "所涉合同",
    "所定收费标准",
    "所设许可事项",
    "所列收费项目",
    "项下运输协议",
    "涉及的协议",
]


@pytest.mark.parametrize("thing", THINGS)
@pytest.mark.parametrize("form", ["《丁办法》{}不再执行。", "现废止《丁办法》{}。"])
def test_e2_what_a_document_governs_is_not_the_document(form: str, thing: str) -> None:
    assert status(form.format(thing)).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("words", ["规定的内容", "的规定", "所定内容", "所作规定", "的全部条款"])
def test_e8_all_that_a_document_says_is_not_something_else(words: str) -> None:
    assert status(f"《丁办法》{words}不再执行。").status is TemporalStatus.REPEAL_UNRESOLVED


MOMENTS = [
    "施行前印发的",
    "实施之前制定的",
    "生效以前发布的",
    "印发后出台的",
    "施行之日前印发的",
    "施行前市水务局印发的",
    "出台之前由市水务局发布的",
    "施行前有效的",
    "施行期间印发的",
    "公布时已有的",
    "出台前的",
    "施行后继续执行的",
]
FORMS = [
    "废止{}。",
    "{}同时废止。",
    "现将{}予以废止。",
    "自2022年1月1日起，停止执行{}。",
    "废止《己标准》和{}。",
]


@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("form", FORMS)
def test_e2_a_document_that_names_the_moment_is_not_repealed(form: str, moment: str) -> None:
    marker = form.format(f"《丁办法》{moment}《戊细则》")
    assert status(marker).status is TemporalStatus.EFFECTIVE_NO_END_STATED
    found = status(form.format(f"《戊细则》{moment}《丁办法》"))
    assert found.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize("moment", MOMENTS)
def test_e2_the_moment_may_describe_a_list(moment: str) -> None:
    listed = f"《戊细则》{moment}下列文件：\n1.《丁办法》\n2.《己标准》"
    found = status(f"停止执行{listed}")
    assert found.status is TemporalStatus.REPEALED_PER_STATEMENT
    marker = f"停止执行《丁办法》{moment}下列文件：\n1.《戊细则》\n2.《己标准》"
    assert status(marker).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("废止在《戊细则》施行前印发的《丁办法》。", TemporalStatus.REPEALED_PER_STATEMENT),
        ("废止早于《戊细则》印发的《丁办法》。", TemporalStatus.REPEALED_PER_STATEMENT),
        ("废止早于《丁办法》印发的《戊细则》。", TemporalStatus.EFFECTIVE_NO_END_STATED),
        ("不得废止《戊细则》施行前印发的《丁办法》。", TemporalStatus.EFFECTIVE_NO_END_STATED),
        ("《戊细则》施行前已经废止的《丁办法》。", TemporalStatus.REPEAL_UNRESOLVED),
        # another verb has the second title as its object
        (
            "《丁办法》施行后执行市水务局印发的《戊细则》，不再执行。",
            TemporalStatus.REPEAL_UNRESOLVED,
        ),
        # it may be a second moment or a second object
        ("《丁办法》和《戊细则》施行前印发的《己标准》废止。", TemporalStatus.REPEAL_UNRESOLVED),
    ],
)
def test_e2_the_moment_with_other_words(statement: str, expected: TemporalStatus) -> None:
    assert status(statement).status is expected


@pytest.mark.parametrize(
    ("statement", "quote"),
    [
        ("《丁办法》自2027年6月1日起废止。", "《丁办法》自2027年6月1日起废止"),
        ("《戊细则》与《丁办法》自2027年6月1日起废止。", "《丁办法》自2027年6月1日起废止"),
        ("决定自2027年6月1日起废止《丁办法》。", "废止《丁办法》"),
        ("废止《丁办法》第七条第二款。", "废止《丁办法》"),
        ("仅废止《丁办法》附件一。", "废止《丁办法》"),
        ("拟废止《丁办法》。", "拟废止《丁办法》"),
    ],
)
def test_g1_a_statement_that_a_note_speaks_of_is_quoted(statement: str, quote: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    cited = {item.document_id for item in result.evidence}
    assert cited == {"c", "d"}
    assert any(quote in item.quote for item in result.evidence)


PART_LINES = ["第三条", "附件", "附件一", "附表", "第二章", "部分条款", "第三条第二款"]


@pytest.mark.parametrize("part", PART_LINES)
@pytest.mark.parametrize(
    "form",
    [
        "下列文件同时废止：\n1.《丁办法》\n{}\n2.《戊细则》。",
        "下列文件同时废止：\n1.《戊细则》\n2.原《丁办法》（甲发〔2015〕1号）\n　　{}\n3.《己标准》",
        "废止下列文件：\n《丁办法》\n{}\n《戊细则》",
        "《丁办法》\n{}\n《戊细则》同时废止。",
        "废止《丁办法》\r\n{}\r\n《戊细则》",
    ],
)
def test_e8_a_lone_part_below_a_title_leaves_its_repeal_open(form: str, part: str) -> None:
    result = status(form.format(part))
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize("part", PART_LINES)
@pytest.mark.parametrize(
    ("form", "expected"),
    [
        # the numbers go on: the list does too
        ("下列文件同时废止：\n1.《戊细则》\n{}\n2.《丁办法》。", "repealed_per_statement"),
        ("《戊细则》\n{}\n《丁办法》同时废止。", "repealed_per_statement"),
        # it may stand under a heading
        ("废止《戊细则》\n{}\n《丁办法》", "repeal_unresolved"),
        ("废止下列文件：\n《戊细则》\n{}\n《丁办法》\n《己标准》", "repeal_unresolved"),
        # a new list begins
        (
            "下列文件同时废止：\n1.《己标准》\n2.《戊细则》\n{}\n1.《丁办法》",
            "effective_no_end_stated",
        ),
    ],
)
def test_e1_the_title_below_a_lone_part(form: str, expected: str, part: str) -> None:
    assert status(form.format(part)).status.value == expected


@pytest.mark.parametrize(
    "statement",
    [
        "废止《丁办法》。\n第三条\n本办法由市水务局解释。",
        "废止《丁办法》\n第三条\n本办法由市水务局解释。",
        "下列文件同时废止：\n1.《戊细则》\n2.《丁办法》。\n第三条\n本办法由市水务局解释。",
        "下列文件同时废止：\n1.《丁办法》\n2.《戊细则》\n附件\n收费标准",
        "下列文件同时废止：\n1.《戊细则》\n2.《丁办法》\n附件\n1.《己标准》",
        "《丁办法》同时废止。\n附件\n《戊细则》",
    ],
)
def test_e1_a_heading_after_a_complete_statement_changes_nothing(statement: str) -> None:
    assert status(statement).status is TemporalStatus.REPEALED_PER_STATEMENT


# --- fifth review of dae2e1d: lengths in words that are not known, and shared days --------


EQUALS = (
    "共 为 共计 总共 合计 一共 定为 确定为 统一为 为期 共为 自施行之日起共 自施行之日起，共 ：共"
)


@pytest.mark.parametrize("name", ["执行期限", "有效期", "有效期限", "试行期", "实施时限"])
@pytest.mark.parametrize("link", ["", *EQUALS.split()])
def test_v4_a_word_for_equals_does_not_hide_the_length(name: str, link: str) -> None:
    ended = own_status(f"\n第十条 本办法{name}{link}九年。")
    going_on = own_status(f"\n第十条 本办法{name}{link}十年。")
    assert ended.status is TemporalStatus.EXPIRED_PER_VALIDITY
    assert going_on.status is TemporalStatus.WITHIN_STATED_VALIDITY
    facts = record(f"{TARGET}\n第十条 本办法{name}{link}九年。", "丁办法", "d").facts
    assert "validity_unattributed" not in facts  # read once, and not doubted as well


@pytest.mark.parametrize(
    "statement",
    [
        "本办法有效期不超过六年",
        "本办法有效期约为六年",
        "本办法有效期延长六年",
        "本办法有效期最长六年",
        "本办法有效期六年以上",
        "本办法有效期为六年以内",
        "本办法有效期由市政府核定为六年",
        "本办法有效期（含试运行期）为六年",
        "本办法有效期六周年",
        "本办法有效期180天",
        "本办法有效期半年",
        "本办法有效期为施行后六年",
        "本办法有效期限届满六年",
        "本办法期限六年",
        "本办法的年限为六年",
        "本办法有效年限为六年",
        "本办法试行，为期六年",
        "本办法执行六年",
        "本办法施行六年后自动失效",
        "本办法施行六年，自动失效",
        "有效期最长不超过六年",
    ],
)
def test_v4_a_length_that_is_not_understood_leaves_the_end_open(statement: str) -> None:
    result = own_status(f"\n第十条 {statement}。")
    assert result.status is TemporalStatus.UNKNOWN
    assert any("无法确认具体时长" in note for note in result.notes)
    assert not any("未载明有效期" in note for note in result.notes)
    assert any(item.quote in statement for item in result.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "许可证有效期共六年",
        "许可证有效期不超过六年",
        "本办法核发的许可证执行期限共六年",
        "《戊办法》有效期共六年",
        "《戊办法》有效期延长六年",
        "补贴执行期限最长六年",
        "资质有效期延长两年",
        "本办法有效期内，补贴共六年",
        "本办法有效期届满前六个月，应当组织评估",
        "本办法有效期内连续三年达标的，给予奖励",
        "本办法已施行三年",
        "已施行三年",
        "本办法印发多年。该办法已执行三年",
        "本办法已经实施三年",
        "本办法实施三年来，成效明显",
        "本办法施行满一年，应当开展评估",
        "本办法规定的期限为六十日",
        "在法定期限六十日内提出申请",
        "执行期限超过六年的，不予支持",
        "有效期不足六个月的，应当换证",
        "执行时间：每年3月1日至5月31日，共92天",
        "专项行动为期三年",
    ],
)
def test_v1_other_lengths_say_nothing_of_the_policy(statement: str) -> None:
    result = own_status(f"\n第十条 {statement}。")
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "statement",
    [
        "对《丁办法》作废止决定。",
        "对《丁办法》作出废止决定。",
        "对《丁办法》作出予以废止的决定。",
        "对《丁办法》作废止处理。",
        "《丁办法》予以废止处理。",
        "将《丁办法》作失效处理。",
        "现作出废止《丁办法》的决定。",
        "对《丁办法》、《戊细则》进行废止。",
        "《丁办法》作废。",
        "《丁办法》与《戊细则》同日予以废止。",
        "《戊细则》与《丁办法》同日予以废止。",
        "《戊细则》《丁办法》当日废止。",
        "本办法自2021年1月1日起施行，《丁办法》同日废止。",
        "废止《戊细则》，《丁办法》同日失效。",
    ],
)
def test_e1_acts_of_repeal_and_a_shared_day(statement: str) -> None:
    assert status(statement).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("对《丁办法》不作废止决定。", "effective_no_end_stated"),
        ("对《丁办法》尚未作出废止决定。", "effective_no_end_stated"),
        ("对《丁办法》暂不作废止处理。", "effective_no_end_stated"),
        ("对《丁办法》拟作废止决定。", "effective_no_end_stated"),
        ("对依据《丁办法》核发的许可证作废止处理。", "effective_no_end_stated"),
        ("《丁办法》核发的许可证同日废止。", "effective_no_end_stated"),
        ("对《丁办法》第三条作废止处理。", "effective_no_end_stated"),
        ("对《丁办法》作出了废止决定。", "repeal_unresolved"),
        ("对《丁办法》已作废止决定。", "repeal_unresolved"),
        ("对《丁办法》作部分废止决定。", "repeal_unresolved"),
        ("对《丁办法》作废止决定的，应当公告。", "repeal_unresolved"),
        ("对《丁办法》作废止决定的程序另行规定。", "repeal_unresolved"),
        ("市政府作出废止《丁办法》的决定前，应当听证。", "repeal_unresolved"),
        ("作出废止《丁办法》的决定，应当听证。", "repeal_unresolved"),
        ("废止《丁办法》的决定已经印发。", "repeal_unresolved"),
        ("废止《丁办法》的决定。", "repeal_unresolved"),
        ("新系统上线后，《丁办法》同日废止。", "repeal_unresolved"),
        ("《戊细则》废止日期为2023年1月1日，《丁办法》同日废止。", "repeal_unresolved"),
    ],
)
def test_e3_e4_acts_that_are_not_or_not_clearly_a_repeal(statement: str, expected: str) -> None:
    assert status(statement).status.value == expected


@pytest.mark.parametrize("shared", ["同时", "同日", "一并"])
@pytest.mark.parametrize(
    "before",
    [
        "《戊细则》自2023年1月1日起废止，",
        "《戊细则》自2023年1月1日起废止；",
        "《戊细则》自2023年1月1日起废止。",
        "《戊细则》自2023年1月1日起停止执行，",
        "《戊细则》自2023年1月1日起施行，",
        "自2023年1月1日起，《戊细则》废止，",
        "2023年1月1日《戊细则》施行，",
    ],
)
def test_e6_the_day_of_another_document_is_shared(before: str, shared: str) -> None:
    statement = f"{before}《丁办法》{shared}废止。"
    assert status(statement, date(2022, 6, 1)).status is TemporalStatus.EFFECTIVE_NO_END_STATED
    after = status(statement, date(2023, 6, 1))
    assert after.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert any("2023年1月1日" in item.quote for item in after.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "《戊细则》有效期至2023年1月1日，《丁办法》同时废止。",
        "《戊细则》自2023年1月1日起废止，经研究，《丁办法》同时废止。",
        "1.《戊细则》自2023年1月1日起废止。\n2.《丁办法》同时废止。",
        "《戊细则》自2023年1月1日起废止，《丁办法》废止。",
        "自2023年1月1日起适用《戊细则》，自2024年1月1日起适用《己标准》，《丁办法》同时废止。",
        "新系统2023年1月1日上线，《丁办法》同日废止。",
    ],
)
def test_e6_a_later_day_whose_role_is_not_plain_decides_nothing(statement: str) -> None:
    assert status(statement, date(2022, 6, 1)).status is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize(
    "statement",
    [
        "本办法自2021年1月1日起施行，有效期至2028年12月31日，《丁办法》同时废止。",
        "本办法自2021年1月1日起施行。有效期至2028年12月31日。《戊细则》、《丁办法》同时废止。",
        "《戊细则》自2023年1月1日起废止，本办法自2021年1月1日起施行，《丁办法》同时废止。",
        "根据2020年5月1日印发的《戊细则》，《丁办法》同时废止。",
        "第十条 许可证有效期至2028年12月31日。\n第十一条 《丁办法》同时废止。",
    ],
)
def test_e6_a_day_of_the_document_or_of_a_thing_is_not_shared(statement: str) -> None:
    result = status(statement, date(2022, 6, 1))
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize("extend", ["延长", "顺延", "延续"])
@pytest.mark.parametrize("day", ["2025年12月31日", "2025年底"])
def test_v4_a_term_extended_to_a_day_ends_on_that_day(extend: str, day: str) -> None:
    documents = [record(f"{TARGET}\n本办法有效期{extend}至{day}。", "丁办法", "d")]
    base = PolicyKnowledgeBase(documents)
    before, after = (base.status_as_of("丁办法", date(year, 6, 1)) for year in (2025, 2026))
    assert before.status is TemporalStatus.WITHIN_STATED_VALIDITY
    assert after.status is TemporalStatus.EXPIRED_PER_VALIDITY


@pytest.mark.parametrize("first", ["本办法有效期八年", "本办法有效期至2022年12月31日"])
@pytest.mark.parametrize(
    "then",
    [
        "，期满后延长两年",
        "，到期自动续期两年",
        "，延续两年",
        "。有效期届满后自动延长两年",
        "。\n经市政府同意，本办法有效期延长两年",
        "，期满后顺延至2025年12月31日",
    ],
)
def test_v2_an_extended_term_has_not_ended_with_the_first(first: str, then: str) -> None:
    base = PolicyKnowledgeBase([record(f"{TARGET}\n{first}{then}。", "丁办法", "d")])
    assert base.status_as_of("丁办法", date(2021, 6, 1)).status is (
        TemporalStatus.WITHIN_STATED_VALIDITY
    )
    result = base.status_as_of("丁办法", AS_OF)
    assert result.status is TemporalStatus.UNKNOWN
    assert any("延" in item.quote or "续" in item.quote for item in result.evidence)
    assert any("延长" in note for note in result.notes)


@pytest.mark.parametrize(
    "then",
    [
        "，可延长两年",
        "，期满不再延长两年",
        "。许可证有效期届满后延长两年",
        "。补贴期限延长两年",
        "。审核时间延长十日",
        "。申请延长十日的，应当说明理由",
    ],
)
def test_v1_what_extends_nothing_of_the_policy(then: str) -> None:
    result = own_status(f"\n本办法有效期八年{then}。")
    assert result.status is TemporalStatus.EXPIRED_PER_VALIDITY


@pytest.mark.parametrize("day", ["原则上到2025年12月31日", "最晚至2025年12月31日"])
def test_v4_a_day_that_is_not_plainly_the_end_leaves_it_open(day: str) -> None:
    result = own_status(f"\n本办法有效期{day}。")
    assert result.status is TemporalStatus.UNKNOWN


PIECES = ["本办法有效期", "有效期限为期约", "本办法施行", "同日", "共", " ", "\n", "自动 "]
# many terms in one sentence: whose each one is was looked for again from the start (G6)
PIECES += [
    "\n有效期",
    "，有效期",
    "，执行期限共",
    "延长至2026年",
    "该办法执行期限共\n",
    "两年有效期",
]


@pytest.mark.parametrize("piece", [*PIECES, "延长 ", "期满 ", "延长两年"])
def test_the_fifth_review_rules_take_no_quadratic_time(piece: str) -> None:
    text = SOURCE + (piece * 12000)[:12000]
    begin = time.perf_counter()
    record(text, "丙办法", "c")
    assert time.perf_counter() - begin < 5


def test_v3_a_long_text_without_marks_names_no_holder() -> None:
    result = own_status("\n" + "序号 名称 数量 " * 60 + "有效期八年")
    assert result.status is TemporalStatus.UNKNOWN


DESCRIPTIONS = [
    "市水务局印发的",
    "2015年印发的",
    "由市水务局牵头制定的",
    "经市政府批准印发的",
    "市水务局、市财政局联合印发的",
    "我市现行的",
    "此前施行的",
]
ENDINGS = [
    "，自2022年10月1日起废止。",
    "，于2022年10月1日停止执行。",
    "，现予废止。",
    "，同时废止。",
    "，不再执行。",
    "，经研究，予以废止。",
    "\n自2022年10月1日起废止。",
]


@pytest.mark.parametrize("described", DESCRIPTIONS)
@pytest.mark.parametrize("ending", ENDINGS)
def test_e1_a_described_title_is_the_subject_after_a_comma(described: str, ending: str) -> None:
    plain, result = (status(f"{lead}《丁办法》{ending}") for lead in ("", described))
    assert plain.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert result.evidence


@pytest.mark.parametrize("lead", ["根据", "依照", "继续执行", "为贯彻", "自即日起执行"])
@pytest.mark.parametrize("described", DESCRIPTIONS)
@pytest.mark.parametrize("then", ["，《戊细则》同时废止。", "，《戊细则》自2022年10月1日起废止。"])
def test_e2_a_described_basis_is_not_repealed_with_the_next_title(
    lead: str, described: str, then: str
) -> None:
    found = repeals(f"{lead}{described}《丁办法》{then}")
    assert "戊细则" in found and "丁办法" not in found


@pytest.mark.parametrize("described", DESCRIPTIONS)
def test_e8_an_order_to_apply_in_other_words_is_never_a_plain_repeal(described: str) -> None:
    result = status(f"各单位应当执行{described}《丁办法》，《戊细则》同时废止。")
    assert result.status is not TemporalStatus.REPEALED_PER_STATEMENT


KINDS_OF_DOCUMENTS = [
    "规章",
    "法规",
    "地方性法规",
    "政府规章",
    "行政规范性文件",
    "技术标准",
    "规章制度",
    "管理规程",
    "红头文件",
]
LIST_HEADINGS = [
    "现废止以下{}：",
    "以下{}予以废止：",
    "下列{}，自2022年10月1日起废止：",
    "决定停止执行下列2件{}：",
    "废止的{}有：",
    "废止{}目录",
    "一、废止的{}",
    "以下{}现予废止，具体为：",
]
LISTS = [
    "\n1.《丁办法》\n2.《戊细则》。",
    "\n（一）《丁办法》；\n（二）《戊细则》",
    "\n（一）市水务局印发的《丁办法》\n（二）《戊细则》",
    "\n市水务局印发的《丁办法》\n《戊细则》",
]


@pytest.mark.parametrize("kind", ["文件", *KINDS_OF_DOCUMENTS])
@pytest.mark.parametrize("heading", LIST_HEADINGS)
@pytest.mark.parametrize("items", LISTS)
def test_e1_a_list_is_read_whatever_its_documents_are_called(
    kind: str, heading: str, items: str
) -> None:
    found = repeals(heading.format(kind) + items)
    assert {"丁办法", "戊细则"} <= set(found)
    result = status(heading.format(kind) + items)
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize("kind", ["材料", "文档", "东西", "附件"])
@pytest.mark.parametrize("heading", ["现废止以下{}：", "决定停止执行以下{}：", "以下{}予以废止："])
@pytest.mark.parametrize(
    "items", [*LISTS, "《丁办法》、《戊细则》。", "原《丁办法》、《戊细则》。"]
)
def test_e8_a_list_under_a_noun_that_is_not_known_is_not_passed_over(
    kind: str, heading: str, items: str
) -> None:
    result = status(heading.format(kind) + items)
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》试行多年，由市水务局予以废止。",
        "《丁办法》，由市水务局牵头制定的《戊细则》同时废止。",
        "《丁办法》，适用于城区的《戊细则》同时废止。",
        "市水务局印发的《丁办法》已不适应需要，经清理评估予以废止。",
    ],
)
def test_e8_a_title_left_without_words_of_its_own_is_said(statement: str) -> None:
    result = status(statement)
    assert result.status in {
        TemporalStatus.REPEAL_UNRESOLVED,
        TemporalStatus.REPEALED_PER_STATEMENT,
    }


@pytest.mark.parametrize("described", ["", *DESCRIPTIONS])
@pytest.mark.parametrize(
    "statement",
    [
        "{}《丁办法》继续有效，《戊细则》同时废止。",
        "{}《丁办法》核发的许可证，自2022年10月1日起废止。",
        "{}《丁办法》设立的临时站点，同时废止。",
        "{}《丁办法》不予废止。",
        "{}《丁办法》，不得擅自废止。",
        "违反{}《丁办法》的，许可证予以废止。",
        "{}《丁办法》自2022年10月1日起施行，《戊细则》同时废止。",
        "现将{}《丁办法》印发给你们。旧版许可证同时废止。",
    ],
)
def test_e2_what_ends_is_something_else_than_the_described_title(
    described: str, statement: str
) -> None:
    result = status(statement.format(described))
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "statement",
    [
        "以下规章继续有效：\n1.《丁办法》\n2.《戊细则》",
        "以下规章不予废止：\n1.《丁办法》\n2.《戊细则》",
        "请按以下规章执行：\n1.《丁办法》\n现废止以下规章：\n1.《戊细则》",
        "废止工作依据以下规章开展：\n1.《丁办法》\n2.《戊细则》",
        "临时措施终止后，继续执行以下规章：\n1.《丁办法》\n2.《戊细则》",
        "清理废止工作结束后，保留以下材料：\n1.《丁办法》\n2.《戊细则》",
    ],
)
def test_e2_a_list_with_another_role_ends_nothing(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "piece",
    [
        "《丁办法》，由市水务局予以废止，",
        "《丁办法》试行多年，现予废止，",
        "废止以下材料：《丁办法》，",
        "《丁办法》，由市水务局制定的",
        "废止规章目录\n",
        "以下管理",
        "《丁办法》核发的许可证，",
        "，由市水务局",
        "，市水务局自2022年10月1日起",
        "《丁办法》（已废止）；",
        "《丁办法》；予以废止。",
    ],
)
def test_the_sixth_review_rules_take_no_quadratic_time(piece: str) -> None:
    text = SOURCE + (piece * 12000)[:12000] + "同时废止。"
    begin = time.perf_counter()
    record(text, "丙办法", "c")
    assert time.perf_counter() - begin < 5


@pytest.mark.parametrize("kind", ["文件", "规章"])
@pytest.mark.parametrize("above", ["请按以下{}执行：\n1.《丁办法》", "1.《丁办法》", "《丁办法》"])
def test_e1_e2_a_list_with_its_own_heading_leaves_the_line_above_alone(
    kind: str, above: str
) -> None:
    text = f"{above.format(kind)}\n现废止以下{kind}：\n1.《戊细则》"
    assert status(text).status is TemporalStatus.EFFECTIVE_NO_END_STATED
    found = repeals(text)
    assert "丁办法" not in found
    assert found["戊细则"].modality is EffectModality.DEFINITE


def test_e8_an_unfinished_line_above_a_list_is_not_passed_over() -> None:
    result = status("《丁办法》、\n以下文件同时废止：\n1.《戊细则》")
    assert result.status is not TemporalStatus.EFFECTIVE_NO_END_STATED


HANGING_ENDINGS = [
    "，予以撤销。",
    "，已被本办法取代。",
    "，自2022年10月1日起不再作为依据。",
    "，到期后废止。",
    "，市水务局决定自2022年10月1日起废止。",
    "；自2022年10月1日起废止。",
    "（已废止）。",
    "（自2022年10月1日起废止）。",
    "试行多年，予以撤销。",
]


@pytest.mark.parametrize("lead", ["", "市水务局", "原", "现行", "市水务局印发的", "2.", "其中，"])
@pytest.mark.parametrize("ending", HANGING_ENDINGS)
def test_e8_an_ending_after_a_pause_is_never_passed_over(lead: str, ending: str) -> None:
    result = status(f"{lead}《丁办法》{ending}")
    assert result.status in {
        TemporalStatus.REPEAL_UNRESOLVED,
        TemporalStatus.REPEALED_PER_STATEMENT,
    }
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》，原许可证予以撤销。",
        "《丁办法》，由市水务局收回许可证。",
        "《丁办法》，不予撤销。",
        "《丁办法》，本办法同时废止。",
        "《丁办法》的站点，由市水务局撤销。",
        "《丁办法》规定的站点，已被撤销。",
        "《丁办法》规定，许可证到期终止。",
        "《丁办法》施行后，临时站点被撤销。",
        "违反《丁办法》，由市水务局撤销。",
        "按照《丁办法》，由市水务局撤销。",
        "根据《丁办法》；现予废止。",
        "《丁办法》（未废止）。",
        "《丁办法》（继续有效，不废止）。",
        "《丁办法》；同时废止《戊细则》。",
    ],
)
def test_e2_an_ending_after_a_pause_that_is_of_something_else(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "why", ["已不适应需要，", "运行多年，", "内容已被新规定涵盖，", "经评估，"]
)
@pytest.mark.parametrize("lead", ["按照统一部署，", "为优化营商环境，", "根据《己标准》，"])
def test_e1_e8_a_reason_between_the_title_and_its_end(lead: str, why: str) -> None:
    result = status(f"{lead}市水务局印发的《丁办法》，{why}现予废止。")
    assert result.status is not TemporalStatus.EFFECTIVE_NO_END_STATED
    assert result.evidence


def test_e2_what_is_followed_in_order_to_end_something_is_not_the_thing_ended() -> None:
    result = status("请按照市水务局印发的《丁办法》，予以废止。")
    assert result.status is not TemporalStatus.REPEALED_PER_STATEMENT
    result = status("市水务局印发《丁办法》；自2022年10月1日起废止。")
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("described", DESCRIPTIONS)
def test_e6_the_day_a_described_document_commences_is_shared(described: str) -> None:
    found = repeals(f"{described}《戊细则》自2022年10月1日起施行，《丁办法》同时废止。")["丁办法"]
    assert found.modality is EffectModality.DEFINITE
    assert found.effective_from == date(2022, 10, 1)


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("废止通告目录", TemporalStatus.REPEALED_PER_STATEMENT),
        ("废止的通告", TemporalStatus.REPEALED_PER_STATEMENT),
        ("废止以下通知：", TemporalStatus.REPEALED_PER_STATEMENT),
        ("废止通知", TemporalStatus.REPEAL_UNRESOLVED),
        ("废止的决定", TemporalStatus.REPEAL_UNRESOLVED),
    ],
)
def test_e1_an_act_is_not_a_list_of_what_it_ends(heading: str, expected: TemporalStatus) -> None:
    assert status(f"{heading}\n1.《丁办法》\n2.《戊细则》").status is expected


# --- the seventh review: the ending said as a noun -----------------------------------------

ENDINGS = ["废止", "失效", "停止执行", "作废", "终止", "撤销", "取消"]
PENDING = [
    "时间待定。",
    "日期由市政府另行确定。",
    "的具体时间另行通知。",
    "程序正在进行。",
    "，由市政府另行公布。",
    "不影响已取得的许可。",
    "时间为2027年6月1日前。",
    "时间暂定为2023年6月1日。",
    "时间为2023年6月1日，尚待批准。",
]


@pytest.mark.parametrize("pending", PENDING)
@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize(
    "tie",
    [
        "的",
        "之",
        "的正式",
        "的最终",
        "的具体",
        "的修订和",
        "的拟",
        "等文件的",
        "全文的",
        "的市级",
        "的有关",
        "的修订、调整和",
    ],
)
def test_e8_the_ending_of_a_document_said_as_a_noun(tie: str, ending: str, pending: str) -> None:
    result = status(f"《丁办法》{tie}{ending}{pending}")
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any(ending in item.quote for item in result.evidence)
    assert not any("本库未见废止或修改声明" in note for note in result.notes)


@pytest.mark.parametrize("pending", [*PENDING, "时间为2023年6月1日。"])
@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize(
    "thing",
    [
        "的许可证",
        "的许可证的",
        "的补贴的",
        "规定的通行证的",
        "核发的许可证的",
        "所涉协议的",
        "项下合同的",
        "的补贴",
        "的申报",
        "的停车泊位",
        "的收费标准的",
        "的优惠政策的",
        "的试点",
    ],
)
def test_e2_another_thing_that_ends_leaves_the_document(
    thing: str, ending: str, pending: str
) -> None:
    assert status(f"《丁办法》{thing}{ending}{pending}").status is (
        TemporalStatus.EFFECTIVE_NO_END_STATED
    )


@pytest.mark.parametrize("said", ["条款见第五条。", "规定适用于过期设备。", "情形包括以下三种。"])
def test_e2_what_a_document_provides_on_endings_is_not_its_own_end(said: str) -> None:
    assert status(f"《丁办法》的停用{said}").status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("is_", ["为", "是", "定为", "确定为", "："])
@pytest.mark.parametrize(
    "said",
    [
        "《丁办法》的废止时间",
        "《丁办法》废止时间",
        "《丁办法》的正式废止日期",
        "《丁办法》被废止的时间",
        "废止《丁办法》的日期",
        "《戊细则》和《丁办法》的失效日期",
    ],
)
def test_e6_a_date_given_as_the_date_of_the_ending(said: str, is_: str) -> None:
    text = f"{said}{is_}2023年6月1日。"
    found = repeals(text)["丁办法"]
    assert (found.modality, found.effective_from) == (EffectModality.DEFINITE, date(2023, 6, 1))
    assert status(text).status is TemporalStatus.REPEALED_PER_STATEMENT
    assert status(text, date(2023, 5, 31)).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "statement",
    [
        "建议《丁办法》的废止时间为2023年6月1日。",
        "拟废止《丁办法》的时间为2023年6月1日。",
        "不予废止《丁办法》的时间为2023年6月1日。",
        "废止《丁办法》核发的许可证的时间为2023年6月1日。",
        "《丁办法》第三条的废止时间为2023年6月1日。",
        "《丁办法》的拟废止时间为2023年6月1日。",
        "《丁办法》的废止时间不是2023年6月1日。",
        "若评估不合格，《丁办法》的废止时间为2023年6月1日。",
        "废止时间待定的《丁办法》。",
        "废止申请未获批准的《丁办法》。",
    ],
)
def test_e4_a_date_or_a_noun_that_ends_nothing(statement: str) -> None:
    assert status(statement).status is not TemporalStatus.REPEALED_PER_STATEMENT


def test_e6_each_document_has_the_date_said_of_it() -> None:
    text = "《丁办法》的废止时间待定，《戊细则》的废止时间为2023年6月1日。"
    assert status(text).status is TemporalStatus.REPEAL_UNRESOLVED
    assert repeals(text)["戊细则"].effective_from == date(2023, 6, 1)


@pytest.mark.parametrize("stop", ["。", "；", "！", "。\n", "。\n二、"])
@pytest.mark.parametrize(
    "said",
    [
        "现予废止。",
        "同时废止。",
        "自2023年6月1日起废止。",
        "其自2023年6月1日起废止。",
        "废止时间待定。",
        "具体废止时间另行通知。",
        "经市政府同意，现予废止。",
        "由市水务局予以废止。",
    ],
)
def test_e8_the_subject_left_out_is_named_in_the_sentence_before(said: str, stop: str) -> None:
    result = status(f"《丁办法》已不适应实际{stop}{said}")
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("废止" in item.quote for item in result.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》已不适应实际。不予废止。",
        "《丁办法》已不适应实际。许可证同时废止。",
        "《丁办法》已不适应实际。许可证已到期，现予废止。",
        "《丁办法》已不适应实际。另行研究。现予废止。",
        "《丁办法》继续有效。现予废止。",
        "根据《丁办法》制定本规定。现予废止。",
        "《丁办法》核发的许可证已到期。现予废止。",
        "《丁办法》规定，许可证三年有效。到期作废。",
        "《丁办法》规定，许可证三年有效。现予废止。",
        "请遵照执行《丁办法》。现予废止。",
        "现印发《丁办法》。现予废止。",
    ],
)
def test_e2_the_sentence_before_does_not_name_what_ends(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


def test_nouns_of_an_ending_are_read_in_time_that_grows_with_the_text() -> None:
    def fastest(times: int) -> float:
        taken = []
        for _ in range(3):
            started = time.process_time()
            record(SOURCE + "废止和" * times + "同时废止。", "丙办法", "c")
            taken.append(time.process_time() - started)
        return min(taken)

    fastest(100)
    assert fastest(4000) < 8 * max(fastest(1000), 0.0005)


@pytest.mark.parametrize("lead", ["", "现", "在", "关于", "市政府决定"])
@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize(
    "act",
    [
        "基础上，制定本规定。",
        "前提是新规定已出台。",
        "过程中，应当做好衔接。",
        "必要性已论证。",
        "事项另行通知。",
        "条件已成熟。",
        "消息已发布。",
        "提法有误。",
    ],
)
def test_e8_the_act_that_ends_a_document_is_said_and_quoted(
    lead: str, ending: str, act: str
) -> None:
    result = status(f"{lead}{ending}《丁办法》的{act}")
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize(
    "thing", ["许可证。", "通行证已注销。", "收费项目。", "停车泊位。", "优惠政策。", "申报条件。"]
)
def test_e2_the_object_is_another_thing_of_the_document(ending: str, thing: str) -> None:
    assert status(f"{ending}《丁办法》的{thing}").status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("between", ["", "已", "现予", "同时", "自2023年6月1日起", "一律", "将"])
@pytest.mark.parametrize("ending", [*ENDINGS, "注销", "收回"])
@pytest.mark.parametrize("thing", ["许可证", "补贴", "停车泊位", "审批事项", "账号"])
def test_e2_words_of_timing_do_not_hide_the_noun(thing: str, ending: str, between: str) -> None:
    statement = f"《丁办法》的{thing}{between}{ending}。"
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("other", ["修改", "保留", "延期", "合并"])
@pytest.mark.parametrize(
    "form",
    [
        "《丁办法》、《戊细则》分别予以废止、{}。",
        "《戊细则》、《丁办法》分别予以废止、{}。",
        "对《戊细则》和《丁办法》分别作出废止、{}的决定。",
        "废止、{}《戊细则》、《丁办法》。",
        "《戊细则》、《丁办法》的废止、{}工作已完成。",
    ],
)
def test_e1_e8_two_verbs_are_not_shared_out_between_the_titles(form: str, other: str) -> None:
    assert status(form.format(other)).status is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》、《戊细则》予以废止、失效。",
        "《丁办法》废止、《戊细则》保留。",
        "《丁办法》停止执行、废止。",
    ],
)
def test_e1_a_verb_of_its_own_or_one_that_says_the_same(statement: str) -> None:
    assert status(statement).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》执行至2023年6月1日。",
        "《丁办法》继续执行至2023年6月1日。",
        "《丁办法》施行到2023年6月1日，之后按本办法执行。",
        "《丁办法》的施行截至2023年6月1日。",
        "对《丁办法》作出的废止决定自2023年6月1日起生效。",
        "《丁办法》规定的失效日期已过。",
        "《丁办法》截止于2023年6月1日。",
    ],
)
def test_e8_an_end_in_other_words_is_said_and_quoted(statement: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》沿用至今。",
        "《丁办法》继续执行。",
        "《丁办法》核发的许可证使用至2023年6月1日。",
        "《丁办法》规定的补贴执行至2023年6月1日。",
        "《丁办法》规定的停用程序适用于过期设备。",
    ],
)
def test_e2_what_lasts_until_a_day_is_not_the_document(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


# --- the eighth review: the ending as one of several things said of a document -------------

BESIDE = [
    "修改日期",
    "适用范围",
    "解释机关",
    "收费标准",
    "文件",
    "施行日期、修订日期",
    "附件调整时间",
]
UNDATED = ["废止时间待定。", "废止日期另行通知。", "正式失效时间尚未确定。", "撤销时间另行公布。"]


@pytest.mark.parametrize("undated", UNDATED)
@pytest.mark.parametrize("link", ["及", "和", "以及", "、", "/", "及其", "或者", "并"])
@pytest.mark.parametrize("field", [*BESIDE, "主要内容、" * 20 + "修改日期"])
@pytest.mark.parametrize(
    "lead", ["《丁办法》的", "《丁办法》规定的", "《丁办法》现行的", "《丁办法》已印发，"]
)
def test_e8_an_ending_beside_another_field_is_of_the_same_document(
    lead: str, field: str, link: str, undated: str
) -> None:
    result = status(f"{lead}{field}{link}{undated}")
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any(undated[:4] in item.quote for item in result.evidence)
    assert not any("本库未见废止或修改声明" in note for note in result.notes)


@pytest.mark.parametrize("undated", UNDATED)
@pytest.mark.parametrize(
    "lead",
    [
        "《丁办法》的临时通行证的",
        "《丁办法》的临时通行证的修改日期及",
        "《丁办法》的临时通行证及补贴的",
        "《丁办法》的许可证发放日期及",
        "《丁办法》的许可证的发放和",
        "《丁办法》所涉的许可的",
        "《丁办法》核发的凭证样式及",
        "《丁办法》第三条的修改日期及",
        "《丁办法》的附件的修改日期及",
        "《丁办法》已印发，许可证发放日期及",
        "《丁办法》已印发，许可证",
        "《丁办法》核发的许可证已到期，修改日期及",
        "《丁办法》继续有效，修改日期及",
        "根据《丁办法》，修改日期及",
        "《丁办法》已印发，许可证修改日期及",
        "《丁办法》规定，许可证",
    ],
)
def test_e2_a_field_of_another_thing_leaves_the_document(lead: str, undated: str) -> None:
    assert status(lead + undated).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》的修改日期及废止时间为2023年6月1日。",
        "《丁办法》的全部条款的废止时间待定。",
        "《丁办法》的文件废止时间待定。",
        "《丁办法》的现行有效版本予以废止。",
        "《丁办法》的整体适用安排停止执行。",
        "《丁办法》的后续衔接与适用安排的废止时间待定。",
        "《丁办法》规定的终止时间待定。",
        "《丁办法》已印发，终止时间另行公布。",
        "《丁办法》规定的印发日期待核实，修改日期及废止时间待定。",
        f"《丁办法》的{'临时' * 45}安排的废止时间待定。",
        "《丁办法》的把现有安排的废止时间待定。",
        "《丁办法》的把现有安排撤销时间待定。",
        "《丁办法》的使用办法停止执行。",
        "《丁办法》的文件的修改日期及废止时间待定。",
        "《丁办法》的把现有安排的停止执行。",
        "《丁办法》已印发，许可证撤销时间待定，终止时间另行公布。",
        "《丁办法》的修改日期待核实，终止时间另行公布。",
        "《丁办法》现行的修改日期待核实，终止时间另行公布。",
        "《丁办法》已不适应实际。修改日期及废止时间待定。",
    ],
)
def test_e8_an_ending_is_in_doubt_unless_it_is_known_to_be_of_another_thing(
    statement: str,
) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》的许可证到期并停止执行。",
        "《丁办法》的使本市各单位及废止另行公布。",
        "《丁办法》已印发，各单位制度的修改及废止另行规定。",
        "《丁办法》规定的停止执行程序另行制定。",
        f"《丁办法》的{'临时' * 45}许可证废止时间待定。",
        "《丁办法》的许可证换发工作已停止。",
        "《丁办法》的许可证逾期自动失效。",
        "《丁办法》的旅游客运专线账号自2023年6月1日起停用。",
        "《丁办法》的跨区通办流程取消。",
        "《丁办法》的残疾人交通补贴停止发放。",
        "《丁办法》核发的许可证已到期，终止时间另行公布。",
        "《丁办法》的许可证发放时间待核实，终止时间另行公布。",
        "《丁办法》核发的发放时间待核实，终止时间另行公布。",
        "《丁办法》施行期间，到期时间不满一年的除外。",
        "《丁办法》规定，终止时间由双方约定。",
        "《丁办法》规定许可证的撤销时间由市政府确定。",
    ],
)
def test_e2_a_longer_name_of_another_thing_leaves_the_document(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize(
    "said",
    ["修改日期及废止时间待定，", "，修改日期及撤销时间待定", "第三条和《乙办法》、《甲办法》"],
)
def test_fields_beside_an_ending_are_read_in_time_that_grows_with_the_text(said: str) -> None:
    def fastest(times: int) -> float:
        taken = []
        for _ in range(3):
            started = time.process_time()
            record(SOURCE + "《甲办法》的" + said * times + "。", "丙办法", "c")
            taken.append(time.process_time() - started)
        return min(taken)

    fastest(20)
    assert fastest(400) < 9 * max(fastest(100), 0.0005)


# --- the eighth review: a stated part of a document (E5) -------------------------------- #
PARTS_NAMED = [
    "的第三条",
    "第三条",
    "的第三条、第五条",
    "的第八条第二款",
    "的第二章",
    "的附表",
    "附件二",
    "的部分条款",
    "中关于补贴的规定",
    "有关补贴的规定",
]


def assert_partly(result: StatusAssessment, *said: str) -> None:
    """The document stands, the note and the evidence say which part does not."""

    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    note = next(note for note in result.notes if "部分内容" in note)
    assert all(words in note for words in said)
    assert any("《丁办法》" in item.quote and said[0] in item.quote for item in result.evidence)


@pytest.mark.parametrize("part", PARTS_NAMED)
@pytest.mark.parametrize("act", ["撤销", "取消", "收回", "废止"])
@pytest.mark.parametrize("order", ["{act}《丁办法》{part}。", "《丁办法》{part}予以{act}。"])
def test_e5_a_stated_part_leaves_the_document_in_force(order: str, act: str, part: str) -> None:
    assert_partly(status(order.format(act=act, part=part)), part.removeprefix("的"))


@pytest.mark.parametrize(
    ("statement", "part", "quote"),
    [
        ("撤销《丁办法》中下列规定：第三条。", "下列规定", "中下列规定"),
        ("撤销《丁办法》的第三条规定。", "第三条规定", "的第三条规定"),
        ("撤销《丁办法》的第三条的决定已印发。", "第三条", "的第三条"),
        ("《丁办法》的第三条自2022年6月1日起撤销。", "第三条", "日起撤销"),
        ("《丁办法》的第三条和《甲办法》予以撤销。", "第三条", "《甲办法》予以撤销"),
        ("废止《丁办法》的第三条的收费标准。", "第三条的收费标准", "第三条的收费标准"),
    ],
)
def test_e5_the_evidence_holds_the_part_and_the_act(statement: str, part: str, quote: str) -> None:
    result = status(statement)
    assert_partly(result, part)
    assert any(item.quote.endswith(quote) for item in result.evidence)


@pytest.mark.parametrize("part", PARTS_NAMED)
@pytest.mark.parametrize("act", ["撤销", "废止"])
@pytest.mark.parametrize(
    "order",
    [
        "{act}《甲办法》{part}和《丁办法》{part}。",
        "{act}《丁办法》{part}和《甲办法》。",
        "《丁办法》{part}和《甲办法》予以{act}。",
        "{act}下列文件：\n1.《甲办法》\n2.《丁办法》{part}",
        "{act}下列规定：\n《丁办法》{part}\n《甲办法》",
        "{act}下列规定：\n1.市交通局印发的《丁办法》{part}",
    ],
)
def test_e5_a_part_among_several_documents(order: str, act: str, part: str) -> None:
    assert_partly(status(order.format(act=act, part=part)), part.removeprefix("的"))


@pytest.mark.parametrize(
    "statement",
    [
        "撤销《甲办法》{part}和《丁办法》。",
        "撤销《甲办法》{part}、《丁办法》。",
        "《甲办法》{part}和《丁办法》予以撤销。",
        "撤销下列文件：\n1.《甲办法》{part}\n2.《丁办法》",
    ],
)
@pytest.mark.parametrize("part", ["", *PARTS_NAMED])
def test_e5_the_part_of_another_document_says_nothing_of_this_one(
    statement: str, part: str
) -> None:
    assert status(statement.format(part=part)).status is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize("part", PARTS_NAMED)
def test_e5_a_whole_document_beside_a_part_is_repealed(part: str) -> None:
    assert (
        status(f"废止《甲办法》{part}和《丁办法》。").status
        is TemporalStatus.REPEALED_PER_STATEMENT
    )
    assert (
        status(f"废止《丁办法》和《甲办法》{part}。").status
        is TemporalStatus.REPEALED_PER_STATEMENT
    )


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》的第三条不予撤销。",
        "未经批准不得撤销《丁办法》的第三条。",
        "《丁办法》的第三条规定的补贴取消。",
        "《丁办法》第三条规定的许可证予以撤销。",
        "《丁办法》的附件所列许可证予以撤销。",
        "《丁办法》的许可证予以撤销。",
        "《丁办法》中的收费项目取消。",
        "许可证依照《丁办法》的第三条予以撤销。",
        "根据《丁办法》的第三条，撤销许可证。",
        "依据《丁办法》的第三条撤销《甲办法》。",
        "撤销《甲办法》的第三条和《丁办法》规定的补贴。",
        "《丁办法》的第三条自撤销之日起重新公布。",
    ],
)
def test_e2_e5_what_a_part_provides_for_is_no_part(statement: str) -> None:
    result = status(statement)
    assert result.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert not any("部分内容" in note for note in result.notes)


@pytest.mark.parametrize(
    "statement",
    [
        "撤销《丁办法》。",
        "《丁办法》予以取消。",
        "撤销《丁办法》的全部条款。",
        "撤销《丁办法》及其附表。",
        "《丁办法》的撤销时间待定。",
        "撤销下列文件：\n1.《丁办法》",
    ],
)
def test_e8_a_revoked_whole_is_not_taken_for_a_part(statement: str) -> None:
    assert status(statement).status is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize("statement", ["拟撤销《丁办法》的第三条。", "拟废止《丁办法》的第三条。"])
def test_e4_e5_a_part_that_is_only_planned_is_said_to_be_so(statement: str) -> None:
    assert_partly(status(statement), "第三条", "拟废止")


# --- the ninth review: every way to name a part, and the documents on either side of it --- #
PARTS_WRITTEN = [
    "第三条第一项",
    "第三条第（一）项",
    "第三条第(一)项",
    "第三条之一",
    "第三条之一第二款",
    "第三条第一款第（二）项",
    "第三条第二款第（一）项第2目",
    "第三条第（一）、（二）项",
    "第三条第（一）至（三）项",
    "第三条至第五条",
    "第三条到第五条",
    "第三、五条",
    "第三至五条",
    "第三条、第五条至第七条",
    "第三条以及第五条",
    "第三条或第五条",
    "第三条第一款但书",
    "第三条第一款前段",
    "第三条第二款第二句",
    "第二章至第四章",
    "第二章第五条",
    "附件一至附件三",
    "附件一、二",
    "附件1第（二）项",
    "附录",
    "总则",
    "前言部分",
    "第三条关于补贴的规定",
    "第三条中关于补贴的规定",
    "有关补贴的规定",
]
PART_AND_WHOLE = [
    "废止《甲办法》{part}和《丁办法》。",
    "废止《甲办法》{part}以及《丁办法》。",
    "废止《甲办法》{part}、《丁办法》。",
    "废止《丁办法》和《甲办法》{part}。",
    "《甲办法》{part}和《丁办法》同时废止。",
    "《丁办法》和《甲办法》{part}同时废止。",
    "废止下列文件：\n1.《甲办法》{part}\n2.《丁办法》。",
    "废止以下文件及条款：\n1.《甲办法》{part}\n2.《丁办法》。",
    "废止以下文件及条款：《甲办法》{part}、《丁办法》。",
    "废止下列文件：\n（一）《丁办法》\n（二）《甲办法》{part}",
    "废止《丁办法》以及《甲办法》{part}。",
    "废止以下文件及条款：\n1.《丁办法》\n2.《甲办法》{part}。",
]


def swapped(statement: str) -> str:
    """The same statement asked about the other document."""

    return statement.translate(str.maketrans("甲丁", "丁甲"))


@pytest.mark.parametrize("of", ["", "的"])
@pytest.mark.parametrize("part", PARTS_WRITTEN)
@pytest.mark.parametrize("statement", PART_AND_WHOLE)
def test_e1_e5_a_part_of_one_document_and_the_whole_of_another(
    statement: str, part: str, of: str
) -> None:
    said = statement.format(part=of + part)
    whole = status(said)
    assert whole.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert any("《丁办法》" in item.quote for item in whole.evidence)
    partly = status(swapped(said))
    assert_partly(partly, part)
    assert any("《丁办法》" + of + part in item.quote for item in partly.evidence)


@pytest.mark.parametrize("words", ["第叁条", "表二", "若干内容", "的收费标准", "规定的补贴"])
@pytest.mark.parametrize(
    "statement",
    [
        "废止《甲办法》{words}和《丁办法》。",
        "废止《甲办法》{words}、《丁办法》。",
        "废止《甲办法》{words}、《丁办法》和《乙办法》。",
        "废止《甲办法》{words}、《乙办法》和《丁办法》。",
        "撤销《甲办法》{words}和《丁办法》。",
    ],
)
def test_e8_the_document_after_words_that_are_not_read_is_not_passed_over(
    statement: str, words: str
) -> None:
    result = status(statement.format(words=words))
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)


@pytest.mark.parametrize("words", ["第叁条", "表二", "若干内容"])
@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》、《甲办法》{words}和《乙办法》同时废止。",
        "《丁办法》和《甲办法》{words}、《乙办法》{words}及《戊办法》同时废止。",
        "《丁办法》{words}和《甲办法》同时废止。",
    ],
)
def test_e8_the_document_before_words_that_are_not_read_is_not_passed_over(
    statement: str, words: str
) -> None:
    assert status(statement.format(words=words)).status is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize("words", ["第叁条", "表二", "的收费标准", "规定的补贴"])
def test_e5_e8_less_than_a_listed_document_is_not_the_whole_of_it(words: str) -> None:
    listed = f"废止下列文件：\n1.《丁办法》{words}\n2.《甲办法》"
    assert status(listed).status is TemporalStatus.REPEAL_UNRESOLVED
    assert status(swapped(listed)).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "words",
    [
        "",
        "全文",
        "的全部内容",
        "及其附件",
        " 市交通局",
        "市交通局印发",
        "甲发〔2015〕1号",
        " 2015年1月",
    ],
)
def test_e1_what_describes_a_listed_document_takes_nothing_from_it(words: str) -> None:
    listed = f"废止下列文件：\n1.《丁办法》{words}\n2.《甲办法》"
    assert status(listed).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "statement",
    [
        "撤销《甲办法》规定的补贴和《丁办法》规定的补贴。",
        "废止《甲办法》中和《丁办法》不一致的条款。",
        "废止《甲办法》总则和《丁办法》规定的补贴。",
        "废止《甲办法》第叁条和《丁办法》规定的补贴。",
        "废止《甲办法》第叁条，执行《丁办法》。",
        "废止与《丁办法》第三条第（一）项和《甲办法》不一致的规定。",
        "依据《丁办法》第三条之一以及《甲办法》，废止旧收费标准。",
        "依据《丁办法》、《甲办法》第叁条和《乙办法》废止旧收费标准。",
        "《丁办法》第三条之一和《甲办法》继续有效，旧证废止。",
        "《丁办法》、《甲办法》规定的补贴和《乙办法》同时废止。",
    ],
)
def test_e2_a_title_beside_a_part_that_is_no_object_stays_in_force(statement: str) -> None:
    assert status(statement).status is TemporalStatus.EFFECTIVE_NO_END_STATED


@pytest.mark.parametrize("part", ["", "第三条", "第三条第（一）项"])
@pytest.mark.parametrize(
    "statement",
    [
        "废止《甲办法》{part}连同《丁办法》。",
        "《甲办法》{part}连同《丁办法》同时废止。",
        "废止《甲办法》{part}，《丁办法》全文。",
        "废止《甲办法》{part}、《丁办法》全部条款。",
        "废止《丁办法》全文和《甲办法》{part}。",
        "以下文件及条款自2022年1月1日起废止：\n1.《甲办法》{part}\n2.《丁办法》",
        "下列文件及条款予以废止：《甲办法》{part}、《丁办法》。",
        "废止以下文件及部分条款：\n1.《甲办法》{part}\n2.《丁办法》",
        "废止下列文件：①《甲办法》{part}②《丁办法》③《乙办法》",
    ],
)
def test_e1_the_whole_of_a_document_after_a_part_of_another(statement: str, part: str) -> None:
    assert status(statement.format(part=part)).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize("part", ["", "第三条", "第三条第（一）项"])
def test_e8_all_the_provisions_of_the_next_document(part: str) -> None:
    said = f"废止《甲办法》{part}，《丁办法》的全部条款。"
    assert status(said).status is TemporalStatus.REPEAL_UNRESOLVED
    some = status(said.replace("全部条款", "有关内容"))
    assert some.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    if not part:
        assert status(swapped(said)).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "level", ["第三—五条", "第三条（一）、（二）项", "附录一、附录二", "总则第三条", "第三条的规定"]
)
def test_e5_more_ways_to_write_a_part(level: str) -> None:
    said = f"废止《甲办法》{level}和《丁办法》。"
    assert status(said).status is TemporalStatus.REPEALED_PER_STATEMENT
    assert_partly(status(swapped(said)), level)


@pytest.mark.parametrize(
    "heading",
    [
        "废止下列文件的部分条款：",
        "废止下列文件的有关规定：",
        "下列文件的部分条款予以废止：",
        "下列规范性文件的相关条款自2022年1月1日起停止执行：",
    ],
)
def test_e5_e8_a_bare_title_below_some_provisions_is_not_all_that_ends(heading: str) -> None:
    listed = f"{heading}\n1.《甲办法》第三条第（一）项\n2.《丁办法》"
    assert status(listed).status is TemporalStatus.REPEAL_UNRESOLVED
    assert_partly(status(swapped(listed)), "第三条第（一）项")


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("废止下列文件：1.《甲办法》附件一、2.《丁办法》。", "R"),
        ("废止下列文件及条款\n1.《甲办法》第三条\n2.《丁办法》", "R"),
        ("废止下列文件：\n1.《丁办法》市府令第5号\n2.《甲办法》", "R"),
        ("废止下列文件：\n1.《丁办法》的规定\n2.《甲办法》", "U"),
        ("撤销《甲办法》第叁条和原《丁办法》。", "U"),
        ("废止《甲办法》第叁条和原《丁办法》。", "U"),
        ("废止下列文件：\n1.《丁办法》第三条附则\n2.《甲办法》", "E"),
        ("废止《丁办法》第三条规定的补贴和《甲办法》。", "E"),
    ],
)
def test_e1_e8_what_stands_after_a_listed_title(statement: str, expected: str) -> None:
    assert status(statement).status.value == SHORT[expected]


@pytest.mark.parametrize(
    ("statement", "part"),
    [
        ("废止下列文件：1.《丁办法》附件一、2.《甲办法》。", "附件一"),
        ("废止下列文件：\n1.《丁办法》第三条规定的补贴\n2.《甲办法》", "第三条"),
        ("废止下列文件：\n1.《丁办法》第三条附则\n2.《甲办法》", "第三条"),
        ("下列文件的部分条款予以废止：\n1.《丁办法》第三条", "第三条"),
    ],
)
def test_e5_the_part_of_a_listed_document_is_certain(statement: str, part: str) -> None:
    notes = status(statement).notes
    assert any(f"（{part}）" in note for note in notes)
    assert not any("未能认定" in note for note in notes)
    assert repeals(statement)["丁办法"].modality is EffectModality.DEFINITE


def test_e1_some_provisions_named_earlier_are_not_the_heading() -> None:
    said = "下列文件的有关规定由市交通局解释。废止《丁办法》。"
    assert status(said).status is TemporalStatus.REPEALED_PER_STATEMENT


def test_e5_the_note_names_the_part_without_the_conjunction() -> None:
    notes = status("废止《丁办法》中的收费标准和《甲办法》。").notes
    assert any("（中的收费标准）" in note for note in notes)


@pytest.mark.parametrize(
    "unit", ["第三条、", "第（一）项、", "《甲办法》总则和", "《甲办法》第叁条和"]
)
@pytest.mark.parametrize("lead", ["废止《丁办法》", "撤销《丁办法》", "《丁办法》"])
def test_g6_a_very_long_list_of_parts_is_read_in_time(lead: str, unit: str) -> None:
    began = time.perf_counter()
    repeals(lead + (unit * 2000)[:8000] + "《乙办法》同时废止。")
    assert time.perf_counter() - began < 5


# --- the scope that brackets or a later clause give -----------------------------------------
NOTED_PARTS = ["第三条", "附件二", "第三条第（一）项", "第三条、第五条", "第三条至第五条"]
NOTES_OF_SCOPE = [
    "（仅限{part}）",
    "（仅废止{part}）",
    "（{part}废止）",
    "（限于{part}）",
    "(仅限{part})",
    "（ 仅限{part} ）",
    "（甲发〔2015〕1号）（仅限{part}）",
    "（甲发〔2015〕1号，仅限{part}）",
    "（以下简称“原办法”，仅限{part}）",
    "（废止{part}）",
]
NOTES_OF_IDENTITY = [
    "",
    "（甲发〔2015〕1号）",
    "（第三版）",
    "（2015年第3号）",
    "（第三次修订）",
    "（含附件）",
    "（附件：收费标准）",
    "（见附件1）",
    "（仅供参考）",
    "（仅存电子版）",
    "（全文废止）",
    "（同时废止）",
    "（2015年3月1日废止）",
    "（第三条已修订）",
    "（部分条款已于2018年废止）",
    "（2015年1月1日印发）",
]
MIXED = [
    "废止《丁办法》{note}和《甲办法》。",
    "废止《甲办法》和《丁办法》{note}。",
    "《丁办法》{note}和《甲办法》同时废止。",
    "《甲办法》和《丁办法》{note}同时废止。",
    "废止以下文件及条款：\n1.《丁办法》{note}\n2.《甲办法》。",
    "废止以下文件及条款：\n1.《甲办法》\n2.《丁办法》{note}。",
    "下列文件及条款予以废止：\n1.《丁办法》{note}\n2.《甲办法》。",
    "下列文件及条款予以废止：\n1.《甲办法》\n2.《丁办法》{note}。",
]


@pytest.mark.parametrize("note", NOTES_OF_SCOPE)
@pytest.mark.parametrize("part", NOTED_PARTS)
@pytest.mark.parametrize("statement", MIXED)
def test_e5_brackets_that_limit_the_scope(statement: str, part: str, note: str) -> None:
    said = statement.format(note=note.format(part=part))
    assert_partly(status(said), part)
    whole = status(swapped(said))
    assert whole.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert not any("部分内容" in line for line in whole.notes)


@pytest.mark.parametrize("note", NOTES_OF_IDENTITY)
@pytest.mark.parametrize("statement", MIXED)
def test_e5_brackets_that_say_which_document_it_is(statement: str, note: str) -> None:
    said = statement.format(note=note)
    for one in (said, swapped(said)):
        result = status(one)
        assert result.status is TemporalStatus.REPEALED_PER_STATEMENT
        assert not any("部分内容" in line for line in result.notes)


@pytest.mark.parametrize(
    "note",
    [
        "（仅限收费标准）",
        "（局部废止）",
        "（部分）",
        "（附件二）",
        "（仅限市区）",
        "（仅限第叁条）",
        "（废止范围：第三条）",
        "（范围另行公布）",
        "（继续有效）",
        "（暂不废止）",
        "（第三条除外，仅限市区）",
    ],
)
@pytest.mark.parametrize("statement", MIXED[:1] + MIXED[2:3] + MIXED[4:5])
def test_e5_a_limit_that_is_not_understood_is_never_the_whole(statement: str, note: str) -> None:
    said = statement.format(note=note)
    result = status(said)
    assert result.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("《丁办法》" in item.quote for item in result.evidence)
    assert status(swapped(said)).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize("note", ["第三条除外", "除第三条外", "保留第三条", "第三条继续有效"])
@pytest.mark.parametrize("statement", MIXED)
def test_e5_a_part_that_brackets_keep_is_an_exception(statement: str, note: str) -> None:
    said = statement.format(note=f"（{note}）")
    result = status(said)
    assert result.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert note in {item.quote for item in result.evidence}
    assert status(swapped(said)).status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("废止甲，仅限第三条。", "EEE"),
        ("废止甲，但仅限于第三条。", "EEE"),
        ("废止甲：仅限第三条。", "EEE"),
        ("废止甲。以上仅限第三条。", "EEE"),
        ("甲同时废止（仅限第三条）。", "EEE"),
        ("甲同时废止，仅废止第三条。", "EEE"),
        ("甲和乙同时废止（均仅限第三条）。", "EEE"),
        ("甲和乙（均仅限第三条）同时废止。", "EEE"),
        ("废止甲、乙（均仅限第三条）。", "EEE"),
        ("甲和乙同时废止（仅限第三条）。", "UUE"),
        ("甲、乙（仅限第三条）同时废止。", "REE"),
        ("废止甲（仅限第三条、第五条）和乙（仅限附件二）。", "EEE"),
        ("废止甲（仅限第三条），同时废止乙。", "ERE"),
        ("撤销甲（仅限第三条）。", "EEE"),
        ("甲（仅限第三条）予以撤销。", "EEE"),
        ("废止甲（仅限第三条）。甲同时废止。", "REE"),
        ("废止甲。仅限本市居民申请。", "REE"),
        ("废止甲，仅限市区。", "UEE"),
        ("废止甲（第三条）和乙。", "ERE"),
        ("废止甲（仅限市区）第三条和乙。", "ERE"),
        ("甲（仅限第三条）和乙同时废止（仅限第五条）。", "EUE"),
        ("废止下列文件：\n1.甲 仅废止第三条\n2.乙", "ERE"),
        ("废止下列文件：\n1.甲，仅限第三条\n2.乙", "ERE"),
        ("废止下列文件：\n1.甲\n仅限第三条\n2.乙", "ERE"),
        ("废止下列文件：\n1.甲，仅废止第三条\n2.乙", "ERE"),
        ("废止下列文件：\n1.甲\n2.乙\n以上均仅限第三条。", "EEE"),
    ],
)
def test_e5_the_scope_given_after_the_title(statement: str, expected: str) -> None:
    assert three(statement) == expected


@pytest.mark.parametrize(
    "statement",
    [
        "废止《丁办法》，仅限第三条。",
        "《丁办法》同时废止，仅限第三条。",
        "撤销《丁办法》（仅限第三条）。",
        "废止下列文件：\n1.《丁办法》\n仅限第三条",
        "废止《丁办法》（仅限市区）第三条。",
    ],
)
def test_e5_a_limit_is_quoted_and_certain(statement: str) -> None:
    result = status(statement)
    assert_partly(result, "第三条")
    assert not any("未能认定" in note for note in result.notes)
    assert repeals(statement)["丁办法"].modality is EffectModality.DEFINITE


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("1.甲\n河政〔2019〕3号\n2.乙", "RRE"),
        ("1.甲\n河政〔2019〕3号\n2.乙\n河政〔2019〕4号\n3.丙", "RRR"),
        ("一、甲\n河政〔2019〕3号\n二、乙", "RRE"),
        ("甲\n河政〔2019〕3号\n乙\n河政〔2019〕4号\n丙", "RRR"),
        ("甲\n乙自2020年1月1日起施行。", "RUE"),
        ("甲\n河政〔2019〕3号\n乙自2020年1月1日起施行。", "RUE"),
        ("1.甲\n制定机关：市政府\n2.乙\n3.丙", "RUU"),
        ("1.甲\n废止范围：第三条\n2.乙", "UUE"),
        ("1.甲，第三条\n2.乙", "UUE"),
        ("1.甲\n废止时间另定\n2.乙", "RUE"),
        ("1.甲\n二、宣布失效的文件\n2.乙", "RRE"),
        ("1.甲\n修改下列文件：\n2.乙", "REE"),
        ("1.甲\n以下文件继续执行：\n2.乙\n3.丙", "REE"),
        ("1.甲\n二、需要修订的文件\n2.乙", "REE"),
        ("1.甲\n附件：\n1.乙", "REE"),
        ("1.甲\n联系人：张三\n2.乙规定的补贴照发", "REE"),
    ],
)
def test_e1_e8_a_line_between_two_items_of_a_list(statement: str, expected: str) -> None:
    assert three("废止下列文件：\n" + statement) == expected


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("甲被乙废止。", "UEE"),
        ("甲被乙同时废止。", "UEE"),
        ("甲于2020年被乙废止。", "UEE"),
        ("甲经乙废止。", "UEE"),
        ("甲、丙被乙废止。", "UEU"),
        ("甲被乙取代。", "UEE"),
        ("甲未被乙废止。", "EEE"),
        ("甲未由乙废止。", "EEE"),
        ("甲被省政府印发的乙废止。", "UUE"),
        ("由省政府印发的甲废止。", "REE"),
        ("废止甲。甲被乙废止。", "REE"),
    ],
)
def test_e2_the_document_that_ends_another_does_not_end(statement: str, expected: str) -> None:
    assert three(statement) == expected


@pytest.mark.parametrize(
    "unit", ["（仅限第三条）", "，仅限第三条", "（仅限", "《甲办法》（仅限第三条）、", "\n理由\n2."]
)
@pytest.mark.parametrize("lead", ["废止《丁办法》", "《丁办法》", "废止下列文件：\n1.《丁办法》"])
def test_g6_a_very_long_run_of_limits_is_read_in_time(lead: str, unit: str) -> None:
    began = time.perf_counter()
    repeals(lead + (unit * 2000)[:8000] + "《乙办法》同时废止。")
    assert time.perf_counter() - began < 5


# The next checks count what is read, not the time it takes: a sentence that repeals many
# documents is read once, and not once for each of them (master ee080cd did the latter).
class _Counted:
    """A pattern that adds up the length of every stretch it is asked to look through."""

    def __init__(self, inner: re.Pattern[str], read: list[int]) -> None:
        self._inner = inner
        self._read = read

    def _add(self, text: str, start: int, stop: int | None) -> tuple[str, int, int]:
        stop = len(text) if stop is None else stop
        self._read.append(max(0, stop - start))
        return text, start, stop

    def finditer(self, text: str, start: int = 0, stop: int | None = None) -> Any:
        return self._inner.finditer(*self._add(text, start, stop))

    def search(self, text: str, start: int = 0, stop: int | None = None) -> Any:
        return self._inner.search(*self._add(text, start, stop))


@pytest.mark.parametrize(
    "unit",
    [
        "《丁办法》\n附件",
        "《丁办法》、",
        "《丁{i}办法》、",
        "《丁{i}办法》\n",
        "《丁{i}办法》第三条、",
        "《丁{i}办法》（但已批准的项目除外）、",
    ],
)
@pytest.mark.parametrize("lead", ["废止", "除已批准的项目外，废止", "下列文件停止执行："])
def test_g6_a_sentence_is_read_once_for_all_its_targets(
    monkeypatch: pytest.MonkeyPatch, lead: str, unit: str
) -> None:
    def text(count: int) -> str:
        return SOURCE + lead + "".join(unit.format(i=index) for index in range(count)) + "。"

    plain = [record(text(count), "丙办法", "c") for count in (50, 200)]
    read: list[int] = []
    for module, name in (
        (repeal_rules, "_CONDITION_CUE"),
        (repeal_rules, "IF_CLAUSE"),
        (repeal_rules, "_EXCEPTION_BEFORE"),
        (relation_rules, "_TRANSITION"),
    ):
        monkeypatch.setattr(module, name, _Counted(getattr(module, name), read))
    totals = []
    for count, expected in zip((50, 200), plain, strict=True):
        read.clear()
        assert record(text(count), "丙办法", "c") == expected
        totals.append(sum(read))
    # four times the targets (and a digit more in a name): not sixteen times the reading
    assert 0 < totals[1] < 5 * totals[0]


@pytest.mark.parametrize(
    ("statement", "exempted"),
    [
        ("除已批准的项目外，《丁办法》、《戊办法》同时废止。", {"丁办法": 1, "戊办法": 1}),
        ("除一类外，《丁办法》废止；除二类外，《戊办法》废止。", {"丁办法": 1, "戊办法": 1}),
        ("除一外二外，《丁办法》同时废止。", {"丁办法": 1}),
        ("除已批准的项目外，经研究，《丁办法》同时废止。", {"丁办法": 0}),
        ("《丁办法》、《戊办法》同时废止，但已受理的除外。", {"丁办法": 1, "戊办法": 1}),
        ("除已批准的项目外，《丁办法》（甲发〔2015〕1号）和《戊办法》同时废止。", {"戊办法": 1}),
    ],
)
def test_e4_each_target_keeps_its_own_exceptions(statement: str, exempted: dict[str, int]) -> None:
    found = {title: len(item.exceptions) for title, item in repeals(statement).items()}
    assert {title: found[title] for title in exempted} == exempted


def test_g6_targets_of_one_sentence_keep_their_own_dates_and_parts() -> None:
    said = (
        "《丁办法》第三条自2022年1月1日起废止，《戊办法》自2023年1月1日起废止，"
        "《己办法》自平台建成之日起废止。"
    )
    found = repeals(said)
    assert found["丁办法"].parts and found["戊办法"].parts is None
    assert found["丁办法"].effective_from == date(2022, 1, 1)
    assert found["戊办法"].effective_from == date(2023, 1, 1)
    assert found["己办法"].modality is EffectModality.CONDITIONAL


def test_g6_each_sentence_keeps_its_own_transition_and_moment() -> None:
    found = repeals(
        "《丁办法》同时废止。已受理的仍按原规定执行。\n第二条 其他事项由各部门负责。\n"
        "《戊办法》自平台建成之日起废止。各单位做好宣传工作。\n第三条 其他事项另行规定。\n"
        "《己办法》自2023年1月1日起废止，过渡期三个月。"
    )
    quoted = {title: [item.quote for item in found[title].transition] for title in found}
    assert quoted == {"丁办法": ["仍按"], "戊办法": [], "己办法": ["过渡期"]}
    assert found["丁办法"].condition is None and found["己办法"].condition is None
    assert found["戊办法"].condition is not None
    assert found["己办法"].effective_from == date(2023, 1, 1)
