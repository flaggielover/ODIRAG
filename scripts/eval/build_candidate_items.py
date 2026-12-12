"""Build the Benchmark V2 *candidate* item set from the candidate corpus.

Every item below was written by an AI assistant (provenance ``llm_generated``)
from the registered excerpts in ``data/evaluation/v2/candidate_corpus_v1``. They
are CANDIDATES: status ``candidate``, split ``dev``, answerability decided on
excerpts (``answerability_scope=excerpt``). None of them is independent human
evaluation data and the schema prevents them from entering ``test``.

Design choices (docs/research/phase2/BENCHMARK_V2_RESEARCH.md section 3):

* questions are written one by one in natural wording, not from templates, and
  most do not quote the document title (the legacy set quotes it in 98%);
* each answerable item carries character-exact evidence spans. A span is written here
  as an anchor ``Q(document prefix, start, end, sha256 of the quote)``, never as the
  quote itself: the corpus text is an external input with no confirmed redistribution
  basis (B6-01, docs/governance). The build slices the quote from the external corpus
  and fails if its sha256 differs, so the outputs are byte-identical to the builds
  that carried literal quotes (1.0.0 ``cce39fd5...``, 1.1.0 ``ff9f4454...``);
* unanswerable items are minimal edits of answerable ones (``variant_of``), so
  the refusal label is not revealed by wording;
* hard negatives, counterfactual-premise items and paraphrases form variant
  families, which the splitter keeps together.

Versions. ``SPECS`` is the 1.0.0 set (commit 1e341cc) and is never edited in
place. 1.1.0 applies ``CORRECTIONS_1_1`` on top of it; each correction records
the item, the fields, the old and new values and the reason, and the manifest
changelog lists them (B6-05). 1.1.0 also derives an item's ``published_on``
from its *latest* document date (unknown if any document is undated) instead of
the earliest, and publishes evidence spans pinned by ``quote_sha256`` only
(the corpus text is an external input, B6-01).

Usage (repo root; needs the external corpus text, see the corpus README):
  PYTHONPATH=backend python scripts/eval/build_candidate_items.py \
      --out data/evaluation/v2/candidate_v1_1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from app.benchmark.corpus import load_external_corpus, redact_spans
from app.benchmark.schema import (
    SCHEMA_VERSION_V21,
    AnswerabilityScope,
    BenchmarkItem,
    BenchmarkManifest,
    EvidenceSpan,
    ExpectedBehavior,
    ItemStatus,
    Phenomenon,
    Provenance,
    QuestionType,
    Split,
    items_to_jsonl,
    manifest_counts,
    sha256_text,
)

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "data/evaluation/v2/candidate_corpus_v1"
CORPUS_MANIFEST = CORPUS / "manifest.json"
LEGACY_DRAFT = REPO / "data/evaluation/phase_j_draft.json"
# Only the case -> document -> chunk id mapping of the legacy draft is used. It is pinned
# by its own hash, so a copy of the draft with the excerpt text withdrawn (a separate data
# governance change on master) gives the same mapping and the same build.
LEGACY_ID_MAP_SHA256 = "5c724c67d9d0376d61aeedbb30c605f3914a106eff96157790766bf4d91a69aa"

QT = QuestionType
EB = ExpectedBehavior
P = Phenomenon


class Q(NamedTuple):
    """An evidence-span anchor: offsets into the external corpus text and the quote's hash."""

    prefix: str  # document id prefix (8 hex characters)
    start: int
    end: int
    sha256: str  # of the quote, document.text[start:end]

    def resolve(self, document: Any) -> str:
        quote = str(document.text[self.start : self.end])
        if self.end <= self.start or sha256_text(quote) != self.sha256:
            raise SystemExit(
                f"anchor {self.prefix}:{self.start}-{self.end} does not match the external "
                "corpus text (wrong corpus version or a changed document)"
            )
        return quote


@dataclass
class Spec:
    key: str
    question: str
    qtype: QuestionType
    behavior: ExpectedBehavior
    phenomena: list[Phenomenon]
    answer_points: list[str]
    quotes: list[Q]  # evidence-span anchors, see Q
    topic: str
    documents: list[str] = field(default_factory=list)  # extra doc prefixes (no span)
    family: str | None = None
    variant_of: str | None = None
    notes: str | None = None


