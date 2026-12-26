"""Only a complete heading annotation can contradict the record's own number."""

import pytest

from app.policy_intelligence.issued_identity import conflicting_heading_number

NAME = "兰溪市育苗大棚改造补贴办法"
OWN = "兰农规〔2022〕8号"
OTHER = "河农规〔2022〕8号"


@pytest.mark.parametrize(
    "heading",
    [
        f"《{NAME}》（{OTHER}）",
        f"{NAME} ({OTHER})",
        f"{OTHER} 《{NAME}》",
        f"《{NAME}》 （河农规【２０２２】８号）",
        f"{NAME}（兰农规〔2021〕8号）",
        f"{NAME}（兰农规〔2022〕18号）",
    ],
)
def test_number_ownership_requires_the_full_identifier(heading):
    assert conflicting_heading_number(heading, OWN)


@pytest.mark.parametrize(
    "heading",
    [
        NAME,
        f"《{NAME}》（{OWN}）",
        f"兰农规【２０２２】８号 《{NAME}》",
        f"{NAME} (兰农规[2022]8号)",
        f"《{NAME}》（{OTHER})",
        f"《{NAME}》（河农规〔2022〕8 9号）",
        f"《{NAME}》（{OTHER}）实施细则",
        f"关于修改《{NAME}》（{OTHER}）的决定",
        f"《关于修订育苗大棚改造补贴办法的通知》（{OTHER}）",
        f"关于{NAME}（{OTHER}）",
        f"更正{NAME}（{OTHER}）",
        f"依据《{NAME}》（{OTHER}）",
        f"《{NAME}》和《补充办法》（{OTHER}）",
        f"《{NAME}》（{OTHER}、{OWN}）",
        f"{OTHER} 《{NAME}》（{OWN}）",
        f"抄送：{OTHER} 《{NAME}》",
    ],
)
def test_cited_or_ambiguous_number_does_not_establish_a_contradiction(heading):
    assert not conflicting_heading_number(heading, OWN)


@pytest.mark.parametrize("metadata", [None, "", 42, {"document_number": OWN}])
def test_missing_metadata_is_not_a_pair_of_conflicting_numbers(metadata):
    assert not conflicting_heading_number(f"《{NAME}》（{OTHER}）", metadata)


@pytest.mark.parametrize(
    "catalogue",
    [
        "兰农规〔2022〕08号",
        "兰农规〔2022〕第8号",
        "兰农规〔2022〕第００８号",
        OWN + "、兰财规〔2022〕3号",
        "兰财规〔2022〕3号；" + OWN,
        "文号：" + OWN,
        OWN + "文",
        "发文字号：兰农规【２０２２】 第 08 号 文",
        "兰溪市农业农村局〔2022〕8号",
        "来源不详",
        "〔2022〕8号",
        "河农规〔2022〕8号、待查",
        "河农规〔2022〕8 9号",
    ],
)
def test_no_veto_for_unresolved_or_equivalent_catalogue_values(catalogue):
    assert not conflicting_heading_number(f"{NAME}（{OWN}）", catalogue)


@pytest.mark.parametrize(
    "heading,catalogue",
    [
        ("政府令第12号", "兰溪市人民政府令第12号"),
        ("兰农规〔2022〕第008号", OWN),
        (OWN, "兰溪市兰农规〔2022〕8号"),
        ("农业农村局〔2022〕8号", "兰溪市农业农村局〔2022〕8号"),
    ],
)
def test_veto_does_not_assume_distinct_issuers_from_a_long_form(heading, catalogue):
    assert not conflicting_heading_number(f"{NAME}（{heading}）", catalogue)


@pytest.mark.parametrize(
    "heading,catalogue",
    [
        (f"关于印发《{NAME}》的通知（{OTHER}）", OWN),
        (f"兰溪市人民政府关于印发《{NAME}》的通知（{OTHER}）", OWN),
        (f"《{NAME}》（河农规〔2022〕第008号）", OWN),
        (f"《{NAME}》（{OTHER}）", f"{OWN}、兰财规〔2022〕3号"),
        (f"《{NAME}》（{OTHER}）", "文号：" + OWN + "文"),
        (f"《{NAME}》（兰农规〔2023〕08号）", OWN),
        (f"《{NAME}》（兰农规〔2022〕第80号）", OWN),
    ],
)
def test_veto_needs_a_contradiction_with_every_known_number(heading, catalogue):
    assert conflicting_heading_number(heading, catalogue)


def test_issuer_veto_cannot_create_an_exact_match_for_different_raw_serials():
    from app.policy_intelligence.identity import same_document_number

    assert not same_document_number(OWN, "兰农规〔2022〕08号")
    assert not same_document_number(OWN, "兰农规〔2022〕第8号")
