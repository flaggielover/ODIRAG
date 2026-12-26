"""A later announcement never supplies a positive value or decides a denial."""

from dataclasses import replace

import pytest

from .test_framed_replacements import (
    _F,
    _FIELDS,
    _GATE,
    _MD,
    _N,
    _NEG,
    _OTHER,
    _PREAMBLE,
    _SHORT,
    _original_only,
)


@pytest.mark.parametrize("field,question,unchanged", _FIELDS)
@pytest.mark.parametrize("separator", ["。", "；", ";"])
@pytest.mark.parametrize("intro", ["", _PREAMBLE])
@pytest.mark.parametrize(
    "close", ["该事项另行通知", "具体安排将另行公布", "相关事宜另行发布", "其他事项另行通知"]
)
def test_only_bound_substitution_can_veto(field, question, unchanged, separator, intro, close):
    body = intro + _SHORT + field + separator + close + "。"
    notice = replace(_N, content=body)
    for pool in ([_F, notice], [notice, _F]):
        _original_only(unchanged, pool)
        for ask in (question, _MD):
            result = _GATE.assess(ask, pool)
            assert not result.sufficient and result.reason == "conflicting_evidence"
            assert not result.supported_chunk_ids


@pytest.mark.parametrize("field,question,unchanged", _FIELDS)
@pytest.mark.parametrize(
    "frame",
    [
        _SHORT + "{}的说法不属实。该事项另行通知",
        _SHORT + "{}。以上说法不属实",
        _SHORT + "{}。本办法另见后续通知",
        _SHORT + "{}。该事项另行通知。有关说法不属实",
        _SHORT + "（试行）{}。该事项另行通知",
        _SHORT + "附件{}。该事项另行通知",
        _OTHER + "{}。该事项另行通知",
        "拟将" + _SHORT + "{}。该事项另行通知",
        "该事项另行通知。" + _SHORT + "{}",
    ],
)
def test_no_grant_from_a_disqualified_clause(field, question, unchanged, frame):
    notice = replace(_N, content=frame.format(field) + "。")
    _original_only(question, [_F, notice])
    _original_only(unchanged, [_F, notice])


@pytest.mark.parametrize("field,question,unchanged", _FIELDS)
def test_subject_and_value_still_required(field, question, unchanged):
    for change in (
        field + _NEG,
        field.replace("3600", "3400").replace("7月31", "7月30"),
        field.replace("每户", "每亩").replace("申请", "培训"),
    ):
        notice = replace(_N, content=_SHORT + change + "。该事项另行通知。")
        _original_only(question, [_F, notice])
        _original_only(unchanged, [_F, notice])
    for prop, value in [("source_id", 8), ("city", "河屿市"), ("attachment_id", 2)]:
        notice = replace(
            _N, content=_SHORT + field + "。该事项另行通知。", metadata={**_N.metadata, prop: value}
        )
        _original_only(question, [_F, notice])
