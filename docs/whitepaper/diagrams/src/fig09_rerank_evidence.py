from lib import INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig09",
    "number": 9,
    "title": "Reranking and evidence aggregation",
    "caption": (
        "Validated reranking fails open by default (fused order kept, warning recorded) or closed "
        "when configured. The evidence gate ignores scores and checks every aspect of the question; "
        "grounding keeps only official, non-conflicting, current citations."
    ),
    "sources": ["backend/app/retrieval/engine.py", "backend/app/rerank/",
                "backend/app/rag/evidence.py", "backend/app/rag/grounding.py",
                "backend/app/config.py"],
}


def build() -> Diagram:
    d = Diagram(height=500)
    off = STATUS["off"]
    # --- row 1: rerank -----------------------------------------------------------------
    d.group(14, 10, 732, 214, "Rerank", ic="refresh")
    y = 44
    d.box("fused", 28, y, 130, 64, "Fused candidates", "up to 8 from RRF")
    d.box("rp", 178, y, 170, 64, "Rerank provider",
          "remote · none (default) · deterministic", kind="core")
    d.box("val", 368, y, 170, 64, "Validate ordering",
          "unique, in-range indexes · scores in [0, 1] · non-empty", kind="core")
    d.box("fin", 558, y, 174, 64, "Final evidence set",
          "score threshold · keep top 5", kind="core")
    d.connect("fused", "r", "rp", "l")
    d.connect("rp", "r", "val", "l")
    d.connect("val", "r", "fin", "l", label="ok", label_at=0.5)
    # failure handling row
    fy = 146
    d.box("closed", 28, fy, 150, 60, "Fail closed", "opt-in · typed error", kind="muted")
    d.box("open", 208, fy, 250, 60, "Fail open (default)",
          "keep fused order · warning rerank_failed_open:<code>", tag="default")
    v = d.boxes["val"]
    d.path([(v.x + v.w / 2, v.y + v.h), (v.x + v.w / 2, 126), (333, 126), (333, fy)],
           color=off["stroke"], dash="4.5 3", label="provider error or invalid output",
           label_at=(218, 126), label_color=off["text"])
    d.path([(333, 126), (103, 126), (103, fy)], color=off["stroke"], dash="4.5 3")
    o = d.boxes["open"]
    d.path([(o.x + o.w, 160), (645, 160), (645, y + 64)], color=off["stroke"], dash="4.5 3")
    d.text(478, 186, "Provider disabled: stage skipped,", SMALL, 500, MUTED)
    d.text(478, 200, "warning rerank_provider_disabled", 9, 500, MUTED, mono=True)

    # --- row 2: evidence aggregation -----------------------------------------------------
    gy = 240
    mark = len(d.parts)
    ry = gy + 34
    d.box("gate", 28, ry, 220, 92, "Evidence sufficiency gate",
          "every query aspect covered · min confidence 0.45 · scores ignored · passes supported chunk IDs", kind="core")
    d.box("grd", 268, ry, 220, 92, "Grounding service",
          "official sources only · question overlap · conflicting status · superseded "
          "versions removed", kind="core")
    d.box("cit", 508, ry, 224, 92, "Citations",
          "document · chunk · title · source · date · URL · page · 220-char quote",
          kind="live")
    d.connect("gate", "r", "grd", "l")
    d.connect("grd", "r", "cit", "l")
    f = d.boxes["fin"]
    d.path([(f.x + f.w, f.cy), (740, f.cy), (740, 232), (222, 232), (222, ry)], color=INK_2)
    # refusal notes
    ny = ry + 108
    d.text(28, ny, "Refuses with", SMALL, 500, MUTED)
    d.text(28, ny + 14, "retrieval_empty / insufficient_evidence", 9, 500, off["text"], mono=True)
    d.text(268, ny, "Refuses with reasons such as", SMALL, 500, MUTED)
    d.text(268, ny + 14, "official_source_required", 9, 500, off["text"], mono=True)
    d.text(268, ny + 27, "conflicting_evidence", 9, 500, off["text"], mono=True)
    d.text(508, ny, "Rebuilt from stored chunk records,", SMALL, 500, MUTED)
    d.text(508, ny + 14, "never copied from model output.", SMALL, 500, MUTED)
    d.group(14, gy, 732, ny + 27 + 14 - gy, "Evidence aggregation", ic="check", at=mark)
    d.height = ny + 27 + 14 + 44
    d.legend(14, ny + 27 + 14 + 18, [("core", "Processing step"), ("live", "Output"),
                       ("solid", "Normal flow"), ("dashed", "Failure handling")])
    return d
