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
* answer points are written as ``A(sha256)`` (B6-07). They are answer keys taken or
  adapted from the same uncleared corpus text, and being short does not make them
  redistributable. The texts are a local external input (``ANSWER_POINTS``, pinned by
  ``ANSWER_POINTS_SHA256``). Without it the build writes the public view, where every
  answer point is ``withheld:sha256:<hex>``; with it, the full items, byte-identical to
  the pinned files;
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
  # public view (answer points withheld), the tracked files
  PYTHONPATH=backend python scripts/eval/build_candidate_items.py \
      --out data/evaluation/v2/candidate_v1_1
  # full items, local only; needs the answer-point texts (see the candidate README)
  # and --authorized-local-use, which every full-text option requires (B6-07-R). The
  # flag records the operator's confirmation; it is not a legal clearance.
  PYTHONPATH=backend python scripts/eval/build_candidate_items.py \
      --answer-points data/external/benchmark_v2/candidate_v1/answer_points.json \
      --authorized-local-use --out data/external/benchmark_v2/candidate_v1_1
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
# Answer-point texts: a local external input, never committed (B6-07). The pin is the sha256
# of the canonical mapping (see ``answer_point_digest``), not of the file bytes.
ANSWER_POINTS = REPO / "data/external/benchmark_v2/candidate_v1/answer_points.json"
ANSWER_POINTS_SHA256 = "f42c0ad8b32ee5a7a7069f26f6969003fa19eaf6fe26a269db7261fef5ce6a32"
# The full item files the answer-point texts may be recovered from (B6-07).
FULL_ITEMS_SHA256 = {
    "1.0.0": "cce39fd529ea8acf87015ad9b00148fdb5addcc30937dc8cb7486fe10d8584ae",
    "1.1.0": "ff9f44540d6e7f36049972d41917837196d9a1a8e0847ba4ab126051a991854f",
}
WITHHELD_PREFIX = "withheld:sha256:"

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


class A(NamedTuple):
    """An answer point, written as the sha256 of its text; the text is an external input."""

    sha256: str

    def resolve(self, texts: dict[str, str] | None) -> str:
        if texts is None:
            return WITHHELD_PREFIX + self.sha256
        text = texts.get(self.sha256)
        if text is None or sha256_text(text) != self.sha256:
            raise SystemExit(f"answer point {self.sha256[:12]} is missing from the external texts")
        return text


