"""Static checks on the Content-Security-Policy shipped in nginx configs.

These cannot prove browser behaviour end to end (see docs/v2/BLOCKERS.md);
they pin the policy so a regression that re-allows arbitrary remote images
or cross-origin connections fails CI.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CSP_CONFIGS = (
    REPO_ROOT / "deploy" / "production" / "public-nginx.conf",
    REPO_ROOT / "deployment" / "frontend.nginx.conf",
)


def _csp(path: Path) -> dict[str, list[str]]:
    text = path.read_text(encoding="utf-8")
    matches = re.findall(r'add_header\s+Content-Security-Policy\s+"([^"]+)"\s+always;', text)
    assert matches, f"{path} must define a CSP"
    assert len(set(matches)) == 1, f"{path} must use one CSP everywhere"
    directives: dict[str, list[str]] = {}
    for directive in matches[0].split(";"):
        parts = directive.split()
        if parts:
            directives[parts[0]] = parts[1:]
    return directives


@pytest.mark.parametrize("path", CSP_CONFIGS, ids=lambda path: path.name)
def test_csp_blocks_remote_resource_loads(path: Path) -> None:
    csp = _csp(path)
    assert csp["default-src"] == ["'self'"]
    # Remote images were the exfiltration channel for model output; only
    # same-origin and inline data: images are allowed.
    assert csp["img-src"] == ["'self'", "data:"]
    assert csp["connect-src"] == ["'self'"]
    assert csp["script-src"] == ["'self'"]
    assert csp["object-src"] == ["'none'"]
    assert csp["base-uri"] == ["'self'"]
    assert csp["frame-ancestors"] == ["'none'"]
    assert csp["form-action"] == ["'self'"]
    for sources in csp.values():
        assert "*" not in sources
        assert "https:" not in sources
        assert "http:" not in sources
        assert "ws:" not in sources
        assert "wss:" not in sources
        assert "'unsafe-eval'" not in sources


def test_csp_is_identical_across_edge_and_frontend_container() -> None:
    assert _csp(CSP_CONFIGS[0]) == _csp(CSP_CONFIGS[1])


@pytest.mark.parametrize("path", CSP_CONFIGS, ids=lambda path: path.name)
def test_every_location_with_add_header_repeats_security_headers(path: Path) -> None:
    # nginx only inherits add_header from the enclosing level when a location
    # defines none of its own. deployment/frontend.nginx.conf used to set
    # Cache-Control in `location /`, which silently dropped the CSP and
    # X-Frame-Options from every HTML response.
    text = path.read_text(encoding="utf-8")
    for match in re.finditer(r"location\s+[^{]+\{(?P<body>[^{}]*)\}", text):
        body = match.group("body")
        if "add_header" not in body:
            continue
        for header in (
            "Content-Security-Policy",
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
        ):
            assert f"add_header {header}" in body, (path.name, match.group(0)[:60], header)