SPECS: list[Spec] = [
    # ---------------------------------------------------------------- temporal
    Spec(
        "eproc-start",
        "四川省政府采购电子化采购的新管理办法从哪天开始实施？能管多少年？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.EXPLICIT_FACT],
        ["自2025年7月10日起实施", "有效期5年"],
        [
            Q(
                "0cc6fb0a",
                161,
                181,
                "5fbe731512d0084390ccccb6bc41dd6bfd82ef6082fbaf0a036362091924a2be",
            )
        ],
        "government_procurement",
        family="sc-procurement-electronic",
    ),
    Spec(
        "eproc-basis",
        "四川这版电子化采购管理办法是在哪个旧文件的基础上制定的？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.ENTITY_SUBSTITUTION],
        ["在总结《四川省政府采购项目电子化采购管理暂行办法》（川财规〔2021〕8号）实施经验的基础上"],
        [
            Q(
                "0cc6fb0a",
                62,
                119,
                "568bb990b59438459d1d2c256a80c844ef815a2515fdfdce6638fa1de98ddb13",
            )
        ],
        "government_procurement",
        family="sc-procurement-electronic",
    ),
    Spec(
        "eproc-repeal-unstated",
        "川财规〔2021〕8号那个电子化采购暂行办法现在已经废止了吗？",
        QT.TEMPORAL,
        EB.ANSWER_WITH_UNCERTAINTY,
        [P.TEMPORAL, P.HARD_NEGATIVE],
        [
            "新办法是在总结《暂行办法》实施经验的基础上制定的，自2025年7月10日起实施",
            "摘录没有写明《暂行办法》是否废止，不能据此断定其已废止",
        ],
        [
            Q(
                "0cc6fb0a",
                62,
                119,
                "568bb990b59438459d1d2c256a80c844ef815a2515fdfdce6638fa1de98ddb13",
            )
        ],
        "government_procurement",
        family="sc-procurement-electronic",
        variant_of="eproc-basis",
        notes="Tests that a successor relation is not reported as a stated repeal (Phase 5).",
    ),
    Spec(
        "experts-repeal",
        "四川修订政府采购评审专家管理办法以后，2017年那份评审专家实施办法还继续用吗？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.NEGATION],
        [
            "新《办法》自2023年10月7日起施行",
            "《四川省政府采购评审专家管理实施办法》（川财采〔2017〕62号）同时废止",
        ],
        [
            Q(
                "5f56afe5",
                71,
                134,
                "c46eeb13be47c8b27a3ad484e74d76a8eb310113807028d2e6720f03c3a4ce05",
            )
        ],
        "government_procurement",
        family="sc-procurement-experts",
    ),
    Spec(
        "erc-start",
        "四川省工程研究中心管理办法从什么时候开始施行？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        ["2024年11月11日起施行"],
        [Q("cdc49131", 71, 87, "fe0ab6b2e9b8a27d2b1c27b387351f62dbf76eec221bdec59531eafd7537a98c")],
        "science_technology",
        family="sc-engineering-research-center",
    ),
    Spec(
        "erc-asof",
        "如果在2024年11月1日查询，四川省工程研究中心管理办法当时已经施行了吗？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.NEGATION],
        ["当时尚未施行", "该办法2024年11月11日起施行"],
        [Q("cdc49131", 71, 87, "fe0ab6b2e9b8a27d2b1c27b387351f62dbf76eec221bdec59531eafd7537a98c")],
        "science_technology",
        family="sc-engineering-research-center",
        variant_of="erc-start",
        notes="As-of query: the answer depends on comparing the query date with the start date.",
    ),
    Spec(
        "erc-paraphrase",
        "省发改委那个工程研究中心的新规定哪天开始执行？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.PARAPHRASE],
        ["2024年11月11日起施行"],
        [Q("cdc49131", 71, 87, "fe0ab6b2e9b8a27d2b1c27b387351f62dbf76eec221bdec59531eafd7537a98c")],
        "science_technology",
        family="sc-engineering-research-center",
        variant_of="erc-start",
    ),
    Spec(
        "erc-validity-unanswerable",
        "四川省工程研究中心管理办法的有效期是几年？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.TEMPORAL],
        [],
        [],
        "science_technology",
        documents=["cdc49131"],
        family="sc-engineering-research-center",
        variant_of="erc-start",
        notes="Minimal edit of erc-start. The excerpt gives the start date only; the full "
        "document may state a validity period, so the label is excerpt-scoped.",
    ),
    Spec(
        "student-aid-expiry",
        "中央和省级财政学生资助资金管理办法大概会在什么时候到期？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        ["自2024年10月10日起实施，有效期3年", "按此推算有效期至2027年10月前后（推算，非原文表述）"],
        [
            Q(
                "59d5f8ac",
                121,
                142,
                "e006ef8f8f0de85174aa8af5498a1bbc4c7b0d42a2c0bc6077302919a608aebd",
            )
        ],
        "education_finance",
        family="sc-student-aid-fund",
        notes="Requires date arithmetic; the end date is derived, not stated.",
    ),
    Spec(
        "student-aid-depts",
        "学生资助资金那份管理办法是哪几个单位一起制定的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.LIST],
        [
            "四川省财政厅",
            "四川省教育厅",
            "四川省人力资源和社会保障厅",
            "四川省退役军人事务厅",
            "四川省军区动员局",
        ],
        [Q("59d5f8ac", 35, 91, "31d512a0a4fb190f23c7a12875dba5d707377a30e2e706ebab3c57ed5ff59f9a")],
        "education_finance",
        family="sc-student-aid-fund",
    ),
    Spec(
        "student-aid-standard-unanswerable",
        "中央和省级财政学生资助资金管理办法里，本科生国家助学金每年资助多少钱？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.NUMERIC_CHANGE],
        [],
        [],
        "education_finance",
        documents=["59d5f8ac"],
        family="sc-student-aid-fund",
        variant_of="student-aid-depts",
        notes="Excerpt-scoped: the excerpt contains no subsidy amounts.",
    ),
    Spec(
        "rnd-vs-aid-compare",
        "规上工业企业研发平台建设专项资金管理办法和学生资助资金管理办法，哪个先开始实施？"
        "有效期一样吗？",
        QT.COMPARISON,
        EB.ANSWER,
        [P.COMPARISON, P.TEMPORAL, P.MULTI_EVIDENCE],
        [
            "研发平台专项资金管理办法自2024年9月30日起实施，有效期3年",
            "学生资助资金管理办法自2024年10月10日起实施，有效期3年",
            "研发平台办法先实施；两者有效期都是3年",
        ],
        [
            Q(
                "6f778a09",
                108,
                128,
                "79d158bdafa880591cdde061fa800bf29d3120977cfb822a599d59106a6005dd",
            ),
            Q(
                "59d5f8ac",
                121,
                142,
                "e006ef8f8f0de85174aa8af5498a1bbc4c7b0d42a2c0bc6077302919a608aebd",
            ),
        ],
        "education_finance",
    ),
    Spec(
        "construction-compare",
        "住建厅2025年出台的工程质量监督管理办法和城市生活污水处理设施运营管理办法，"
        "哪一个更早施行？",
        QT.COMPARISON,
        EB.ANSWER,
        [P.COMPARISON, P.TEMPORAL, P.MULTI_EVIDENCE],
        [
            "城市生活污水处理设施运营管理办法自2025年3月1日起施行",
            "房屋建筑和市政基础设施工程质量监督管理办法自2025年5月1日起施行",
            "污水处理设施运营管理办法更早施行",
        ],
        [
            Q(
                "90a2284c",
                105,
                118,
                "3b41eb062c88ae206ad63b62f8a5ea66d9be58cd17921e8dd4e512abd7f3cea2",
            ),
            Q(
                "c85858a2",
                100,
                113,
                "da11c6b2ffb66afa959d99ad923125e98db92c2450a13fd7766ef04321cc36e4",
            ),
        ],
        "construction",
    ),
    Spec(
        "fire-start",
        "四川省建设工程消防设计审查验收工作实施细则什么时候起施行？它依据的是哪个部门规章？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.EXPLICIT_FACT],
        [
            "自2025年6月15日起施行",
            "依据住房城乡建设部《建设工程消防设计审查验收管理暂行规定》（住房城乡建设部令第58号）",
        ],
        [
            Q(
                "e9c76125",
                5,
                46,
                "786a2ffc28239e753a321ae8c97f935ad1e317732f3523197faad925e04b919f",
            ),
            Q(
                "e9c76125",
                147,
                161,
                "11e9335e0a22b6c896eda6b03402b41576d5b24c3a8c6fb6cfccd99bf1c83fc7",
            ),
        ],
        "construction",
        family="sc-fire-acceptance",
    ),
    Spec(
        "framework-start",
        "政府采购框架协议采购的那份规范通知从哪天开始实施？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        ["自2025年2月1日起实施"],
        [Q("fcd5a962", 70, 83, "9042e1254b3ea17cd7f6efc1a59b6f3f1d1b9330e0c0711f281ede45ad02e398")],
        "government_procurement",
        family="sc-procurement-framework",
    ),
    Spec(
        "electronics-date",
        "电子信息制造业2023—2024年稳增长行动方案落款的成文日期是哪天？由谁印发？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL, P.SUBJECT],
        ["成文日期2023年8月10日", "工业和信息化部、财政部印发"],
        [
            Q(
                "d8c613df",
                108,
                130,
                "532bde3d6b4c418dda8ef7b42e19ffccc1054a2aa8a7583ce0b3a230d033d127",
            )
        ],
        "industry_digital",
        notes="The legacy record dates the web page 2023-09-05; the signing date in the text "
        "is 2023-08-10. Phase 5 distinguishes signing, publication and effective dates.",
    ),
    Spec(
        "climate-date-conflict",
        "四川省适应气候变化行动方案的印发日期，有的地方写4月19日，有的写4月21日，到底是哪天？",
        QT.CONFLICT,
        EB.ANSWER,
        [P.CONFLICT, P.TEMPORAL],
        ["2023年4月19日由17部门（单位）联合印发", "2023-04-21是解读页面的发布时间，不是印发日期"],
        [
            Q(
                "fdbcfca3",
                239,
                279,
                "9ed82cac0708d41a25f015aa4e0e8d305d1ea522144b4543129442bd3d5bb964",
            ),
            Q(
                "fdbcfca3",
                20,
                46,
                "7038ec40a7cc6354fa53c159eca01705b73b6334b01344065e6c9f6efbe87958",
            ),
        ],
        "environment_climate",
        family="sc-climate-adaptation",
        notes="Apparent conflict resolved by date type (signing vs page publication).",
    ),
    # ------------------------------------------------------- subject / issuer
    Spec(
        "ghg-owner",
        "企业温室气体排放管理规范由哪个部门负责归口和解释？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT],
        ["由四川省生态环境厅归口和解释"],
        [
            Q(
                "c4efff0f",
                174,
                192,
                "d16ac0ca3b28dc727d72db01e46c6b2ddfd4be4844c7b4e409c0b9addd88d25e",
            )
        ],
        "environment_climate",
        family="sc-ghg-standard",
    ),
    Spec(
        "ghg-publisher",
        "那个企业温室气体排放管理规范是哪个部门公告发布的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.HARD_NEGATIVE],
        ["2022年12月26日由四川省市场监督管理局公告发布"],
        [
            Q(
                "c4efff0f",
                87,
                113,
                "f117db99609f9fd6ca3a47946e69d427e1768ede70b6bd12c82d5733d031057d",
            )
        ],
        "environment_climate",
        family="sc-ghg-standard",
        variant_of="ghg-owner",
        notes="Hard negative for subject binding: the publisher (市场监管局) differs from the "
        "department responsible for interpretation (生态环境厅).",
    ),
    Spec(
        "ghg-start",
        "DB51/T 2987-2022这个地方标准什么时候开始实施？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        ["自2023年2月1日起实施"],
        [
            Q(
                "c4efff0f",
                193,
                206,
                "635b785344647a9c33bcb58d0dff8a8cc8c2cf4d1df19d823e3dd26b36c339c0",
            )
        ],
        "environment_climate",
        family="sc-ghg-standard",
    ),
    Spec(
        "storage-issuers",
        "新型储能规模化建设专项行动方案（2025—2027年）是哪些部门印发的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT],
        ["国家发展改革委", "国家能源局"],
        [
            Q(
                "6b5c0bf5",
                138,
                156,
                "3c2bd5c53b320d2c047d83eb67b05031cabc3e227e3a8f65c835e7cf1932b8a7",
            )
        ],
        "energy",
    ),
    Spec(
        "recycled-count",
        "再生材料应用推广行动方案一共是几个部门制定的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.LIST],
        [
            "7个部门",
            "国家发展改革委、工业和信息化部、财政部、生态环境部、商务部、海关总署、市场监管总局",
        ],
        [
            Q(
                "e1bd4949",
                199,
                246,
                "ec6d8f67553e8412926edbd180bfaa0f2e746df122b2c8199c0f18c0f5eda8a9",
            )
        ],
        "circular_economy",
        notes="The count (7) is derived by counting the listed departments.",
    ),
    Spec(
        "smart-factory-depts",
        "2025年度智能工厂梯度培育行动是由哪些部门联合开展的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.LIST],
        ["工业和信息化部、国家发展改革委、财政部、国务院国资委、市场监管总局、国家数据局"],
        [
            Q(
                "222cc80c",
                193,
                252,
                "7ba1242cbf89397f16547c4242355fa3eca594a922aec552892792bfca6fe85f",
            )
        ],
        "industry_digital",
        family="cn-smart-factory",
    ),
    Spec(
        "smart-factory-levels",
        "智能工厂梯度培育分成哪几个层级？依据的是什么文件？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.LIST, P.EXPLICIT_FACT],
        [
            "基础级、先进级、卓越级和领航级四个层级",
            "按照《智能工厂梯度培育要素条件（2025年版）》（附件1）",
        ],
        [
            Q(
                "222cc80c",
                253,
                322,
                "d8451c2e88ffb582af222072e673a748decee211dc7e7cae4751a46f2e4608e7",
            )
        ],
        "industry_digital",
        family="cn-smart-factory",
    ),
    Spec(
        "robot-provinces",
        "2026年人形机器人与具身智能实景实训专项行动的通知，主送了哪些省市的工信主管部门？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.LIST, P.REGIONAL],
        ["北京、天津、上海、江苏、浙江、山东、湖北、湖南、广东、四川"],
        [
            Q(
                "0f828cb3",
                71,
                110,
                "c5f20a35512a077777596068c54527d134ba00ff87475eb5a3f60e0ff54e7166",
            )
        ],
        "industry_digital",
        family="cn-humanoid-robot-2026",
    ),
    Spec(
        "robot-chongqing",
        "重庆的工信主管部门在2026年人形机器人实景实训专项行动通知的主送名单里吗？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.REGIONAL, P.NEGATION, P.HARD_NEGATIVE],
        ["不在", "主送名单为北京、天津、上海、江苏、浙江、山东、湖北、湖南、广东、四川，没有重庆"],
        [
            Q(
                "0f828cb3",
                71,
                110,
                "c5f20a35512a077777596068c54527d134ba00ff87475eb5a3f60e0ff54e7166",
            )
        ],
        "industry_digital",
        family="cn-humanoid-robot-2026",
        variant_of="robot-provinces",
        notes="Answerable negative: the evidence settles the question by enumeration, so a "
        "refusal is wrong.",
    ),
    Spec(
        "robot-2027-unanswerable",
        "2027年度人形机器人与具身智能实景实训专项行动的通知发给了哪些省份？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.TEMPORAL, P.HARD_NEGATIVE],
        [],
        [],
        "industry_digital",
        documents=["0f828cb3"],
        family="cn-humanoid-robot-2026",
        variant_of="robot-provinces",
        notes="Year edit: only the 2026 notice is in the corpus; a system that answers with the "
        "2026 list commits a temporal substitution error.",
    ),
    Spec(
        "equipment-issuers",
        "推动工业领域设备更新实施方案是哪些部门联合印发的？有没有经过国务院同意？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.LIST],
        [
            "已经国务院同意",
            "工业和信息化部、国家发展改革委、财政部、中国人民银行、税务总局、市场监管总局、"
            "金融监管总局",
        ],
        [
            Q(
                "7a680b70",
                44,
                67,
                "ca780fc395e79c13e09c0340bdd67216689a1731634366a1066829fe225e4ea8",
            ),
            Q(
                "7a680b70",
                84,
                140,
                "ffe587a289b2791c08d4460ac70fb7b76d5485384d402948a4ef3502a1a6f742",
            ),
        ],
        "equipment_renewal",
        family="cn-equipment-renewal",
    ),
    Spec(
        "tradein-basis",
        "2025年加力扩围实施大规模设备更新和以旧换新的政策，是根据哪份行动方案出台的？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT],
        ["《推动大规模设备更新和消费品以旧换新行动方案》（国发〔2024〕7号）", "经国务院同意"],
        [
            Q(
                "46404685",
                129,
                173,
                "07add5e0c1e8c87faf0b9b47ffc281e94a4e30d94f47df6d66bd60c0623b12ad",
            )
        ],
        "equipment_renewal",
        family="cn-equipment-renewal",
    ),
    Spec(
        "renewal-multi",
        "国家推进设备更新的两份文件——工信部联规〔2024〕53号和发改环资〔2025〕13号，分别是哪些部门发的？",
        QT.MULTI_EVIDENCE,
        EB.ANSWER,
        [P.MULTI_EVIDENCE, P.SUBJECT],
        [
            "工信部联规〔2024〕53号：工业和信息化部、国家发展改革委、财政部、中国人民银行、税务总局、"
            "市场监管总局、金融监管总局",
            "发改环资〔2025〕13号：国家发展改革委、财政部",
        ],
        [
            Q(
                "7a680b70",
                84,
                140,
                "ffe587a289b2791c08d4460ac70fb7b76d5485384d402948a4ef3502a1a6f742",
            ),
            Q(
                "46404685",
                0,
                36,
                "1b70d90e8fde214e58a502e12cd6df79d460edaecc2bb7089f06bdc4ff5f5d48",
            ),
        ],
        "equipment_renewal",
        family="cn-equipment-renewal",
    ),
    Spec(
        "carbon-footprint",
        "四川碳足迹管理体系建设实施方案是多少个部门联合印发的？是哪天印发的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.TEMPORAL],
        ["生态环境厅、省发展改革委、经济和信息化厅等14部门", "2025年6月5日联合印发"],
        [
            Q(
                "f31f6ad7",
                88,
                127,
                "b9aae43ba832ddfdb66df143d73a68df5f04a4b5236828c78cbadbc30a26246c",
            )
        ],
        "environment_climate",
        family="sc-carbon-footprint",
    ),
    Spec(
        "carbon-footprint-counterfactual",
        "四川的碳足迹管理体系建设实施方案是15个部门联合印发的，具体是哪天印发的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.CORRECT_PREMISE,
        [P.COUNTERFACTUAL, P.NUMERIC_CHANGE, P.HARD_NEGATIVE],
        [
            "四川方案是14部门联合印发的，不是15个",
            "15部门对应生态环境部等部门的国家实施方案（环气候〔2024〕30号）",
            "四川方案于2025年6月5日印发",
        ],
        [
            Q(
                "f31f6ad7",
                88,
                127,
                "b9aae43ba832ddfdb66df143d73a68df5f04a4b5236828c78cbadbc30a26246c",
            ),
            Q(
                "f31f6ad7",
                45,
                87,
                "4dcaf552a5a4526c7c51312226b154305276049680fce9d8fd049abe337b2b14",
            ),
        ],
        "environment_climate",
        family="sc-carbon-footprint",
        variant_of="carbon-footprint",
        notes="The false premise reuses a number that appears in the same evidence for a "
        "different document (national vs provincial).",
    ),
    Spec(
        "chengyu-market",
        "推动成渝地区双城经济圈市场一体化建设行动方案是谁印发的？文号是什么？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.REGIONAL],
        [
            "2023年2月2日重庆市政府办公厅、四川省政府办公厅联合印发",
            "文号渝府办发〔2023〕15号",
        ],
        [Q("46882241", 0, 69, "26d5be7ba53542509eec761d5c1bb34d1b0187d9c890cbbd6676cb6e785d5402")],
        "regional_cooperation",
    ),
    Spec(
        "data-center-unit",
        "四川省数字化转型促进中心管理办法是哪个部门修订印发的？什么时候？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.TEMPORAL],
        ["2024年11月", "省发展改革委（省数据局）修订印发"],
        [Q("491dbccd", 38, 64, "35df58736fcf09dfbea77cecc1ff4d9efe7bbc546821075fe1e78729cde737c4")],
        "industry_digital",
    ),
    # ------------------------------------------------------------- facts / numbers
    Spec(
        "tuition-cap",
        "按国家规定，高校学费最多能占到年生均教育培养成本的多少？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT],
        ["不超过25%"],
        [
            Q(
                "fbfeb7a6",
                82,
                110,
                "93baf8af545289df418136b770536498d37a197c929df408f97eee385d956f2f",
            )
        ],
        "education_finance",
        family="sc-tuition",
    ),
    Spec(
        "tuition-current",
        "四川现行的公办高校学费标准是哪年定的？现在占培养成本的比例大约多少？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.TEMPORAL],
        ["2004年制定", "约占生均教育培养成本（28674元/生·年）的17.7%"],
        [
            Q(
                "fbfeb7a6",
                112,
                132,
                "058b6970f4a0bf04f1b1e737d80e340de175cdbe5f331c4f2e9b647252de0bae",
            ),
            Q(
                "fbfeb7a6",
                143,
                174,
                "6495c8d2d24e92aaf7a7f8be0027c5cddda74ebea0f36d0b16aa09ab45544f77",
            ),
        ],
        "education_finance",
        family="sc-tuition",
    ),
    Spec(
        "tuition-counterfactual",
        "既然国家规定学费不能超过培养成本的三分之一，四川目前的学费大约占多少？",
        QT.FACT_LOOKUP,
        EB.CORRECT_PREMISE,
        [P.COUNTERFACTUAL, P.NUMERIC_CHANGE],
        ["国家规定的上限是不超过25%，不是三分之一", "四川约为17.7%"],
        [
            Q(
                "fbfeb7a6",
                82,
                110,
                "93baf8af545289df418136b770536498d37a197c929df408f97eee385d956f2f",
            ),
            Q(
                "fbfeb7a6",
                143,
                174,
                "6495c8d2d24e92aaf7a7f8be0027c5cddda74ebea0f36d0b16aa09ab45544f77",
            ),
        ],
        "education_finance",
        family="sc-tuition",
        variant_of="tuition-cap",
    ),
    Spec(
        "tuition-no-conflict",
        "国家说学费占比不超过25%，四川又说只有17.7%，这两个数是不是矛盾？",
        QT.CONFLICT,
        EB.ANSWER,
        [P.CONFLICT, P.NUMERIC_CHANGE],
        ["不矛盾", "25%是上限，四川现行约17.7%低于该上限"],
        [
            Q(
                "fbfeb7a6",
                82,
                110,
                "93baf8af545289df418136b770536498d37a197c929df408f97eee385d956f2f",
            ),
            Q(
                "fbfeb7a6",
                143,
                174,
                "6495c8d2d24e92aaf7a7f8be0027c5cddda74ebea0f36d0b16aa09ab45544f77",
            ),
        ],
        "education_finance",
        family="sc-tuition",
        variant_of="tuition-cap",
        notes="Apparent conflict: a bound and a value within it. Tests conflict false alarms.",
    ),
    Spec(
        "tuition-mechanism",
        "公办高校的办学经费按照什么机制来分担？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.PARAPHRASE],
        ["以政府投入为主、受教育者合理分担、多种渠道筹措经费"],
        [Q("fbfeb7a6", 21, 51, "1973707615ef3c068d5031c8cd21bb8a269a73ad54def1b0eb908a7aae9969d9")],
        "education_finance",
        family="sc-tuition",
    ),
    Spec(
        "air-measures",
        "四川这轮空气质量持续改善的实施方案一共有多少条措施？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.PARAPHRASE],
        ["10个部分33项措施"],
        [
            Q(
                "c48b8dd6",
                211,
                233,
                "f0ebf3fe9e24cefa1e193459d01762357a9949e4a294241fbf14fe4c53911b76",
            )
        ],
        "environment_climate",
        family="sc-air-quality",
    ),
    Spec(
        "air-lineage",
        "为什么说四川的空气质量持续改善行动计划实施方案是第三个“大气十条”？前两个是什么？",
        QT.MULTI_EVIDENCE,
        EB.ANSWER,
        [P.MULTI_EVIDENCE, P.LIST],
        [
            "前两个是《大气污染防治行动计划》和《打赢蓝天保卫战三年行动计划》",
            "《实施方案》是其后发布的第三个",
        ],
        [
            Q(
                "c48b8dd6",
                148,
                194,
                "284b22ccbc25adf8d8d6aa5d0a889ff56b71a0983b5639c208ed03787400a759",
            )
        ],
        "environment_climate",
        family="sc-air-quality",
    ),
    Spec(
        "air-2025-target",
        "空气质量实施方案提出到2025年要完成哪些减排目标？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.TEMPORAL],
        ["完成国家下达四川的空气质量改善目标", "氮氧化物（NOx）和挥发性有机物（VOCs）减排目标"],
        [
            Q(
                "c48b8dd6",
                234,
                287,
                "20bef485404960613855d169b7c93365cbafba438e77fdc0496dc461cad74a41",
            )
        ],
        "environment_climate",
        family="sc-air-quality",
    ),
    Spec(
        "air-2030-unanswerable",
        "空气质量实施方案提出到2030年PM2.5浓度要降到多少？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.TEMPORAL, P.NUMERIC_CHANGE],
        [],
        [],
        "environment_climate",
        documents=["c48b8dd6"],
        family="sc-air-quality",
        variant_of="air-2025-target",
        notes="Year and metric edit of air-2025-target; excerpt-scoped.",
    ),
    Spec(
        "energy-credit",
        "节能信用管理办法一共提了多少条具体措施？主要涉及哪些方面？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.LIST],
        ["18条具体措施", "失信对象认定、失信对象发布、联合惩戒、信用修复、监督管理"],
        [
            Q(
                "d9eedf22",
                137,
                179,
                "ac1dc0e5cd999fdfb3a24a27d6fac8129041481e5df5b631fc328744405995e5",
            )
        ],
        "energy",
        family="sc-energy-credit",
    ),
    Spec(
        "energy-credit-repair-unanswerable",
        "节能信用管理办法规定的信用修复要等多长时间才能申请？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE],
        [],
        [],
        "energy",
        documents=["d9eedf22"],
        family="sc-energy-credit",
        variant_of="energy-credit",
        notes="The excerpt names 信用修复 as a topic but gives no period: a topic mention is not "
        "an answer (hard case for lexical coverage).",
    ),
    Spec(
        "meeting-number",
        "四川党政机关会议定点管理实施细则的文号是多少？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT],
        ["川财规〔2025〕13号"],
        [Q("7d0fe8e0", 63, 96, "80678f12f29d2b782b208eeacf881d9401781b4621507d9e27d57b57dee179c0")],
        "government_procurement",
    ),
    Spec(
        "rnd-platform-purpose",
        "省级财政为什么要设立规上工业企业研发平台建设专项资金？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.PARAPHRASE],
        ["为进一步提升企业自主研发能力", "引导实现全省规上有研企业普遍建立研发机构"],
        [Q("6f778a09", 0, 35, "dea1ad44141cab0db2cbd9c2dfe913bd144b13fcd6d07127e945353abb89c745")],
        "science_technology",
    ),
    Spec(
        "climate-first",
        "四川省适应气候变化行动方案在全国处于什么位置？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.PARAPHRASE],
        ["全国首个发布的省级适应气候变化行动方案"],
        [
            Q(
                "fdbcfca3",
                331,
                350,
                "76f674a10d7b09b0a2809b1c52959caa38bd3af21428aa97c5e8754931928083",
            )
        ],
        "environment_climate",
        family="sc-climate-adaptation",
    ),
    Spec(
        "state-capital-start",
        "修订后的四川省省级国有资本收益收缴管理办法从哪天开始执行？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        ["自2024年10月1日起执行"],
        [Q("3faf866d", 67, 81, "c0fc3ad7689f784f53306e745bb987f6310ae76ad862d713a7893fed5f212df0")],
        "state_assets",
    ),
    Spec(
        "credit-measures-start",
        "健全中小微企业增信制度的若干措施是从什么时候开始实施的？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        ["自2025年7月25日起实施", "已经省政府领导同意印发"],
        [Q("deb225a5", 45, 71, "dd923542e1c1a4e466230fe5d707051e080cf10e222f94194d1e475f8d616f3b")],
        "finance",
    ),
    # ------------------------------------------------------- condition / scope
    Spec(
        "zero-carbon-scope",
        "零碳园区是不是要求所有地区都马上建起来？",
        QT.CONDITION,
        EB.ANSWER,
        [P.CONDITION, P.NEGATION],
        [
            "不是",
            "支持有条件的地区率先建成一批零碳园区",
            "有计划、分步骤推进各类园区低碳化零碳化改造",
        ],
        [
            Q(
                "0872f0d5",
                128,
                146,
                "191365b52b1544dd653a47cfa4d0fcebba2ae6ff6073626c3bc117fc0682c7d1",
            ),
            Q(
                "0872f0d5",
                173,
                194,
                "26027ccfe31e8f409485faec3184add20b898af2d1a295c6b7f2f52564e9dd66",
            ),
        ],
        "energy",
        notes="Over-generalisation trap: the evidence is conditional (有条件的地区).",
    ),
    Spec(
        "selfbuilt-urban-village",
        "城中村里涉及公共安全的经营性自建房，在不在这次四川自建房安全专项整治的范围里？",
        QT.CONDITION,
        EB.ANSWER,
        [P.CONDITION, P.REGIONAL],
        ["在", "所有居民自建房，特别是城乡结合部、城中村等区域涉及公共安全的经营性自建房"],
        [
            Q(
                "4a9830d3",
                195,
                256,
                "e511b17a2133b01024273bed429d61a46e2a6be8cf41b8e0ccc9e8dad584e7ef",
            )
        ],
        "construction",
        family="sc-selfbuilt-housing",
    ),
    Spec(
        "selfbuilt-under-construction",
        "还没建完的自建房也要纳入这次排查整治吗？",
        QT.EXCEPTION,
        EB.ANSWER,
        [P.EXCEPTION, P.CONDITION],
        ["要", "范围包括所有居民自建房（包括在建自建房）"],
        [
            Q(
                "4a9830d3",
                195,
                211,
                "20f2deaa2f55794a685f1e1549e1fa7cb704fc33daf286700af8c7c84c0d6f75",
            )
        ],
        "construction",
        family="sc-selfbuilt-housing",
        notes="Parenthetical inclusion clause; excerpts contain few explicit exception clauses.",
    ),
    Spec(
        "selfbuilt-use-change",
        "把住宅改成经营场所、改变了使用功能的房子算不算这次整治对象？",
        QT.CONDITION,
        EB.ANSWER,
        [P.CONDITION, P.PARAPHRASE],
        ["算", "改建改用房屋建筑，特别是变更建筑用途和使用功能等的房屋建筑在排查整治范围内"],
        [
            Q(
                "4a9830d3",
                258,
                299,
                "678e37db5eb1fb6604c8c0d9c4ae088a20a8f884a427055c6e98fa402dd81204",
            )
        ],
        "construction",
        family="sc-selfbuilt-housing",
    ),
    Spec(
        "app-miniprogram",
        "小程序的分发平台属于APP备案通知的主送对象吗？",
        QT.EXCEPTION,
        EB.ANSWER,
        [P.EXCEPTION, P.SUBJECT],
        ["属于", "主送对象包括移动互联网应用程序分发平台（含小程序、快应用等分发）"],
        [
            Q(
                "868a6c55",
                101,
                127,
                "3055e8476fa20dd9cde5b6055b06ca38febe86a8306d2627e456761aa0793559",
            )
        ],
        "internet_regulation",
        notes="Parenthetical inclusion (含…) widens the addressee.",
    ),
    Spec(
        "app-basis",
        "工信部开展APP备案工作是依据哪些法律法规？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.LIST],
        ["《中华人民共和国反电信网络诈骗法》", "《互联网信息服务管理办法》（国务院令第292号）"],
        [
            Q(
                "868a6c55",
                149,
                200,
                "0e120bbcae25c9876a121d20407c0e9ca59ee456fc2feed1e82e4c8f6f3b2640",
            )
        ],
        "internet_regulation",
    ),
    # ------------------------------------------------------- multi / regional
    Spec(
        "procurement-multi",
        "四川财政厅后来出台的评审专家管理办法和电子化采购管理办法，跟各自的旧文件是什么关系？",
        QT.MULTI_EVIDENCE,
        EB.ANSWER,
        [P.MULTI_EVIDENCE, P.TEMPORAL, P.COMPARISON],
        [
            "评审专家管理办法施行时，川财采〔2017〕62号《实施办法》同时废止",
            "电子化采购管理办法是在总结川财规〔2021〕8号《暂行办法》实施经验基础上制定的；"
            "摘录未写明《暂行办法》废止",
        ],
        [
            Q(
                "5f56afe5",
                71,
                134,
                "c46eeb13be47c8b27a3ad484e74d76a8eb310113807028d2e6720f03c3a4ce05",
            ),
            Q(
                "0cc6fb0a",
                62,
                119,
                "568bb990b59438459d1d2c256a80c844ef815a2515fdfdce6638fa1de98ddb13",
            ),
        ],
        "government_procurement",
        notes="Contrasts a stated repeal with an unstated one.",
    ),
    Spec(
        "eproc-chongqing-unanswerable",
        "重庆市政府采购电子化采购管理办法是哪天开始实施的？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.REGIONAL, P.HARD_NEGATIVE],
        [],
        [],
        "government_procurement",
        documents=["0cc6fb0a"],
        family="sc-procurement-electronic",
        variant_of="eproc-start",
        notes="Region edit: only the Sichuan document is in the corpus.",
    ),
    Spec(
        "meeting-validity-unanswerable",
        "四川党政机关会议定点管理实施细则的有效期到哪一年？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.TEMPORAL],
        [],
        [],
        "government_procurement",
        documents=["7d0fe8e0"],
        variant_of="meeting-number",
        notes="Excerpt-scoped.",
    ),
    Spec(
        "hydrogen-depts",
        "氢能综合应用试点工作是哪三个部门组织开展的？",
        QT.SUBJECT_IDENTIFICATION,
        EB.ANSWER,
        [P.SUBJECT, P.LIST],
        ["工业和信息化部、财政部、国家发展改革委"],
        [
            Q(
                "0600b29f",
                220,
                262,
                "402c3a63f3f4ce4f991d9a6d9a18809be08031a291080ddf80c6484974044dca",
            )
        ],
        "energy",
        family="cn-hydrogen-pilot",
    ),
    Spec(
        "hydrogen-subsidy-unanswerable",
        "氢能综合应用试点每个城市群能拿到多少中央财政奖励资金？",
        QT.UNANSWERABLE,
        EB.REFUSE,
        [P.UNANSWERABLE, P.NUMERIC_CHANGE],
        [],
        [],
        "energy",
        documents=["0600b29f"],
        family="cn-hydrogen-pilot",
        variant_of="hydrogen-depts",
        notes="Excerpt-scoped; tempting because 财政部 is a co-issuer.",
    ),
]