def answer_point_digest(texts: dict[str, str]) -> str:
    canonical = json.dumps(texts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


AUTHORIZATION_REQUIRED = (
    "reading the full answer-point texts needs --authorized-local-use: the operator confirms "
    "local use is permitted (this flag records that confirmation; it is not a legal clearance)"
)


def require_authorized_local_use(authorized_local_use: bool) -> None:
    """Refuse before any full answer-point file is opened, parsed or written (B6-07-R)."""

    if not authorized_local_use:
        raise SystemExit(AUTHORIZATION_REQUIRED)


def load_answer_points(path: Path, *, authorized_local_use: bool) -> dict[str, str]:
    require_authorized_local_use(authorized_local_use)
    texts = json.loads(path.read_text(encoding="utf-8"))["answer_points"]
    if answer_point_digest(texts) != ANSWER_POINTS_SHA256:
        raise SystemExit(f"{path}: answer-point texts do not match ANSWER_POINTS_SHA256")
    return {str(key): str(value) for key, value in texts.items()}


@dataclass
class Spec:
    key: str
    question: str
    qtype: QuestionType
    behavior: ExpectedBehavior
    phenomena: list[Phenomenon]
    answer_points: list[A]  # answer-point anchors, see A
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
        [
            A("db3d13c768756b2fc8faab8cae57dba9059c3bd5cea7ffc19a367036baff4ca7"),
            A("2db77a956975607fefab7adc9c7ed6d9c46d1adefc376695dc7b47e8a4460297"),
        ],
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
        [A("d312b916aed9ac2276f6e4ba7d701cc658cc91a19bec0606f4358d2f1f683da7")],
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
            A("a8015e8ffa02121076d4b0945f08e35172fe204efb51d2573fef28f1dcc58c41"),
            A("be61ed0bbc9eee7e0574b6430290940253aedec18c7d7379fb7152bae4499d99"),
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
            A("278c25923aa72b6f53a4566ecc55a018115c09f4e4fd2176839bec48d1b87f38"),
            A("3d32ca1f991f11c2c38cf69428b62fa3c6d733ce57566c65ef4d05e1329be2cd"),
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
        [A("18c30692c2e6928678d4386bfd19b98812fae84b2976ade4a923b242a716ddac")],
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
        [
            A("976498a9eee0dd972a4522eef9f3b418924acfd822cd12fb32037417153b3909"),
            A("3e4741813278636eb92b694368ac18102c9297895596e90e3c1df1aa5de9a8d7"),
        ],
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
        [A("18c30692c2e6928678d4386bfd19b98812fae84b2976ade4a923b242a716ddac")],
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
        [
            A("e006ef8f8f0de85174aa8af5498a1bbc4c7b0d42a2c0bc6077302919a608aebd"),
            A("5abf012b363b8101572097a6386ef4f68b42adb0dff05f8404888ced26bdc1f7"),
        ],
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
            A("b479c857286c564fe17ce98834d9051b684488732c22f0bd375f47d6fbc74f6a"),
            A("8f8f36dc0877268c471c14ea147dea5a79df9ab652981afb18c7a4fb58fa039f"),
            A("2cab797cd043b6e74d7d99244c052969141563ea7725e65c1b3cb485234ed86b"),
            A("684ee5e728c71faeb3c7b0a2d4f152adb5109a194d1f09588d9e5d3a565938de"),
            A("4f0c270b7c12cf225a5c33b2f987a11da0fa60f484a0148664985fe15ae1fa3b"),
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
            A("70a287f1db010bd76fe2d583cd1785465fd58e80ae69743d73b2a53723cf4682"),
            A("a4fa7d2c30a2cc7f9acf89db0bc4dd656fd51cb1348c20558624494a9f613ef4"),
            A("15adaf9a56af7e87207ea6728e168ed2aaabdce45bfb2bfb78c126eae9b2a94b"),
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
            A("9e98e6fdbe2fefc898e028cda085bbf5b31a632ff8b70256a1af4610efcdc471"),
            A("7129754f5e8faa1b31e6ff22e4435e0fcf50d1fe5e9cb62a230dafa209bf329f"),
            A("186acd76f7fb5b5875887bb4a9af5026123e568effda28d4e73cdff4dbae8adc"),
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
            A("11e9335e0a22b6c896eda6b03402b41576d5b24c3a8c6fb6cfccd99bf1c83fc7"),
            A("2168730c4caeea6dcdff3ed9e69eb1a06d00fcaa81a6c8463e94a0978b242ff4"),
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
        [A("9042e1254b3ea17cd7f6efc1a59b6f3f1d1b9330e0c0711f281ede45ad02e398")],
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
        [
            A("34734419fdf1bb7a41bd5733f3f8ca5b224f312d63effd35ed8a91730e23a5d6"),
            A("b1afcfeca5c94154fed29535c9db676d6bd8cac044d6c8d6e57fed41957c3212"),
        ],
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
        [
            A("3c9e4b71e734b7352286833f6cf43135708176459c90ba128592c24c666b59fe"),
            A("2fa4693438920bfe6058f8ef283813c29debee6f3884092d7d2f0ff511ed670c"),
        ],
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
        [A("c82af6806f70251b1b0129a649eae725e11aae6e74a21af006c19cd9f7869d60")],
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
        [A("28e370208f8875204f787b1228fbb67e768e0407e168ddd19314bd1e35d665ad")],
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
        [A("635b785344647a9c33bcb58d0dff8a8cc8c2cf4d1df19d823e3dd26b36c339c0")],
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
        [
            A("7f21a299bd4bf2c5c1f408a3951cca456de65f749edaa22f4e5e4d7d3dd5031e"),
            A("32c24e817cd5414077d3a295eca9b1427d43bab386f835fe8bf7ef15ddf02a37"),
        ],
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
            A("29e67692aa6401cccaf768824a7f71b0ce635979c75f2859a97230ab3a66647f"),
            A("f6b2ef0e3c96e9d0355d506520497d2fa771b3a184735bf69db77cedb2287611"),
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
        [A("f5732539a3a7610127c0914264992d0b5e11a7cb6c20312f767a2c31bf0016b5")],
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
            A("6f35414d6729d663ae4e48f8f0dd358c26f53d1d905f8d15da13ec84eed2b539"),
            A("fef97c9b707b532ac6888df388f0831bc3161058a5fd7f0a1249b3f1892327f0"),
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
        [A("913497bf7112fc30dd74eacc4d0849e23e5a0f771d217879683b9e5955677696")],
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
        [
            A("71cd309374c44fa30f2238a74be3d517c06a11fc6200e56b0d22aed0ee20e951"),
            A("6d53e6f972db226913caa58d546abddc3439a461c37582b4d6edbdbe71230c21"),
        ],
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
            A("1059a820003212b60138daf9bf8262b20804f92257c5fd2a9a81c395085a78c7"),
            A("7c81aea28d3ace908e00c50e9fb737ff786c0ecd8306c1ab328ab36e5a023fd6"),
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
        [
            A("e10907ff4fabee703ba7409481c28a953643d373c5a3adfccd0455fa18ac27d8"),
            A("5eaa2bc79478f502aa5b6e075484571755e19ddc686d13e9a4ea7745854a4736"),
        ],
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
            A("058d8ae3caef02725cf87a8ef034b597ac5e28a349ace4b81d97e1c45bc5ac66"),
            A("a78eaf1adecd3f3542bf3700411919c2b3e81775c99b1da55697cecdefb5496a"),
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
        [
            A("3d8630585203267f6e6d9c95feb593513ac9189110dd8ea0247567d54338af1a"),
            A("8d5581ba5c65d06acbfb960a4516811ee7642d52731a408c7b8c17756b95b7a0"),
        ],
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
            A("e3b7298361bf3d24576fc032cdb2bd11fc7b10fb594e169b1e42c8ea326aed44"),
            A("fe6274e7a46f318ab13c85d45611ccc041f82d730155216127947e8f8218342e"),
            A("dc94a01f7319bf8f6ce4d1869747a6f743f2708637cb79fcaca25311c0821646"),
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
            A("321e3379de878ca4085ec39ff415665949308751692e2df154c525d91587388f"),
            A("0f539b9982b95fbf82efbe28b922c2913621e5bf1d13aef6a5adacf93a58dec4"),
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
        [
            A("8dbdbd26aa8465c7a8fe2ddd62dfc3aa182498449381d801b392da265ddc55f3"),
            A("728b44663e51a90e278b8ea410650ee813a9ae705666c8737b93166e0ce92c54"),
        ],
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
        [A("0d5d8d3640e78c31fb7039ffe4b609fa0fc1ed3cdd802cc6d665b49c2ce86ec9")],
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
        [
            A("6109b06bb116be1934931c35ba5a0e5b2301c2254015304d765f2e89d5903cc8"),
            A("d4ed6f4a0b9204f91ee08295b0b354053fedbbdfc5605a0863e61621cc18619d"),
        ],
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
        [
            A("4e8a2f812e516464d685bea76556b1336d9e0a7f135c057668637273ada50954"),
            A("84987d55efb3a79e5fdb4cb9d24a3f8eea22933d84a31cc6d3bc4e89e3598115"),
        ],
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
        [
            A("c87794487fbe8133358e31f3763f150fe8a7274af0a2f781bff7de8d120ef2a4"),
            A("029cd06a4320ef48653f2f15bde07f41c7da4497852fe41d4d6d9b28d270df36"),
        ],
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
        [A("f59e6bfecb4e1af0f4b4100727834be6b1c09d7642600e1b6c15d682b8e726de")],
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
        [A("e73a0eec2fd818e233d00ea24c95a494b8ebd3891c18e8e521861e76eff3a369")],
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
            A("889173aec188dd6544e07cdcaf06c1ea3f516048dc8cb48f4d08b583173094eb"),
            A("1a0867b3759500f6d9c157311c4709784309a987ad89a30f092485140657b58e"),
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
        [
            A("f914192e3e1fe4dc8507c782719be3f491e1392a2a704dc87f754147146b88a6"),
            A("e3b8cb5dffebe2d679dff32b3e0ce9119c4c29f1e38c74ff90d90e6fb31446c3"),
        ],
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
        [
            A("7e7c5a70a5a76d48aac921c9bae038d6977ad420038b3101876bbc287896f76d"),
            A("199481f70fea137d6390efa4e632caced7010ad7efe43426b81eea16b8dfd278"),
        ],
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
        [A("ca4ed4e8440390e92bc0cf9b29630b54287492e0fa57de7ddfb94ba5da915dfc")],
        [Q("7d0fe8e0", 63, 96, "80678f12f29d2b782b208eeacf881d9401781b4621507d9e27d57b57dee179c0")],
        "government_procurement",
    ),
    Spec(
        "rnd-platform-purpose",
        "省级财政为什么要设立规上工业企业研发平台建设专项资金？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.PARAPHRASE],
        [
            A("f6010ef28ae6eafbea49b9a9b0c0ef8297c0f732fd660a2332ae03a2ee6c4260"),
            A("edc7f33766c22e3f686048989b6ed0592781dec54342385d76e41ae7f620da08"),
        ],
        [Q("6f778a09", 0, 35, "dea1ad44141cab0db2cbd9c2dfe913bd144b13fcd6d07127e945353abb89c745")],
        "science_technology",
    ),
    Spec(
        "climate-first",
        "四川省适应气候变化行动方案在全国处于什么位置？",
        QT.FACT_LOOKUP,
        EB.ANSWER,
        [P.EXPLICIT_FACT, P.PARAPHRASE],
        [A("76f674a10d7b09b0a2809b1c52959caa38bd3af21428aa97c5e8754931928083")],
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
        [A("c0fc3ad7689f784f53306e745bb987f6310ae76ad862d713a7893fed5f212df0")],
        [Q("3faf866d", 67, 81, "c0fc3ad7689f784f53306e745bb987f6310ae76ad862d713a7893fed5f212df0")],
        "state_assets",
    ),
    Spec(
        "credit-measures-start",
        "健全中小微企业增信制度的若干措施是从什么时候开始实施的？",
        QT.TEMPORAL,
        EB.ANSWER,
        [P.TEMPORAL],
        [
            A("98e86a1a13c2381e87b8eed3f64534dee29c0c68fd1aeb30b73b69018fa1c162"),
            A("bb27b87ca9f3c9a171991a7e0b9f053584d4a541d2f63baab72a61b31dc772d3"),
        ],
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
            A("584cd0fcf368adccb85c02d970196a7706892b881a51c4098dc5cc8f11c8e285"),
            A("191365b52b1544dd653a47cfa4d0fcebba2ae6ff6073626c3bc117fc0682c7d1"),
            A("26027ccfe31e8f409485faec3184add20b898af2d1a295c6b7f2f52564e9dd66"),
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
        [
            A("12404a0b638172406b8776fd1e1a36bfcd4d3fe200807afca710cf7468db6903"),
            A("22da2e866bfcf01a26be81958220409b37590fc95ace8b903ee7f5a08eb98c97"),
        ],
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
        [
            A("975f35218ed8782e677da0207b26d7a107036f185f58e00dec34d06003e4f24c"),
            A("1b701c6d0ad337efcc87a65fd287939e929731e6634627621e0eefa51181a959"),
        ],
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
        [
            A("3fe191edf675978c248dcc45d3272a7e95d2b0dc3208201c5b7f5a350c901b1f"),
            A("095bcb24d8baa4d67e43a7b58e42fb7c019765b4df487b2f39dde559dfa021ba"),
        ],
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
        [
            A("541d9758ac8d80315fbcd2a46442c3ef74d716d51fd6a93cada6d3e3eb4e6050"),
            A("77b68bb8f96e471c90260196292049d519c243c7bf3b5215b220002de285b4b0"),
        ],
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
        [
            A("bc74702b663e60c560b5f9857e69b49161e4a20511ba3ab5547fbc7aceadbb10"),
            A("1c42df24995ead1bb45c888a758522b5d412d45b962f0262621344705feb203a"),
        ],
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
            A("6c479d47a218fbdf5e5f9b54831401ed81c21d640e69a11b1d2adf5567f90067"),
            A("c04a16085ad57eab6480d48681ea9f718b9259d55c6b7bb3764fbbfc63864055"),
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
        [A("62eca58af5df96001db2a4bc2e53b30c315258dbf8e63ba1007fe9a4e19fc87b")],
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
                A("8e17cf43aca404e9d2af441653b43e64dbe519582471abd77e61bedd6b081ea3"),
                A("f6b2ef0e3c96e9d0355d506520497d2fa771b3a184735bf69db77cedb2287611"),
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
    if isinstance(value, A):
        return WITHHELD_PREFIX + value.sha256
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


def build(
    version: str = "1.1.0", answer_points: dict[str, str] | None = None
) -> tuple[list[BenchmarkItem], dict[str, Any]]:
    """Build the items; without ``answer_points`` the answer points are withheld (public view)."""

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
                expected_answer_points=[
                    point.resolve(answer_points) for point in spec.answer_points
                ],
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
        "1.1.0 (data governance): expected_answer_points are published as "
        "withheld:sha256:<hex> (answer keys taken or adapted from uncleared corpus text); "
        "the full items file, sha256 "
        "ff9f44540d6e7f36049972d41917837196d9a1a8e0847ba4ab126051a991854f, is rebuilt "
        "locally with --answer-points (B6-07).",
    ],
}


