"""Audit every frozen synthetic scenario, keeping adverse availability counts."""

import json
from collections import Counter
from itertools import product
from math import ceil
from pathlib import Path

MODES = [
    "native",
    "scan",
    "header",
    "aligned",
    "stale",
    "overlay",
    "ghost",
    "transparent",
    "white",
    "empty",
    "empty-image",
    "tiny",
    "courier",
    "colored",
    "clipped",
    "adjacent",
    "superscript",
    "cjk",
    "cjk-white",
    "rotation",
    "annotation",
    "transparent-overlap",
    "outside",
    "faint",
]
FIELDS = ("AMOUNT", "DEADLINE")
TRUSTED = {"native", "cjk"}
CLEAR = {"native", "cjk", "tiny", "courier", "colored", "rotation"}


def score(path, rotation):
    rows = list(map(json.loads, Path(path).read_text().splitlines()))
    assert len(rows) == 164
    labels = {
        (x["kind"], x["mode"], x["page"]): x for x in rows if x["mode"] != "signature"
    }
    assert set(labels) == set(product(FIELDS, MODES, (1, 2, 3)))
    signatures = [x for x in rows if x["mode"] == "signature"]
    assert len(signatures) == 20
    assert Counter(x["rotation"] for x in signatures) == {
        a: 5 for a in (0, 90, 180, 270)
    }
    active = TRUSTED | ({"rotation"} if rotation else set())
    for (kind, mode, n), r in labels.items():
        expected = ["native"] * 3
        if mode not in active:
            expected[n - 1] = "blank" if mode == "empty" else "unread"
        assert expected == r["states"], (mode, n, r)
        assert not r["stale_cited"] and not r["old_in_slot"] and not r["wrong_offset"]
        assert r["new_cited"] == (mode in active)
        assert r["citation_page"] in (1, 2, 3) and r["citation_page"] != n
        if mode in ("ghost", "transparent", "white", "overlay"):
            assert r["pixels"] == labels[kind, "native", n]["pixels"]
            assert r["prior_old"]
        if mode in ("aligned", "stale"):
            assert r["pixels"] == labels[kind, "scan", n]["pixels"]
        if "unread" in expected:
            assert r["status"] == "partial" and r["sibling"] == "excerpt"
            assert r["notice"] == [n] and f"第{n}页未核实" in r["warning"]
            assert not r["ordinary"] and not r["default_cited"]
            assert "不能确认现行结论" in r["warning"] and r["warning"].endswith(
                "TRANSPORT PLAN"
            )
        else:
            assert r["status"] == "complete" and r["sibling"] == "normal"
            assert not r["notice"] and r["warning"] == "TRANSPORT PLAN"
    for r in signatures:
        assert (
            r["baseline"] and r["quoted"] and r["warning"].endswith("补助金额为5万元")
        )
        blocked = bool(r["marks"] or (r["rotation"] and not rotation))
        assert r["ordinary"] != blocked
        if blocked:
            assert r["notice"] == ([1] if r["cover"] else [3])
            assert r["decision"] == "excerpt" and "不能确认现行结论" in r["warning"]
        else:
            assert not r["notice"] and r["decision"] == "normal"
    print(path)
    print(
        "fields",
        len(labels),
        Counter(r["status"] for r in labels.values()),
        "reasons",
        Counter(r["reasons"][n - 1] for (_, _, n), r in labels.items()),
    )
    print(
        "stale slots/quotes",
        sum(r["old_in_slot"] or r["stale_cited"] for r in labels.values()),
        "surface white old",
        sum(r["surface_old"] for r in labels.values() if r["mode"] == "white"),
    )
    clear = [x for x in labels.values() if x["mode"] in CLEAR]
    print(
        "readable layout controls refused",
        sum(not r["new_cited"] for r in clear),
        "/",
        len(clear),
    )
    print("historical controls", Counter(r["decision"] for r in signatures))
    for group in (labels.values(), signatures):
        lat = sorted(r["ms"] for r in group)
        print(
            "ms nearest rank",
            len(lat),
            lat[ceil(0.50 * len(lat)) - 1],
            lat[ceil(0.95 * len(lat)) - 1],
            lat[-1],
        )
    return rows