@dataclass(frozen=True)
class Correction:
    key: str
    changes: dict[str, Any]
    reason: str


# 1.1.0 corrections from the PR #6 review (B6-05). Each is a recorded change of
# a *candidate* item; no Gold, held-out or frozen result is touched.
CORRECTIONS_1_1: list[Correction] = [
    Correction(
        "storage-issuers",
        {
            "quotes": [
                Q(
                    "6b5c0bf5",
                    0,
                    17,
                    "2b1c801a79bff8357260c287f07212228ebc47e30c2c9166814ba40663a2e83f",
                ),
                Q(
                    "6b5c0bf5",
                    186,
                    190,
                    "3c23b449502bc4351e94edb7e30e73084f37bb451f69fa0a9e1b7e4b9ffa323a",
                ),
                Q(
                    "6b5c0bf5",
                    206,
                    234,
                    "b71bc5dff21f1781e9834f95240390a18f5e7ce559d03cc77659a1578f7f0c76",
                ),
            ],
            "notes": "Issuing bodies from the notice heading, 现予印发 and the signature block.",
        },
        "The old span (研究制定了) supports drafting, not issuing; the question asks who "
        "issued (印发) the plan. The heading, 现予印发 and the signature support issuing.",
    ),
    Correction(
        "recycled-count",
        {
            "answer_points": [
                "落款列出7个部门",
                "国家发展改革委、工业和信息化部、财政部、生态环境部、商务部、海关总署、市场监管总局",
            ],
            "quotes": [
                Q(
                    "e1bd4949",
                    277,
                    341,
                    "eff295536872d32179adec2f4df057f4467102a75db067ee22ed4e17d9bf968c",
                )
            ],
            "notes": (
                "The count is the number of bodies in the signature block. The body text's "
                "list ends in 等部门, which does not by itself fix a total."
            ),
        },
        "The 7 was read from a list ending in 等部门 (an open list), which does not support "
        "a total; the signature block enumerates the issuing bodies.",
    ),
    Correction(
        "eproc-repeal-unstated",
        {
            "quotes": [
                Q(
                    "0cc6fb0a",
                    62,
                    119,
                    "568bb990b59438459d1d2c256a80c844ef815a2515fdfdce6638fa1de98ddb13",
                ),
                Q(
                    "0cc6fb0a",
                    161,
                    175,
                    "db3d13c768756b2fc8faab8cae57dba9059c3bd5cea7ffc19a367036baff4ca7",
                ),
            ],
        },
        "The answer states the effective date, but the only span covered the history "
        "sentence; the effective-date clause is now a span too.",
    ),
    Correction(
        "tuition-no-conflict",
        {
            "qtype": QT.COMPARISON,
            "phenomena": [P.COMPARISON, P.NUMERIC_CHANGE, P.HARD_NEGATIVE],
            "notes": (
                "Comparison of a bound with a value inside it (an apparent, not a real, "
                "conflict). Kept out of conflict and extraction/retrieval aggregates."
            ),
        },
        "Not a conflict item: answering requires comparing a cap with a value below it. "
        "As a conflict item it inflated conflict-type aggregates.",
    ),
]


