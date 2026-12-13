from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig24",
    "number": 24,
    "title": "Automated tests, CI/CD and release quality gates",
    "caption": (
        "CI runs on pushes to master and on pull requests, PostgreSQL integration on backend pull "
        "requests; a version tag re-runs the gate before "
        "images are built, pinned and given an SBOM; deployment is manual and transactional. Counts "
        "are from CI on commit 883016d. ODIRAG 2.0 has not been released or deployed."
    ),
    "sources": [".github/workflows/ci.yml", ".github/workflows/postgres-integration.yml",
                ".github/workflows/release.yml", ".github/workflows/production-deploy.yml",
                "deploy/production/scripts/deploy-release.sh",
                "deploy/production/scripts/verify-release.sh",
                "deploy/production/tests/test-release-lifecycle.sh"],
}

COL_W = 232
GAP = 18


def _steps(d: Diagram, x: int, y: int, steps: list[str], w: int = COL_W - 24) -> int:
    """Numbered step list inside a column; returns the y below the list."""
    for i, s in enumerate(steps, 1):
        lines = wrap(s, SMALL + 0.3, w - 20)
        d.text(x, y + 11, f"{i:>2}", SMALL, 600, MUTED, mono=True)
        for j, ln in enumerate(lines):
            d.text(x + 18, y + 11 + j * 12, ln, SMALL + 0.3, 400, INK_2)
        y += 12 * len(lines) + 6
    return y


def build() -> Diagram:
    d = Diagram(height=560)
    live, off = STATUS["live"], STATUS["off"]
    xs = [14 + i * (COL_W + GAP) for i in range(3)]
    top = 14
    heads = [
        ("ci", "Push to master · pull request", "ci.yml · postgres-integration.yml"),
        ("rel", "Version tag v*", "release.yml"),
        ("dep", "Manual dispatch", "production-deploy.yml"),
    ]
    for (bid, lab, sub), x in zip(heads, xs, strict=True):
        d.box(bid, x, top, COL_W, 58, lab, sub, kind="core")
    d.connect("ci", "r", "rel", "l", dash="4.5 3")
    d.connect("rel", "r", "dep", "l", dash="4.5 3")

    gy = top + 74
    gh = 312
    # column 1: CI jobs
    x = xs[0]
    d.group(x, gy, COL_W, gh, "CI gates", ic="check")
    jobs = [
        ("Backend quality and tests", ["Ruff · Black · Mypy", "Alembic migration smoke test",
                                       "pytest with coverage", "Release-integrity verifier tests"]),
        ("Frontend lint and build", ["ESLint · vue-tsc", "Vitest unit tests",
                                     "Playwright end-to-end journeys", "Vite production build"]),
        ("Container build", ["bash -n on every shell script", "Release fault-injection test",
                             "Compose and Nginx validation", "Images built; non-root smoke test"]),
        ("PostgreSQL 16 + Redis", ["Migration round trip", "Full suite on real services"]),
    ]
    y = gy + 30
    for name, items in jobs:
        d.text(x + 12, y + 10, name, SMALL + 0.6, 600, INK)
        y += 16
        for it in items:
            d.text(x + 20, y + 9, "· " + it, SMALL + 0.2, 400, INK_2)
            y += 12.5
        y += 7
    # column 2: release
    x = xs[1]
    d.group(x, gy, COL_W, gh, "Release gates", ic="box")
    d.text(x + 12, gy + 40, "Release quality gate", SMALL + 0.6, 600, INK)
    y = _steps(d, x + 12, gy + 46, [
        "Hash-locked dependency install; pip check",
        "Backend lint, types, tests, integrity tests",
        "npm audit (high, runtime deps), lint, types, tests, build",
        "Release lifecycle test; Compose and Nginx checks",
    ])
    d.text(x + 12, y + 14, "Publish backend and frontend", SMALL + 0.6, 600, INK)
    _steps(d, x + 12, y + 20, [
        "Refuse to overwrite an existing release tag",
        "Build and push image to GHCR",
        "Verify registry pull, digest and attestations",
        "Generate, validate and checksum SPDX SBOM",
    ])
    # column 3: deploy
    x = xs[2]
    d.group(x, gy, COL_W, gh, "Deployment transaction", ic="refresh")
    d.text(x + 12, gy + 40, "deploy-release.sh", SMALL + 0.6, 600, INK, mono=True)
    y = _steps(d, x + 12, gy + 46, [
        "Dedicated self-hosted runner; validate release identity and privilege",
        "Operation: deploy or rollback (one at a time)",
        "Recover any unfinished transaction first",
        "Pre-flight data-integrity check",
        "Switch release; restore the previous one on failure",
    ])
    d.text(x + 12, y + 14, "verify-release.sh --providers", SMALL + 0.6, 600, INK, mono=True)
    _steps(d, x + 12, y + 20, [
        "Images, migration head and Nginx config",
        "Running digests match the release manifest",
        "Data-integrity check",
        "Grounded answer and out-of-scope refusal against live providers",
    ])

    # evidence strip
    ey = gy + gh + 18
    d.text(14, ey, "RESULTS AT COMMIT 883016d (CI, 2026-12-12)", SMALL, 600, MUTED, spacing=0.6)
    cards = [
        ("2,214", "backend tests passed on SQLite (18 skipped, 6 xfailed)"),
        ("2,224", "backend tests passed on PostgreSQL 16 + Redis (8 skipped, 6 xfailed)"),
        ("87%", "backend coverage, statements + branches"),
        ("62 + 10", "Vitest unit tests and Playwright journeys passed (1 skipped)"),
    ]
    x = 14
    for big, desc in cards:
        d.rect(x, ey + 10, 174, 80, fill=live["fill"], stroke=live["stroke"], r=8)
        d.text(x + 12, ey + 36, big, 18, 700, live["text"])
        for i, ln in enumerate(wrap(desc, 9.2, 152)[:3]):
            d.text(x + 12, ey + 52 + i * 11.5, ln, 9.2, 400, INK_2)
        x += 186
    d.text(14, ey + 108, "Boundary: the last executed release and deployment is v0.1.0-r6 "
           "(pre-2.0). ODIRAG 2.0 has passed CI only.", SMALL, 600, off["text"])
    d.text(14, ey + 123, "Test counts measure breadth of automated checks, not answer quality.",
           SMALL, 400, MUTED)
    d.height = ey + 132
    return d
