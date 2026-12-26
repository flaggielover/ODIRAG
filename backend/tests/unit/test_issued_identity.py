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