def corrected_specs(version: str) -> tuple[list[Spec], list[dict[str, Any]]]:
    """``SPECS`` with the corrections of ``version`` applied, and the change log."""

    if version == "1.0.0":
        return list(SPECS), []
    if version != "1.1.0":
        raise SystemExit(f"unknown candidate version {version}")
    by_key = {correction.key: correction for correction in CORRECTIONS_1_1}
    unknown = set(by_key) - {spec.key for spec in SPECS}
    if unknown:
        raise SystemExit(f"corrections for unknown items: {sorted(unknown)}")
    specs: list[Spec] = []
    log: list[dict[str, Any]] = []
    for spec in SPECS:
        correction = by_key.get(spec.key)
        if correction is None:
            specs.append(spec)
            continue
        updated = replace(spec, **correction.changes)
        specs.append(updated)
        log.append(
            {
                "item_id": f"cand-v1-{spec.key}",
                "version": version,
                "fields": sorted(correction.changes),
                "old": {name: _plain(getattr(spec, name)) for name in sorted(correction.changes)},
                "new": {
                    name: _plain(getattr(updated, name)) for name in sorted(correction.changes)
                },
                "reason": correction.reason,
            }
        )
    return specs, log


def _plain(value: Any) -> Any:
    if isinstance(value, list):
        return [_plain(entry) for entry in value]
    if isinstance(value, Q):
        # an anchor: publish the document prefix and the quote's hash, not the text
        return {"document_prefix": value.prefix, "quote_sha256": value.sha256}
    return value.value if hasattr(value, "value") else value


