"""Ticket 19: security headers on every response, and no public API map."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kavach.app import CONTENT_SECURITY_POLICY, STATIC_DIR


@pytest.mark.parametrize(
    "path", ["/", "/customer/", "/staff/", "/demo/", "/staff/packet.html", "/api/config", "/nope"]
)
def test_every_response_carries_the_security_headers(app, path):
    headers = TestClient(app).get(path).headers
    assert headers["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert headers["permissions-policy"].startswith("microphone=(self)")
    assert headers["strict-transport-security"].startswith("max-age=")


def test_the_policy_allows_no_inline_or_outside_scripts():
    script_src = next(d for d in CONTENT_SECURITY_POLICY.split("; ") if d.startswith("script-src"))
    assert script_src == "script-src 'self'"
    assert "frame-ancestors 'none'" in CONTENT_SECURITY_POLICY


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_api_map_is_not_public(app, path):
    assert TestClient(app).get(path).status_code == 404


@pytest.mark.parametrize("page", sorted(STATIC_DIR.rglob("*.html")), ids=lambda p: p.name)
def test_pages_have_no_inline_scripts_styles_or_handlers(page: Path):
    # script-src 'self' blocks these, so a page that used one would break silently in the browser.
    html = page.read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline <script>: use a .js file"
    assert not re.search(r"\son[a-z]+\s*=", html), "inline event handler: use addEventListener"
    assert not re.search(r"\sstyle\s*=", html), "inline style attribute: use a class"
    assert "<style" not in html, "inline <style> block: use a .css file"
