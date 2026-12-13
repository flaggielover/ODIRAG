#!/usr/bin/env python3
"""Build the ODIRAG 2.0 technical whitepaper (English) as a PDF.

    python docs/whitepaper/build/build.py            # HTML + PDF
    python docs/whitepaper/build/build.py --html     # HTML only (for quick review)

Inputs
    content/*.md               chapters, in file-name order
    diagrams/catalog.json      figure titles and captions (from diagrams/render_all.py)
    diagrams/svg/*.svg         vector figures
    charts/catalog.json        chart titles, captions and measurement conditions
    charts/svg/*.svg           vector charts
    build/whitepaper.css       print stylesheet

Markdown extensions understood here (each on a line of its own)
    ::fig fig08 [90]           insert a diagram with its number, title and caption
                               (optional display width in percent of the text width)
    ::chart chart05_performance   insert a chart with its caption and conditions
    {LIVE} {OFF} {LIMITED} {PLANNED}   inline status badges

Output
    dist/ODIRAG_2.0_Technical_Whitepaper_EN.html
    dist/ODIRAG_2.0_Technical_Whitepaper_EN.pdf
"""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path

import markdown

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DIST = ROOT / "dist"
NAME = "ODIRAG_2.0_Technical_Whitepaper_EN"

META = {
    "title": "ODIRAG — Enterprise-grade Intelligent RAG Platform",
    "subtitle": "ODIRAG 2.0 Technical Whitepaper",
    "version": "Document 1.0 · baseline master 883016d · December 2026",
}

BADGES = {
    "LIVE": ("live", "On by default"),
    "OFF": ("off", "Off by default"),
    "LIMITED": ("limited", "Not validated in a real environment"),
    "PLANNED": ("planned", "Planned"),
}


def slug(text: str) -> str:
    s = re.sub(r"<[^>]+>", "", text).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "section"


def load_catalog(path: Path) -> dict[str, dict]:
    return {item["id"]: item for item in json.loads(path.read_text(encoding="utf-8"))}


class Assembler:
    def __init__(self) -> None:
        self.figs = load_catalog(ROOT / "diagrams" / "catalog.json")
        self.charts = load_catalog(ROOT / "charts" / "catalog.json")
        self.used_figs: list[str] = []
        self.used_charts: list[str] = []

    def figure(self, fid: str, width: str | None = None) -> str:
        meta = self.figs[fid]
        if fid in self.used_figs:
            raise ValueError(f"{fid} inserted twice")
        self.used_figs.append(fid)
        n = meta["number"]
        return (
            f'<figure class="diagram" id="{fid}">'
            f'<img src="../diagrams/svg/{fid}.svg" alt="{html.escape(meta["title"])}"'
            f'{f" style=\"width: {float(width) * 1.74:.1f}mm\"" if width else ""}/>'
            f'<figcaption><span class="fig-no">Figure {n}</span>'
            f'<span class="fig-title">{html.escape(meta["title"])}</span>'
            f'<span class="fig-cap">{html.escape(meta["caption"])}</span></figcaption>'
            f"</figure>"
        )

    def chart(self, cid: str) -> str:
        meta = self.charts[cid]
        if cid in self.used_charts:
            raise ValueError(f"{cid} inserted twice")
        self.used_charts.append(cid)
        n = len(self.used_charts)
        return (
            f'<figure class="chart" id="{cid}">'
            f'<img src="../charts/svg/{cid}.svg" alt="{html.escape(meta["title"])}"/>'
            f'<figcaption><span class="fig-no">Chart {n}</span>'
            f'<span class="fig-title">{html.escape(meta["title"])}</span>'
            f'<span class="fig-cap">{html.escape(meta["caption"])}</span>'
            f'<span class="fig-cond"><b>Conditions.</b> {html.escape(meta["conditions"])}</span>'
            f"</figcaption></figure>"
        )

    def expand(self, text: str) -> str:
        def block(m: re.Match[str]) -> str:
            kind, ident, width = m.group(1), m.group(2), m.group(3)
            return "\n" + (self.figure(ident, width) if kind == "fig" else self.chart(ident)) + "\n"

        text = re.sub(r"^::(fig|chart)\s+(\S+)(?:\s+(\d+))?\s*$", block, text, flags=re.M)

        def badge(m: re.Match[str]) -> str:
            cls, label = BADGES[m.group(1)]
            return f'<span class="badge badge-{cls}">{label}</span>'

        return re.sub(r"\{(LIVE|OFF|LIMITED|PLANNED)\}", badge, text)


def render_markdown(text: str) -> str:
    return markdown.markdown(text, extensions=["tables", "fenced_code", "attr_list", "md_in_html", "sane_lists"],
                             output_format="html")