def extract_answer_points(
    paths: list[Path], out: Path, *, authorized_local_use: bool
) -> dict[str, str]:
    """Collect the answer-point texts from full item files the owner holds locally.

    Only the pinned full files are accepted (``FULL_ITEMS_SHA256``). Nothing is downloaded
    or read from git here: obtaining a full file is a separate, deliberate step (B6-07).
    """

    require_authorized_local_use(authorized_local_use)
    texts: dict[str, str] = {}
    pinned = set(FULL_ITEMS_SHA256.values())
    for path in paths:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() not in pinned:
            raise SystemExit(f"{path}: not a pinned full candidate items file")
        for line in raw.decode("utf-8").splitlines():
            for point in json.loads(line)["expected_answer_points"]:
                texts[sha256_text(point)] = point
    needed = {
        point.sha256 for spec in corrected_specs("1.1.0")[0] + SPECS for point in spec.answer_points
    }
    missing = needed - set(texts)
    if missing:
        raise SystemExit(f"{len(missing)} answer points are not in the given files")
    texts = {key: texts[key] for key in sorted(needed)}
    if answer_point_digest(texts) != ANSWER_POINTS_SHA256:
        raise SystemExit("recovered answer points do not match ANSWER_POINTS_SHA256")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"answer_points": texts}, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return texts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", default="1.1.0", choices=sorted(CHANGELOG))
    parser.add_argument(
        "--answer-points",
        type=Path,
        help=(
            "local full answer-point texts (needs --authorized-local-use); without it the "
            "public view is built, with every answer point withheld"
        ),
    )
    parser.add_argument(
        "--extract-answer-points",
        type=Path,
        nargs="+",
        metavar="FULL_ITEMS",
        help=(
            "write the answer-point texts to --out from pinned full item files, then stop "
            "(needs --authorized-local-use)"
        ),
    )
    parser.add_argument(
        "--authorized-local-use",
        action="store_true",
        help=(
            "required by every option that reads full answer-point texts (--answer-points, "
            "--extract-answer-points): the operator confirms local use is permitted. It "
            "records that confirmation only and is not a legal clearance to redistribute"
        ),
    )
    args = parser.parse_args(argv)
    # B6-07-R: checked before any full answer-point file is opened, parsed or written.
    if (args.extract_answer_points or args.answer_points) and not args.authorized_local_use:
        option = "--extract-answer-points" if args.extract_answer_points else "--answer-points"
        parser.error(f"{option} needs --authorized-local-use (B6-07-R)")
    if args.extract_answer_points:
        texts = extract_answer_points(
            args.extract_answer_points, Path(args.out), authorized_local_use=True
        )
        print(json.dumps({"answer_points": len(texts), "out": args.out}))
        return 0
    points = (
        load_answer_points(args.answer_points, authorized_local_use=True)
        if args.answer_points
        else None
    )
    items, extra = build(args.version, points)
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
