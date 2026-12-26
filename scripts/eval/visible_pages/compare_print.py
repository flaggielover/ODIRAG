"""Check the *entire* original corpus with the frozen default scorer first."""

import json
import sys
from collections import Counter
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory

from matrix import fields, signatures
from score import CLEAR, score


def emit(output):
    with TemporaryDirectory() as tmp, Path(output).open("x") as file:
        for it in (fields(Path(tmp), canonical=True), signatures(canonical=True)):
            for row in it:
                print(json.dumps(row, ensure_ascii=False), file=file, flush=True)


def compare(original, observed):
    rows = score(original, True)
    trial = list(map(json.loads, Path(observed).read_text().splitlines()))
    changed = Counter()
    repairs = {"courier", "colored"}
    for before, after in zip(rows, trial, strict=True):
        expected = dict(before)
        expected.pop("ms")
        if before["mode"] in repairs:
            n = before["page"]
            assert before["states"][n - 1] == "unread" and before["status"] == "partial"
            assert not before["new_cited"] and not before["prior_old"]
            changed[before["mode"]] += 1
            expected.update(
                states=["native"] * 3,
                reasons=["canonical" if i == n else "matched" for i in (1, 2, 3)],
                status="complete",
                new_cited=True,
                sibling="normal",
                notice=[],
                warning="TRANSPORT PLAN",
                ordinary=[
                    "amount",
                    "deadline",
                    "current",
                    "sum",
                    "cross-page",
                    "negative",
                    "complete",
                ],
                default_cited=True,
            )
        assert {k: v for k, v in after.items() if k != "ms"} == expected, (
            before,
            after,
        )
    assert changed == {"courier": 6, "colored": 6}
    tested = [r for r in trial if r["mode"] != "signature"]
    layout = [r for r in tested if r["mode"] in CLEAR]
    signed = [r for r in trial if r["mode"] == "signature"]
    print("canonical trial", changed)
    print("fields", len(tested), Counter(r["status"] for r in tested))
    print(
        "old value cited or retained",
        sum(r["stale_cited"] or r["old_in_slot"] for r in tested),
    )
    print("readable refused", sum(not r["new_cited"] for r in layout), "/", len(layout))
    print("signatures", Counter(r["decision"] for r in signed))
    for group in (tested, signed):
        values = sorted(r["ms"] for r in group)
        print(
            "ms nearest rank",
            len(group),
            values[ceil(0.5 * len(values)) - 1],
            values[ceil(0.95 * len(values)) - 1],
            values[-1],
        )


if __name__ == "__main__":
    emit(sys.argv[2])
    compare(sys.argv[1], sys.argv[2])
