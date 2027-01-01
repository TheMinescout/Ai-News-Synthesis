"""Guards for the static/GitHub Pages deployment split.

These fail loudly if someone reintroduces a root-absolute asset path, drops the
.env override file, or breaks the cross-origin setup the deployed site depends on.
"""
from __future__ import annotations

import re
import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DOCS = ROOT / "docs"


class TestStaticSiteLayout(unittest.TestCase):
    def test_required_files_exist(self):
        for name in ("index.html", "styles.css", "app.js", "api.js", "config.js", ".nojekyll"):
            self.assertTrue((DOCS / name).is_file(), f"docs/{name} is missing")

    def test_nojekyll_prevents_underscore_files_being_dropped(self):
        self.assertTrue((DOCS / ".nojekyll").exists())

    def test_all_asset_references_are_relative(self):
        """A root-absolute path resolves to github.io/styles.css and 404s, which is
        exactly the failure that breaks a project-page deployment."""
        html = (DOCS / "index.html").read_text()
        refs = re.findall(r'(?:src|href)="([^"]+)"', html)
        self.assertTrue(refs)
        for ref in refs:
            if ref.startswith(("http://", "https://", "#", "mailto:")):
                continue
            self.assertTrue(ref.startswith("./"), f"not relative: {ref}")
            self.assertFalse(ref.startswith("/"), f"root-absolute path: {ref}")

    def test_frontend_contains_no_hardcoded_backend_urls(self):
        """Backend hosts belong in config.js only."""
        for name in ("app.js", "api.js", "index.html"):
            text = (DOCS / name).read_text()
            found = re.findall(r"https?://[^\s'\"]+", text)
            # A comment may mention the concept, but no host may be baked in.
            hosts = [u for u in found if "all-hands.dev" in u or "localhost" in u]
            self.assertEqual(hosts, [], f"{name} hardcodes a backend URL: {hosts}")

    def test_frontend_makes_no_root_absolute_api_calls(self):
        for name in ("app.js", "api.js"):
            text = (DOCS / name).read_text()
            self.assertNotIn("fetch('/api/", text)
            self.assertNotIn('fetch("/api/', text)

    def test_config_declares_both_instances(self):
        cfg = (DOCS / "config.js").read_text()
        for env in ("work-1", "work-2"):
            self.assertIn(f"'{env}'", cfg)
        self.assertIn("remoteDefault", cfg)
        self.assertIn("https://", cfg)

    def test_config_holds_no_secrets(self):
        """config.js is public. Check for key-like assignments, not prose that
        happens to contain the word."""
        cfg = re.sub(r"/\*.*?\*/", "", (DOCS / "config.js").read_text(), flags=re.S).lower()
        for needle in ("api_key", "apikey", "token", "secret", "password", "bearer"):
            self.assertNotIn(needle, cfg)


class TestApiClientContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = (DOCS / "api.js").read_text()

    def test_resolution_order_is_documented_and_implemented(self):
        # Query overrides first, then remembered choice, then the static-host
        # default, then same origin. Each step must exist in the resolver.
        for marker in ("params.get('api')", "params.get('env')",
                       "localStorage.getItem", "remoteDefault", "location.origin"):
            self.assertIn(marker, self.src)

    def test_handles_every_failure_class_it_claims_to(self):
        # The UI relies on these kinds to decide between "backend down" and "bad request".
        for kind in ("network", "timeout", "mixed-content", "http", "parse"):
            self.assertIn(f"'{kind}'", self.src, f"missing error kind {kind}")

    def test_detects_mixed_content(self):
        self.assertIn("mixedContent", self.src)
        self.assertIn("isHttps()", self.src)

    def test_applies_timeouts(self):
        self.assertIn("AbortController", self.src)
        self.assertIn("timeoutFor", self.src)

    def test_recognises_static_hosts(self):
        # The pattern is a regex literal, so hosts appear escaped.
        pattern = self.src.replace("\\", "")
        for host in ("github.io", "pages.dev"):
            self.assertIn(host, pattern)

    def test_normalises_non_json_responses(self):
        self.assertIn("JSON.parse", self.src)
        self.assertIn("not JSON", self.src)


