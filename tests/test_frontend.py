"""Static checks for the frontend shell (owned files only).

Other streams write the remaining web/screens/*.js files, so these tests
never read them: index.html must reference every screen script, and a
missing screen file must not break the shell.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

SCREENS = [
    "dashboard", "medical", "life", "documents", "pdf", "knowledge", "data",
    "privacy", "prompt", "localai", "automation", "backup", "settings", "about",
]
OWNED = [
    WEB / "index.html",
    WEB / "styles.css",
    WEB / "app.js",
    WEB / "screens" / "dashboard.js",
]


def read(path):
    return path.read_text(encoding="utf-8")


class TestIndexHtml(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(WEB / "index.html")

    def test_references_stylesheet(self):
        self.assertIn('href="styles.css"', self.html)

    def test_references_app_and_all_screen_scripts_in_order(self):
        positions = []
        for src in ["app.js"] + [f"screens/{name}.js" for name in SCREENS]:
            needle = f'src="{src}"'
            self.assertIn(needle, self.html, f"index.html must load {src}")
            positions.append(self.html.index(needle))
        self.assertEqual(positions, sorted(positions),
                         "app.js first, then screen scripts in nav order")

    def test_shell_landmarks_and_controls(self):
        for needle in [
            'class="skip-link"', 'id="sidebar"', 'id="nav"', 'id="main"',
            'id="screen"', 'id="theme-select"', 'id="lang-toggle"',
            'id="sidebar-toggle"', 'id="toast-wrap"', 'aria-label',
        ]:
            self.assertIn(needle, self.html)


class TestNoExternalResources(unittest.TestCase):
    def test_owned_files_have_no_external_urls(self):
        for path in OWNED:
            text = read(path)
            self.assertNotIn("http://", text, f"{path.name} references an external URL")
            self.assertNotIn("https://", text, f"{path.name} references an external URL")
            self.assertNotRegex(text, r"""(?:src|href)\s*=\s*["']//""",
                                f"{path.name} uses a protocol-relative URL")

    def test_no_cdn_or_webfonts(self):
        css = read(WEB / "styles.css")
        self.assertNotIn("@import", css)
        self.assertNotIn("@font-face", css)
        self.assertNotIn("url(", css)


class TestAppJs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read(WEB / "app.js")

    def test_defines_ptos_surface(self):
        for needle in [
            "registerScreen", "window.PTOS", "api", "h", "toast",
            "loading", "empty", "errorBox", "fmtBytes", "fmtDate",
        ]:
            self.assertIn(needle, self.js)

    def test_api_methods_and_csrf(self):
        for needle in [
            "get:", "post:", "put:", "del:",
            "/api/session", "X-PTOS-CSRF", "403",
        ]:
            self.assertIn(needle, self.js)

    def test_no_innerhtml(self):
        self.assertNotIn(".innerHTML", self.js)

    def test_theme_language_routing_persistence(self):
        for needle in [
            "ptos-theme", "ptos-lang", "prefers-color-scheme",
            "localStorage", "hashchange", '"rtl"', '"ltr"',
        ]:
            self.assertIn(needle, self.js)

    def test_grouped_nav_covers_all_screens(self):
        for name in SCREENS:
            self.assertIn(f'id: "{name}"', self.js)
        for group in ["study", "library", "ai", "system"]:
            self.assertIn(f'id: "{group}"', self.js)


class TestDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read(WEB / "screens" / "dashboard.js")

    def test_registers_dashboard_screen(self):
        self.assertIn("registerScreen", self.js)
        self.assertRegex(self.js, r"""id:\s*["']dashboard["']""")
        self.assertIn("titleAr", self.js)

    def test_uses_dashboard_and_health_apis(self):
        self.assertIn("/api/dashboard", self.js)
        self.assertIn("/api/health", self.js)

    def test_no_innerhtml(self):
        self.assertNotIn(".innerHTML", self.js)

    def test_links_to_other_screens(self):
        # Module cards are built from the id list; every non-dashboard
        # screen id must appear so its card links to #/<id>.
        for name in SCREENS:
            if name != "dashboard":
                self.assertIn(f'id: "{name}"', self.js)


class TestStyles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = read(WEB / "styles.css")

    def test_shared_utility_classes_documented_and_defined(self):
        for cls_name in [
            ".card", ".btn", ".btn-primary", ".btn-sm", ".input", ".textarea",
            ".select", ".table", ".badge", ".tabs", ".tab", ".row", ".col",
            ".muted", ".error", ".empty", ".toast-wrap",
        ]:
            self.assertIn(cls_name, self.css)

    def test_theme_variables_and_dark_mode(self):
        self.assertIn("--bg", self.css)
        self.assertIn('[data-theme="dark"]', self.css)
        self.assertIn("prefers-color-scheme: dark", self.css)

    def test_mobile_breakpoint_and_focus_ring(self):
        self.assertIn("max-width: 760px", self.css)
        self.assertIn(":focus-visible", self.css)


if __name__ == "__main__":
    unittest.main()