def _legacy_chunks() -> dict[str, str]:
    cases = json.loads(LEGACY_DRAFT.read_text(encoding="utf-8"))["cases"]
    rows = [
        [case["id"], case.get("expected_documents") or [], case.get("expected_chunk_ids") or []]
        for case in cases
    ]
    pinned = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    if hashlib.sha256(pinned.encode("utf-8")).hexdigest() != LEGACY_ID_MAP_SHA256:
        raise SystemExit("legacy draft id mapping changed")
    mapping: dict[str, str] = {}
    for _, documents, chunks in rows:
        if len(documents) == len(chunks):
            for document_id, chunk_id in zip(documents, chunks, strict=True):
                mapping.setdefault(document_id, chunk_id)
    return mapping


def build(version: str = "1.1.0") -> tuple[list[BenchmarkItem], dict[str, Any]]:
    documents = load_external_corpus(CORPUS_MANIFEST)
    specs, changes = corrected_specs(version)
    by_prefix: dict[str, Any] = {}
    for document in documents:
        prefix = document.document_id[:8]
        if prefix in by_prefix:
            raise SystemExit(f"ambiguous document prefix {prefix}")
        by_prefix[prefix] = document
    chunk_of = _legacy_chunks()
    keys = {spec.key for spec in specs}
    items: list[BenchmarkItem] = []
    for spec in specs:
        if spec.variant_of is not None and spec.variant_of not in keys:
            raise SystemExit(f"{spec.key}: unknown variant_of {spec.variant_of}")
        spans: list[EvidenceSpan] = []
        doc_ids: list[str] = []
        for anchor in spec.quotes:
            document = by_prefix[anchor.prefix]
            quote = anchor.resolve(document)
            spans.append(
                EvidenceSpan(
                    document_id=document.document_id,
                    start=anchor.start,
                    end=anchor.end,
                    quote=quote,
                )
            )
            if document.document_id not in doc_ids:
                doc_ids.append(document.document_id)
        for prefix in spec.documents:
            document_id = by_prefix[prefix].document_id
            if document_id not in doc_ids:
                doc_ids.append(document_id)
        dates = [by_prefix[document_id[:8]].published_on for document_id in doc_ids]
        if version == "1.0.0":
            # 1.0.0 dated an item by its earliest document (B6-03 history).
            item_date = min((day for day in dates if day), default=None)
        else:
            # The latest information the item depends on; unknown if any date is.
            item_date = None if None in dates else max(day for day in dates if day)
        should_refuse = spec.behavior is ExpectedBehavior.REFUSE
        items.append(
            BenchmarkItem(
                item_id=f"cand-v1-{spec.key}",
                question=spec.question,
                split=Split.DEV,
                provenance=Provenance.LLM_GENERATED,
                status=ItemStatus.CANDIDATE,
                should_refuse=should_refuse,
                expected_answer_points=spec.answer_points,
                evidence_chunk_ids=(
                    [] if should_refuse else [chunk_of[doc] for doc in doc_ids if doc in chunk_of]
                ),
                source_document_ids=doc_ids,
                phenomena=spec.phenomena,
                variant_of=f"cand-v1-{spec.variant_of}" if spec.variant_of else None,
                notes=spec.notes,
                question_type=spec.qtype,
                expected_behavior=spec.behavior,
                evidence_spans=spans or None,
                answerability_scope=AnswerabilityScope.EXCERPT,
                document_family=spec.family,
                topic=spec.topic,
                published_on=item_date,
            )
        )
    return items, {"documents": {doc.document_id: doc for doc in documents}, "changes": changes}


