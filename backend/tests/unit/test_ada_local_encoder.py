"""Exercise real MaxSim feature selection without weights or a native runtime."""

import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest


def _encoder(monkeypatch, rows, hidden):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts/eval"))
    cls = importlib.import_module("ada_maxsim").LocalEncoder
    encoder = object.__new__(cls)
    encoder.tokenizer = Mock()
    encoder.tokenizer.encode_batch.return_value = rows
    encoder.session = Mock()
    encoder.session.get_inputs.return_value = [
        SimpleNamespace(name=name) for name in ("input_ids", "attention_mask", "token_type_ids")
    ]
    encoder.session.run.return_value = [hidden]
    return encoder


def _row(ids, attention, special):
    return SimpleNamespace(
        ids=ids,
        attention_mask=attention,
        special_tokens_mask=special,
        type_ids=[0] * len(ids),
    )


def test_cls_is_for_recall_and_only_attended_ordinary_tokens_reach_maxsim(monkeypatch):
    rows = [
        _row([101, 7, 8, 9, 102], [1, 1, 1, 1, 1], [1, 0, 0, 0, 1]),
        # A masked position unmarked as special exercises the attention check independently.
        _row([101, 8, 102, 0, 0], [1, 1, 1, 0, 0], [1, 0, 1, 1, 0]),
    ]
    # Unique directions make mask, order, padding, normalization and row mixups visible.
    basis = np.eye(10, 512, dtype=np.float32)
    hidden = (basis * 3).reshape(2, 5, 512)
    encoder = _encoder(monkeypatch, rows, hidden)
    vectors, features = encoder.encode(["补助款", "助"])
    encoder.tokenizer.encode_batch.assert_called_once_with(["补助款", "助"])
    inputs = encoder.session.run.call_args.args[1]
    np.testing.assert_array_equal(inputs["attention_mask"], [row.attention_mask for row in rows])
    np.testing.assert_array_equal(vectors, basis[[0, 5]])
    assert len(features) == 2
    np.testing.assert_array_equal(features[0], basis[[1, 2, 3]])
    np.testing.assert_array_equal(features[1], basis[[6]])


def test_special_only_input_cannot_create_a_scored_document(monkeypatch):
    rows = [_row([101, 102], [1, 1], [1, 1])]
    encoder = _encoder(monkeypatch, rows, np.ones((1, 2, 512), dtype=np.float32))
    with pytest.raises(ValueError, match="empty or invalid token"):
        encoder.encode([""])
