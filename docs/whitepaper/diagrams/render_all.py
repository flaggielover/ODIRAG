#!/usr/bin/env python3
"""Render every figure module in diagrams/src to SVG + PNG and write the figure catalog.

    python docs/whitepaper/diagrams/render_all.py [fig01 fig07 ...]

Outputs:
    diagrams/svg/<id>.svg      vector master (text kept as text, Inter / JetBrains Mono)
    diagrams/png/<id>.png      2.5x raster (1900 px wide)
    diagrams/catalog.json      id, number, title, caption, sources, status notes
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import cairosvg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str]) -> int:
    only = set(argv)
    (HERE / "svg").mkdir(exist_ok=True)
    (HERE / "png").mkdir(exist_ok=True)
    catalog = []
    for path in sorted((HERE / "src").glob("fig*.py")):
        mod = load(path)
        meta = dict(mod.META)
        meta["source_file"] = f"diagrams/src/{path.name}"
        catalog.append(meta)
        if only and meta["id"] not in only:
            continue
        d = mod.build()
        d.title = meta["title"]
        svg = d.svg()
        out_svg = HERE / "svg" / f"{meta['id']}.svg"
        out_svg.write_text(svg, encoding="utf-8")
        cairosvg.svg2png(bytestring=svg.encode(), write_to=str(HERE / "png" / f"{meta['id']}.png"),
                         scale=2.5, background_color="white")
        print(f"rendered {meta['id']}: {meta['title']}")
    catalog.sort(key=lambda m: m["number"])
    (HERE / "catalog.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