def number_headings(body: str) -> tuple[str, list[tuple[int, str, str, str, str]]]:
    """Give chapter/section numbers and ids to h1/h2; collect the table of contents."""
    toc: list[tuple[int, str, str, str, str]] = []
    chap = 0
    sec = 0
    used: set[str] = set()

    def repl(m: re.Match[str]) -> str:
        nonlocal chap, sec
        level, attrs, inner = int(m.group(1)), m.group(2) or "", m.group(3)
        unnumbered = "unnumbered" in attrs
        if level == 1:
            if not unnumbered:
                chap += 1
                sec = 0
            num = "" if unnumbered else f"{chap}"
        else:
            if not unnumbered:
                sec += 1
            num = "" if unnumbered else f"{chap}.{sec}"
        hid = slug(re.sub(r'<span class="badge[^"]*">[^<]*</span>', "", inner))
        base = hid
        k = 2
        while hid in used:
            hid = f"{base}-{k}"
            k += 1
        used.add(hid)
        label = re.sub(r'<span class="badge[^"]*">[^<]*</span>', "", inner)
        label = re.sub(r"<[^>]+>", "", label).strip()
        badges = "".join(re.findall(r'<span class="badge[^"]*">[^<]*</span>', inner))
        toc.append((level, num, label, hid, badges))
        cls = re.search(r'class="([^"]*)"', attrs)
        cls_attr = f' class="{cls.group(1)}"' if cls else ""
        numspan = f'<span class="h-num">{num}</span>' if num else ""
        full = f"{num} {label}".strip()
        return (f'<h{level} id="{hid}"{cls_attr} data-label="{html.escape(full)}" '
                f'data-title="{html.escape(label)}">{numspan}{inner}</h{level}>')

    body = re.sub(r"<h([12])((?:\s[^>]*)?)>(.*?)</h\1>", repl, body, flags=re.S)
    return body, toc


def cover() -> str:
    return f"""
<section class="cover">
  <div class="cover-mark">ODIRAG</div>
  <div class="cover-rule"></div>
  <h1 class="cover-title">Enterprise-grade<br/>Intelligent RAG Platform</h1>
  <p class="cover-sub">{META['subtitle']}</p>
  <p class="cover-lede">Architecture, retrieval engineering, evidence-bound answers, policy
  intelligence, security, data governance and automated quality assurance of ODIRAG 2.0.</p>
  <dl class="cover-meta">
    <dt>Baseline</dt><dd>master <code>883016d</code> (merge of pull request #9, 2026-12-12)</dd>
    <dt>Scope</dt><dd>What is built, what is switched on by default, and what is not yet validated</dd>
    <dt>Status</dt><dd>ODIRAG 2.0 has passed CI. It has not been released or deployed.</dd>
  </dl>
  <div class="cover-foot">{META['version']}</div>
</section>
"""


def toc_html(toc: list[tuple[int, str, str, str, str]]) -> str:
    rows = []
    for level, num, text, hid, badges in toc:
        if level > 2:
            continue
        cls = "toc-1" if level == 1 else "toc-2"
        rows.append(
            f'<li class="{cls}"><a href="#{hid}"><span class="toc-num">{num}</span>'
            f'<span class="toc-text">{html.escape(text)}</span></a></li>'
        )
    return ('<section class="toc"><h1 class="toc-head unnumbered-head">Contents</h1>'
            f'<ul>{"".join(rows)}</ul></section>')


def build(html_only: bool) -> Path:
    asm = Assembler()
    parts = []
    for md in sorted((ROOT / "content").glob("*.md")):
        text = asm.expand(md.read_text(encoding="utf-8"))
        parts.append(f'<div class="chapter" data-src="{md.name}">{render_markdown(text)}</div>')
    body, toc = number_headings("\n".join(parts))
    missing = sorted(set(asm.figs) - set(asm.used_figs))
    if missing:
        raise SystemExit(f"figures not placed in the text: {missing}")
    order = [asm.figs[f]["number"] for f in asm.used_figs]
    if order != sorted(order):
        raise SystemExit(f"figures appear out of numeric order: {order}")
    css = (HERE / "whitepaper.css").read_text(encoding="utf-8")
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/>
<title>{META['title']}</title>
<meta name="author" content="ODIRAG project"/>
<meta name="description" content="{META['subtitle']}"/>
<meta name="keywords" content="RAG, retrieval-augmented generation, FastAPI, Qdrant, evidence, policy"/>
<style>{css}</style></head>
<body>{cover()}{toc_html(toc)}<main>{body}</main></body></html>"""
    DIST.mkdir(exist_ok=True)
    out_html = DIST / f"{NAME}.html"
    out_html.write_text(doc, encoding="utf-8")
    if html_only:
        return out_html
    from weasyprint import HTML  # imported late: HTML-only builds do not need it

    out_pdf = DIST / f"{NAME}.pdf"
    HTML(filename=str(out_html), base_url=str(DIST)).write_pdf(
        str(out_pdf), pdf_variant=None, uncompressed_pdf=False, custom_metadata=True)
    return out_pdf


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", action="store_true", help="write HTML only")
    args = ap.parse_args()
    print(build(args.html))


if __name__ == "__main__":
    main()