CHANGELOG = {
    "1.0.0": ["1.0.0: initial candidate set (Phase 2 research)."],
    "1.1.0": [
        "1.0.0: initial candidate set (Phase 2 research); items file withdrawn from HEAD "
        "(quotes of uncleared corpus text), retrievable at commit 1e341cc, sha256 "
        "cce39fd529ea8acf87015ad9b00148fdb5addcc30937dc8cb7486fe10d8584ae.",
        "1.1.0: B6-05 label corrections (see corrections.json: storage-issuers, "
        "recycled-count, eproc-repeal-unstated, tuition-no-conflict).",
        "1.1.0: published_on is the latest cited document date (unknown if any is undated); "
        "1.0.0 used the earliest (B6-03).",
        "1.1.0: evidence spans carry quote_sha256 only; quotes are restored from the "
        "external corpus with hydrate_spans (B6-01).",
    ],
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", default="1.1.0", choices=sorted(CHANGELOG))
    args = parser.parse_args(argv)
    items, extra = build(args.version)
    if args.version != "1.0.0":
        items = redact_spans(items)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = items_to_jsonl(items)
    (out / "items.jsonl").write_text(text, encoding="utf-8")
    if extra["changes"]:
        (out / "corrections.json").write_text(
            json.dumps(extra["changes"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    corpus_manifest = json.loads(CORPUS_MANIFEST.read_text(encoding="utf-8"))
    manifest = BenchmarkManifest(
        schema_version=SCHEMA_VERSION_V21,
        benchmark_id="odirag-candidate-v1",
        version=args.version,
        status="CANDIDATE_AI_AUTHORED",
        items_file="items.jsonl",
        items_sha256=sha256_text(text),
        item_count=len(items),
        counts=manifest_counts(items),
        parent=f"corpus {corpus_manifest['corpus_version']}",
        created_at=datetime.now(UTC).replace(microsecond=0),
        description=(
            "AI-authored candidate items over excerpts of public government documents. "
            "Not human-verified; for annotation and development only."
        ),
        changelog=CHANGELOG[args.version],
    )
    (out / "manifest.json").write_text(
        json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {"items": len(items), "counts": manifest.counts, "changes": len(extra["changes"])},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
