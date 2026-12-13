"""Tiny SVG diagram toolkit for the ODIRAG whitepaper.

Design goals: every figure shares one visual language (type scale, colours, stroke widths,
corner radii, arrowheads, icons); text is measured with the real font so a label that does not
fit its box raises an error instead of overflowing; arrows are orthogonal and routed between
named box anchors.

A figure is a Python module in ``diagrams/src`` exposing ``META`` (id, title, caption, sources)
and ``build() -> Diagram``. ``diagrams/render_all.py`` turns every module into SVG and PNG.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

# ---------------------------------------------------------------------------------------------
# Design tokens (kept in sync with build/whitepaper.css)
# ---------------------------------------------------------------------------------------------
W = 760  # canonical canvas width; figures are placed at the full text width (170 mm)

INK = "#0B1220"
INK_2 = "#344054"
MUTED = "#667085"
FAINT = "#98A2B3"
LINE = "#D0D5DD"
HAIR = "#E4E7EC"
CANVAS = "#FFFFFF"
TINT = "#F7F8FA"
ACCENT = "#2563EB"
ACCENT_D = "#1D4ED8"
ACCENT_T = "#EEF4FF"

STATUS = {
    "live": {"stroke": "#12B76A", "fill": "#ECFDF3", "text": "#067647", "label": "Live, default path"},
    "off": {"stroke": "#DC6803", "fill": "#FFFAEB", "text": "#B54708", "label": "Implemented, off by default"},
    "limited": {"stroke": "#7A5AF8", "fill": "#F4F3FF", "text": "#5925DC", "label": "Accepted, not validated in a real environment"},
    "planned": {"stroke": "#98A2B3", "fill": "#F9FAFB", "text": "#667085", "label": "Planned, not implemented"},
}

FONT_DIR = Path("/usr/share/fonts/opentype/inter")
FONT_FILES = {
    400: FONT_DIR / "Inter-Regular.otf",
    500: FONT_DIR / "Inter-Medium.otf",
    600: FONT_DIR / "Inter-SemiBold.otf",
    700: FONT_DIR / "Inter-Bold.otf",
}
MONO_FILE = Path.home() / ".local/share/fonts/JetBrainsMono-Regular.ttf"

FONT_STACK = "Inter, 'Helvetica Neue', Arial, sans-serif"
MONO_STACK = "'JetBrains Mono', 'DejaVu Sans Mono', monospace"

LABEL = 12.5  # box title
SUB = 10.5  # box secondary line
SMALL = 9.5  # group captions, arrow labels
PAD_X = 10
LINE_GAP = 1.28


@lru_cache(maxsize=64)
def _font(size: float, weight: int, mono: bool) -> ImageFont.FreeTypeFont:
    path = MONO_FILE if mono else FONT_FILES[weight]
    # measure at 10x for sub-pixel precision
    return ImageFont.truetype(str(path), int(round(size * 10)))


def text_width(s: str, size: float, weight: int = 400, mono: bool = False,
               spacing: float = 0.0) -> float:
    return _font(size, weight, mono).getlength(s) / 10 + spacing * max(len(s) - 1, 0)


def wrap(s: str, size: float, width: float, weight: int = 400, mono: bool = False) -> list[str]:
    """Greedy word wrap. Explicit '\n' forces a break."""
    lines: list[str] = []
    for para in s.split("\n"):
        words = para.split(" ")
        cur = ""
        for w in words:
            cand = w if not cur else f"{cur} {w}"
            if text_width(cand, size, weight, mono) <= width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    for ln in lines:
        if text_width(ln, size, weight, mono) > width + 0.5:
            raise ValueError(f"word too long for width {width:.0f}: {ln!r}")
    return lines


def esc(s: str) -> str:
    return html.escape(s, quote=True)


# ---------------------------------------------------------------------------------------------
# Icons: 16x16 line icons, 1.4 stroke, drawn in the current colour
# ---------------------------------------------------------------------------------------------
ICONS = {
    "db": '<ellipse cx="8" cy="3.6" rx="5.6" ry="2.1"/><path d="M2.4 3.6v8.8c0 1.2 2.5 2.1 5.6 2.1s5.6-.9 5.6-2.1V3.6"/><path d="M2.4 8c0 1.2 2.5 2.1 5.6 2.1s5.6-.9 5.6-2.1"/>',
    "doc": '<path d="M4 1.8h5.2L12.6 5v9.2H4z"/><path d="M9 1.8V5h3.6"/><path d="M6 8h4.6M6 10.6h4.6"/>',
    "user": '<circle cx="8" cy="5.2" r="2.8"/><path d="M2.6 14.2c.6-2.8 2.8-4.3 5.4-4.3s4.8 1.5 5.4 4.3"/>',
    "shield": '<path d="M8 1.6l5.4 2v4.1c0 3.3-2.3 5.6-5.4 6.7-3.1-1.1-5.4-3.4-5.4-6.7V3.6z"/><path d="M5.6 8l1.7 1.7 3.2-3.3"/>',
    "clock": '<circle cx="8" cy="8" r="6.2"/><path d="M8 4.4V8l2.6 1.6"/>',
    "cpu": '<rect x="3.4" y="3.4" width="9.2" height="9.2" rx="1.6"/><rect x="6" y="6" width="4" height="4" rx=".6"/><path d="M6 1.4v2M10 1.4v2M6 12.6v2M10 12.6v2M1.4 6h2M1.4 10h2M12.6 6h2M12.6 10h2"/>',
    "queue": '<rect x="1.8" y="3" width="12.4" height="3" rx="1"/><rect x="1.8" y="7.2" width="12.4" height="3" rx="1"/><path d="M1.8 12.8h8"/>',
    "globe": '<circle cx="8" cy="8" r="6.2"/><path d="M1.8 8h12.4M8 1.8c1.8 1.9 2.6 4 2.6 6.2S9.8 12.3 8 14.2C6.2 12.3 5.4 10.2 5.4 8S6.2 3.7 8 1.8z"/>',
    "check": '<circle cx="8" cy="8" r="6.2"/><path d="M5.2 8.2l1.9 1.9 3.8-4"/>',
    "search": '<circle cx="7" cy="7" r="4.6"/><path d="M10.4 10.4l3.8 3.8"/>',
    "layers": '<path d="M8 1.8l6.2 3.2L8 8.2 1.8 5z"/><path d="M1.8 8.2L8 11.4l6.2-3.2"/><path d="M1.8 11.2L8 14.4l6.2-3.2"/>',
    "chart": '<path d="M2 14h12"/><path d="M4 11.6V8M7.2 11.6V4.4M10.4 11.6V6.6M13.2 11.6V9.6"/>',
    "lock": '<rect x="3" y="7" width="10" height="7.2" rx="1.4"/><path d="M5.2 7V5.2a2.8 2.8 0 015.6 0V7"/>',
    "spark": '<path d="M8 1.8l1.5 4.7L14.2 8l-4.7 1.5L8 14.2 6.5 9.5 1.8 8l4.7-1.5z"/>',
    "box": '<path d="M8 1.6l6 3v6.8l-6 3-6-3V4.6z"/><path d="M2 4.6l6 3 6-3M8 7.6v6.8"/>',
    "branch": '<circle cx="4.4" cy="3.6" r="1.8"/><circle cx="4.4" cy="12.4" r="1.8"/><circle cx="11.6" cy="6" r="1.8"/><path d="M4.4 5.4v5.2M11.6 7.8c0 2.4-3.2 2.4-7.2 2.8"/>',
    "alert": '<path d="M8 2l6.4 11.4H1.6z"/><path d="M8 6.6v3.2M8 11.6v.2"/>',
    "flask": '<path d="M6 1.8h4M6.6 1.8v4.4L2.6 13a1 1 0 00.9 1.4h9a1 1 0 00.9-1.4L9.4 6.2V1.8"/><path d="M4.4 10h7.2"/>',
    "key": '<circle cx="5" cy="8" r="3"/><path d="M8 8h6.4M12 8v2.4M14.2 8v1.6"/>',
    "eye": '<path d="M1.4 8S3.8 3.4 8 3.4 14.6 8 14.6 8 12.2 12.6 8 12.6 1.4 8 1.4 8z"/><circle cx="8" cy="8" r="2.2"/>',
    "refresh": '<path d="M13.4 6.4A5.6 5.6 0 003 5.2M2.6 9.6A5.6 5.6 0 0013 10.8"/><path d="M3 2.4v2.8h2.8M13 13.6v-2.8h-2.8"/>',
    "filter": '<path d="M2 2.6h12L9.4 8.4v4.8l-2.8 1.2v-6z"/>',
    "scale": '<path d="M8 2v12M4.6 14h6.8M2.4 4.4h11.2"/><path d="M4.4 4.4L2.2 9.2h4.4zM11.6 4.4L9.4 9.2h4.4z"/>',
    "calendar": '<rect x="2" y="3" width="12" height="11" rx="1.6"/><path d="M2 6.6h12M5.4 1.6v2.8M10.6 1.6v2.8"/>',
    "tag": '<path d="M1.8 8.4V2.2h6.2l6.2 6.2-6.2 6.2z"/><circle cx="5" cy="5.2" r="1"/>',
}


def icon(name: str, x: float, y: float, size: float = 14, color: str = INK_2) -> str:
    s = size / 16
    return (
        f'<g transform="translate({x:.1f},{y:.1f}) scale({s:.4f})" fill="none" stroke="{color}" '
        f'stroke-width="{1.3 / s:.2f}" stroke-linecap="round" stroke-linejoin="round">'
        f'{ICONS[name]}</g>'
    )


# ---------------------------------------------------------------------------------------------
# Elements
# ---------------------------------------------------------------------------------------------
@dataclass
class Box:
    id: str
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    def anchor(self, side: str, frac: float = 0.5) -> tuple[float, float]:
        if side == "l":
            return self.x, self.y + self.h * frac
        if side == "r":
            return self.x + self.w, self.y + self.h * frac
        if side == "t":
            return self.x + self.w * frac, self.y
        if side == "b":
            return self.x + self.w * frac, self.y + self.h
        raise ValueError(side)


@dataclass
class Diagram:
    height: float
    width: float = W
    parts: list[str] = field(default_factory=list)
    defs: list[str] = field(default_factory=list)
    boxes: dict[str, Box] = field(default_factory=dict)
    title: str = ""
    _labels: list[str] = field(default_factory=list)

    # ---- primitives -------------------------------------------------------------------------
    def raw(self, svg: str) -> None:
        self.parts.append(svg)

    def text(self, x: float, y: float, s: str, size: float = SUB, weight: int = 400,
             color: str = INK_2, anchor: str = "start", mono: bool = False,
             spacing: float = 0.0, italic: bool = False) -> None:
        fam = MONO_STACK if mono else FONT_STACK
        ls = f' letter-spacing="{spacing}"' if spacing else ""
        st = ' font-style="italic"' if italic else ""
        self.parts.append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}" font-size="{size}" '
            f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}"{ls}{st}>{esc(s)}</text>'
        )

    def lines(self, x: float, y: float, rows: list[str], size: float = SUB, weight: int = 400,
              color: str = INK_2, anchor: str = "start", mono: bool = False,
              gap: float = LINE_GAP) -> float:
        for i, r in enumerate(rows):
            self.text(x, y + i * size * gap, r, size, weight, color, anchor, mono)
        return y + (len(rows) - 1) * size * gap

    def rect(self, x: float, y: float, w: float, h: float, fill: str = CANVAS,
             stroke: str = LINE, sw: float = 1.0, r: float = 8, dash: str | None = None) -> None:
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>'
        )

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = HAIR,
             sw: float = 1.0, dash: str | None = None) -> None:
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" '
            f'stroke-width="{sw}"{d}/>'
        )

    # ---- composite --------------------------------------------------------------------------
    def group(self, x: float, y: float, w: float, h: float, label: str = "",
              tint: bool = True, ic: str | None = None, label_color: str = MUTED,
              stroke: str = HAIR, dash: str | None = None, at: int | None = None) -> None:
        """Draw a tinted group frame. ``at`` inserts it beneath parts drawn after that index."""
        tail = self.parts[at:] if at is not None else []
        if at is not None:
            del self.parts[at:]
        self.rect(x, y, w, h, fill=TINT if tint else CANVAS, stroke=stroke, r=12, dash=dash)
        if label:
            tx = x + 14
            if ic:
                self.raw(icon(ic, x + 12, y + 9, 12, label_color))
                tx = x + 30
            self.text(tx, y + 19.5, label.upper(), SMALL, 600, label_color, spacing=0.7)
        self.parts.extend(tail)

    @staticmethod
    def measure(w: float, label: str = "", sub: str = "", ic: str | None = None,
                align: str = "center", mono_sub: bool = False) -> float:
        """Height a box of width w needs for this text (with comfortable padding)."""
        inner = w - 2 * PAD_X - (20 if ic and align == "left" else 0)
        n_l = len(wrap(label, LABEL, inner, 600)) if label else 0
        n_s = len(wrap(sub, SUB, inner, 400, mono_sub)) if sub else 0
        h = n_l * LABEL * LINE_GAP + ((n_s * SUB * LINE_GAP + 2) if n_s else 0)
        return max(36.0, h + 18 + (18 if ic and align == "center" else 0))

    def row_height(self, w: float, items: list[tuple[str, str]], **kw) -> float:
        return max(self.measure(w, lab, sub, **kw) for lab, sub in items)

    def box(self, id: str, x: float, y: float, w: float, h: float | None = None,
            label: str = "", sub: str = "", kind: str = "default", ic: str | None = None,
            mono_sub: bool = False, align: str = "center", tag: str | None = None) -> Box:
        """kind: default | core | store | ext | muted | live | off | limited | planned."""
        stroke, fill, tcol, scol, sw, dash = LINE, CANVAS, INK, MUTED, 1.0, None
        if kind == "core":
            stroke, fill, tcol, scol, sw = ACCENT, ACCENT_T, ACCENT_D, "#3B5BA9", 1.3
        elif kind == "store":
            stroke, fill = "#98A2B3", "#F2F4F7"
        elif kind == "ext":
            stroke, dash = "#98A2B3", "2 2.5"
        elif kind == "muted":
            stroke, fill, tcol = HAIR, TINT, INK_2
        elif kind in STATUS:
            st = STATUS[kind]
            stroke, fill, tcol, scol = st["stroke"], st["fill"], st["text"], st["text"]
            sw = 1.2
            if kind in ("off", "limited", "planned"):
                dash = "4.5 3"
        inner = w - 2 * PAD_X - (20 if ic and align == "left" else 0)
        lab_lines = wrap(label, LABEL, inner, 600) if label else []
        sub_lines = wrap(sub, SUB, inner, 400, mono_sub) if sub else []
        content_h = len(lab_lines) * LABEL * LINE_GAP + (
            (len(sub_lines) * SUB * LINE_GAP + 2) if sub_lines else 0)
        top_pad = 18 if ic and align == "center" else 0
        if h is None:
            h = max(36.0, content_h + 18 + top_pad)
        if content_h + top_pad > h - 6:
            raise ValueError(f"box {id!r}: text needs {content_h + top_pad:.0f}px, box is {h:.0f}px")
        self.rect(x, y, w, h, fill=fill, stroke=stroke, sw=sw, dash=dash, r=8)
        if kind == "store":
            self.rect(x, y + 6, 3, h - 12, fill="#98A2B3", stroke="none", r=1.5)
        if align == "center":
            ty = y + (h - content_h + top_pad) / 2 + LABEL * 0.78
            if ic:
                self.raw(icon(ic, x + w / 2 - 7, ty - LABEL * 0.78 - 18, 14, tcol))
            tx, anc = x + w / 2, "middle"
        else:
            ty = y + (h - content_h) / 2 + LABEL * 0.78
            tx, anc = x + PAD_X + (20 if ic else 0), "start"
            if ic:
                self.raw(icon(ic, x + PAD_X, ty - LABEL * 0.78 + 0.5, 14, tcol))
        end = self.lines(tx, ty, lab_lines, LABEL, 600, tcol, anc) if lab_lines else ty - LABEL * LINE_GAP
        if sub_lines:
            self.lines(tx, end + SUB * LINE_GAP + 3, sub_lines, SUB, 400, scol, anc, mono_sub)
        if tag:
            tw = text_width(tag, 9.4, 600) + 10
            self.rect(x + w - tw - 6, y - 12, tw, 15, fill=CANVAS, stroke=stroke, r=7.5, sw=1)
            self.text(x + w - tw / 2 - 6, y - 1.1, tag, 9.4, 600, tcol, "middle")
        b = Box(id, x, y, w, h)
        self.boxes[id] = b
        return b

    def pill(self, x: float, y: float, s: str, kind: str = "default", anchor: str = "start",
             size: float = 9.0) -> float:
        tw = text_width(s, size, 600) + 14
        if anchor == "middle":
            x -= tw / 2
        stroke, fill, tcol = LINE, CANVAS, INK_2
        if kind in STATUS:
            stroke, fill, tcol = STATUS[kind]["stroke"], STATUS[kind]["fill"], STATUS[kind]["text"]
        elif kind == "accent":
            stroke, fill, tcol = ACCENT, ACCENT_T, ACCENT_D
        self.rect(x, y, tw, 17, fill=fill, stroke=stroke, r=8.5)
        self.text(x + tw / 2, y + 11.8, s, size, 600, tcol, "middle")
        return tw

    def chips(self, x: float, y: float, width: float, items: list[str], kind: str = "default",
              mono: bool = True, size: float = 10.0, gap: float = 6, h: float = 22) -> float:
        """Lay out small labelled chips left-to-right, wrapping. Returns the y below the last row."""
        cx, cy = x, y
        for it in items:
            k = kind
            if isinstance(it, tuple):
                it, k = it
            tw = text_width(it, size, 500, mono) + 16
            if cx + tw > x + width + 0.1:
                cx, cy = x, cy + h + gap
            stroke, fill, tcol, dash = LINE, CANVAS, INK_2, None
            if k == "core":
                stroke, fill, tcol = ACCENT, ACCENT_T, ACCENT_D
            elif k in STATUS:
                st = STATUS[k]
                stroke, fill, tcol = st["stroke"], st["fill"], st["text"]
                dash = None if k == "live" else "3.5 2.5"
            self.rect(cx, cy, tw, h, fill=fill, stroke=stroke, r=6, dash=dash)
            fam = MONO_STACK if mono else FONT_STACK
            self.parts.append(
                f'<text x="{cx + tw / 2:.1f}" y="{cy + h / 2 + size * 0.36:.1f}" font-family="{fam}" '
                f'font-size="{size}" font-weight="500" fill="{tcol}" text-anchor="middle">'
                f'{esc(it)}</text>'
            )
            cx += tw + gap
        return cy + h

    # ---- arrows -----------------------------------------------------------------------------
    def _marker(self, color: str) -> str:
        mid = "ah" + color.strip("#")
        if not any(mid in d for d in self.defs):
            self.defs.append(
                f'<marker id="{mid}" viewBox="0 0 10 10" refX="8.6" refY="5" markerWidth="7.5" '
                f'markerHeight="7.5" orient="auto-start-reverse"><path d="M1 1.2L9 5 1 8.8z" '
                f'fill="{color}"/></marker>'
            )
        return mid

    def path(self, pts: list[tuple[float, float]], color: str = INK_2, sw: float = 1.25,
             dash: str | None = None, head: bool = True, tail: bool = False,
             label: str | None = None, label_at: float | tuple[float, float] = 0.5,
             label_color: str | None = None, radius: float = 7) -> None:
        # rounded orthogonal polyline
        d = f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"
        for i in range(1, len(pts) - 1):
            (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
            l1 = max(abs(x1 - x0), abs(y1 - y0))
            l2 = max(abs(x2 - x1), abs(y2 - y1))
            r = min(radius, l1 / 2, l2 / 2)
            ax = x1 - (r if x1 > x0 else -r if x1 < x0 else 0)
            ay = y1 - (r if y1 > y0 else -r if y1 < y0 else 0)
            bx = x1 + (r if x2 > x1 else -r if x2 < x1 else 0)
            by = y1 + (r if y2 > y1 else -r if y2 < y1 else 0)
            d += f" L{ax:.1f} {ay:.1f} Q{x1:.1f} {y1:.1f} {bx:.1f} {by:.1f}"
        d += f" L{pts[-1][0]:.1f} {pts[-1][1]:.1f}"
        mid = self._marker(color)
        me = f' marker-end="url(#{mid})"' if head else ""
        ms = f' marker-start="url(#{mid})"' if tail else ""
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw}" '
            f'stroke-linejoin="round"{da}{me}{ms}/>'
        )
        if label:
            if isinstance(label_at, tuple):
                lx, ly = label_at
            else:
                lx, ly = _point_along(pts, label_at)
            self.label(lx, ly, label, label_color or color)

    def label(self, x: float, y: float, s: str, color: str = MUTED, size: float = SMALL) -> None:
        rows = s.split("\n")
        tw = max(text_width(r, size, 500) for r in rows) + 8
        th = len(rows) * size * 1.25 + 4
        self._labels.append(
            f'<rect x="{x - tw / 2:.1f}" y="{y - th / 2:.1f}" width="{tw:.1f}" height="{th:.1f}" '
            f'rx="3" fill="#FFFFFF" fill-opacity="0.96"/>'
        )
        for i, r in enumerate(rows):
            self._labels.append(
                f'<text x="{x:.1f}" y="{y - th / 2 + 2 + size * 0.95 + i * size * 1.25:.1f}" '
                f'font-family="{FONT_STACK}" font-size="{size}" font-weight="500" fill="{color}" '
                f'text-anchor="middle">{esc(r)}</text>'
            )

    def connect(self, a: str, sa: str, b: str, sb: str, fa: float = 0.5, fb: float = 0.5,
                via: list[tuple[float, float]] | None = None, mid: float = 0.5,
                **kw) -> None:
        """Orthogonal connector from side `sa` of box a to side `sb` of box b."""
        A, B = self.boxes[a], self.boxes[b]
        p0, p3 = A.anchor(sa, fa), B.anchor(sb, fb)
        pts = [p0]
        if via:
            pts += via
        elif sa in "lr" and sb in "lr":
            if abs(p0[1] - p3[1]) > 0.5:
                mx = p0[0] + (p3[0] - p0[0]) * mid
                pts += [(mx, p0[1]), (mx, p3[1])]
        elif sa in "tb" and sb in "tb":
            if abs(p0[0] - p3[0]) > 0.5:
                my = p0[1] + (p3[1] - p0[1]) * mid
                pts += [(p0[0], my), (p3[0], my)]
        elif sa in "lr" and sb in "tb":
            pts.append((p3[0], p0[1]))
        elif sa in "tb" and sb in "lr":
            pts.append((p0[0], p3[1]))
        pts.append(p3)
        self.path(pts, **kw)

    # ---- legend -----------------------------------------------------------------------------
    def legend(self, x: float, y: float, items: list[tuple[str, str]], gap: float = 18) -> float:
        """items: (kind, text). kind in STATUS, 'core', 'solid', 'dashed', 'store', 'ext'."""
        cx = x
        for kind, txt in items:
            if kind in ("solid", "dashed", "dotted"):
                dash = None if kind == "solid" else ("4.5 3" if kind == "dashed" else "1.5 2.5")
                self.path([(cx, y + 5), (cx + 22, y + 5)], dash=dash, sw=1.25)
                cx += 28
            else:
                sty = {
                    "core": (ACCENT, ACCENT_T, None),
                    "store": ("#98A2B3", "#F2F4F7", None),
                    "ext": ("#98A2B3", CANVAS, "2 2.5"),
                    "default": (LINE, CANVAS, None),
                }.get(kind)
                if sty is None:
                    st = STATUS[kind]
                    sty = (st["stroke"], st["fill"], None if kind == "live" else "4.5 3")
                self.rect(cx, y - 1, 16, 12, fill=sty[1], stroke=sty[0], r=3, sw=1.1, dash=sty[2])
                cx += 22
            self.text(cx, y + 8.8, txt, SMALL, 500, INK_2)
            cx += text_width(txt, SMALL, 500) + gap
        return cx

    # ---- output -----------------------------------------------------------------------------
    def svg(self) -> str:
        defs = f"<defs>{''.join(self.defs)}</defs>" if self.defs else ""
        title = f"<title>{esc(self.title)}</title>" if self.title else ""
        body = "".join(self.parts) + "".join(self._labels)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" '
            f'height="{self.height:.0f}" viewBox="0 0 {self.width} {self.height:.0f}" '
            f'font-family="{FONT_STACK}">{title}{defs}'
            f'<rect width="100%" height="100%" fill="#FFFFFF"/>{body}</svg>\n'
        )


def _point_along(pts: list[tuple[float, float]], t: float) -> tuple[float, float]:
    segs = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    lengths = [abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in segs]
    total = sum(lengths)
    target = total * t
    for (a, b), ln in zip(segs, lengths, strict=True):
        if target <= ln and ln > 0:
            f = target / ln
            return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
        target -= ln
    return pts[-1]