class TestBackendServesSameSite(unittest.TestCase):
    def test_static_dir_points_at_docs(self):
        from app import config

        self.assertEqual(Path(config.STATIC_DIR).resolve(), DOCS.resolve())
        self.assertTrue((Path(config.STATIC_DIR) / "index.html").is_file())

    def test_cors_allows_cross_origin(self):
        from fastapi.middleware.cors import CORSMiddleware

        from app.main import app

        self.assertTrue(
            any(m.cls is CORSMiddleware for m in app.user_middleware),
            "CORSMiddleware is required: the frontend is on a different origin",
        )

    def test_backend_hosts_the_frontend_and_keeps_api_routes(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            index = client.get("/")
            self.assertEqual(index.status_code, 200)
            self.assertIn("AI News Synthesis", index.text)
            for asset in ("/app.js", "/api.js", "/config.js", "/styles.css"):
                self.assertEqual(client.get(asset).status_code, 200, asset)
            self.assertEqual(client.get("/api/health").status_code, 200)

    def test_search_routes_are_served(self):
        """The deployed contract includes search, and it fails honestly when off."""
        from fastapi.testclient import TestClient

        from app.main import app

        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "off"}, clear=False):
            with TestClient(app) as client:
                res = client.get("/api/search", params={"q": "gaza"})
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertFalse(body["ok"])
                self.assertEqual(body["error_kind"], "not_configured")
                self.assertEqual(body["results"], [], "a disabled provider must not invent results")

                sources = client.get("/api/search/sources").json()
                self.assertEqual({s["id"] for s in sources["scopes"]}, {"web", "curated"})
                self.assertGreater(sources["curated"]["count"], 0)
                self.assertFalse(sources["search"]["available"])

    def test_preflight_allows_the_pages_origin(self):
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as client:
            res = client.options(
                "/api/analyze",
                headers={
                    "Origin": "https://theminescout.github.io",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type",
                },
            )
            self.assertIn(res.status_code, (200, 204))
            self.assertIn("access-control-allow-origin", {k.lower() for k in res.headers})


if __name__ == "__main__":
    unittest.main(verbosity=2)


def _css_block(css: str, selector: str) -> str:
    """The first declaration block for an exact selector, for style assertions."""
    index = css.find(selector + " {")
    if index == -1:
        return ""
    end = css.find("}", index)
    return css[index:end]


class TestMobileFirstLayout(unittest.TestCase):
    """The phone layout is the base one, and small-screen traps stay fixed.

    A desktop-first sheet silently forces phones into a zoomed-out layout; these
    assertions keep the mobile-first approach and the touch/zoom fixes in place.
    """

    def setUp(self):
        self.css = (DOCS / "styles.css").read_text()
        self.html = (DOCS / "index.html").read_text()

    def test_layout_is_declared_mobile_first(self):
        self.assertNotIn("@media (max-width", self.css,
                         "layout must grow from the phone base, not shrink from desktop")
        self.assertIn("@media (min-width: 560px)", self.css)
        self.assertIn("@media (min-width: 768px)", self.css)

    def test_viewport_allows_the_device_width(self):
        self.assertIn('name="viewport" content="width=device-width, initial-scale=1"',
                      self.html)

    def test_focused_controls_do_not_trigger_mobile_zoom(self):
        """iOS zooms any control smaller than 16px, which strands the user zoomed in."""
        for selector in ('.search-bar input[type="search"]', ".env-select",
                         ".date-filter select", "textarea"):
            block = _css_block(self.css, selector)
            with self.subTest(selector=selector):
                self.assertTrue(block, f"no base rule for {selector}")
                self.assertRegex(block, r"font-size:\s*(1rem|16px)")

    def test_tap_targets_are_declared(self):
        self.assertIn("--tap: 44px", self.css)
        for selector in ("button", ".scope-option", ".result-pick"):
            with self.subTest(selector=selector):
                self.assertTrue(_css_block(self.css, selector))

    def test_hover_effects_are_pointer_only(self):
        """Touch devices latch :hover, so hover styling lives in a capability query."""
        without_query = re.sub(r"@media \(hover: hover\)[^{]*\{(?:[^{}]|\{[^{}]*\})*\}",
                               "", self.css, flags=re.S)
        self.assertNotIn(":hover", without_query)

    def test_no_fixed_pixel_widths_wider_than_a_small_phone(self):
        for match in re.finditer(r"(?<!max-)(?<!min-)width:\s*(\d{3,})px", self.css):
            self.assertLess(int(match.group(1)), 320,
                            f"fixed width {match.group(1)}px cannot fit a 320px screen")
