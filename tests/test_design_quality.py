"""v5 设计内容门禁、首屏契约及局部截图评分。"""
import asyncio
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src/daily-portal/bin"), str(ROOT / "src/design/tools")]
import prefs
import inspect_site
import render_diff

DEMO = """<div class="demo"><style>
.demo {padding:20px;border-radius:12px;background:#141416;color:#f5f5f7;
box-shadow:0 8px 24px rgba(0,0,0,.25);transition:transform 250ms ease}
.demo:hover {transform:translateY(-2px)}
.demo button {color:#112233;background:#edeef0;padding:8px 12px;border-radius:6px}
</style><button>Expand details</button></div>"""
CODE = """.demo {
    padding: 20px;
    border-radius: 12px;
    transition: transform 250ms ease;
}
.demo:hover { transform: translateY(-2px) }"""
BASE = dict(channel="design", date="2026-12-14", title="Test · 焦点", kind="Web", category="component",
            url="https://21st.dev/r/acme/magnetic-button", params=["padding:20px", "radius:12px"],
            poster="original.png", design_principle="用局部亮度变化提示交互焦点")
HYBRID = dict(demo_html=DEMO, code=CODE, fidelity="verified", presentation="hybrid", default_view="media")
SOLO = {"mode": "muse_only", "hard_pass": True, "scores": {"final": 75}}
PALETTE = ["#123", {"hex": "#f5f5f7", "role": "surface"}, "#fb0"]
SCALE = [{"label": "H1", "size": "24px"}, {"label": "Body", "size": "16px"}]


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.c = prefs.connect(":memory:")
        self.addCleanup(self.c.close)

    def ingest(self, strict=True, **update):
        return prefs.ingest_feed_items(self.c, [{**BASE, **update}], strict_design=strict)

    def payload(self):
        return json.loads(self.c.execute("SELECT payload FROM feed_items").fetchone()[0])

    def test_reject_index_and_lists_before_accepting_details(self):
        for url in ("https://httpster.net", "https://www.footer.design/?tag=social",
                    "https://21st.dev/community/components", "https://Refero.design:443/#home",
                    "https://mobbin.com/browse/ios/ui-elements", "https://growth.design/case-studies/",
                    "https://motion.dev/examples", "https://mobbin.com/%73creens/",
                    "https://www.awwwards.com/sites/page/2", "https://hover.dev/explore"):
            with self.subTest(url=url):
                result = self.ingest(url=url, **HYBRID)
                self.assertEqual(result["reasons"], {"directory_homepage_rejected": 1})
        self.assertEqual(self.c.execute("SELECT count(*) FROM design_elements").fetchone()[0], 0)
        for url in (BASE["url"], "https://mobbin.com/screens/a20", "https://refero.design/apps/product",
                    "https://www.footer.design/item/project", "https://notrefero.design/"):
            self.assertEqual(self.ingest(url=url)["inserted"], 1, url)

    def test_dynamic_yaml_and_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = Path(root) / "sources.yaml"
            cfg.write_text("sources:\n  other:\n    sites:\n      - {url: https://example.org/curated, source_type: directory}\n")
            with mock.patch.dict(os.environ, DESIGN_SOURCES_YAML=str(cfg)):
                self.assertTrue(prefs.is_directory_homepage_url("https://www.example.org/curated/"))
                self.assertFalse(prefs.is_directory_homepage_url("https://example.org/curated/btn"))
                cfg.write_text("sources: [")
                with mock.patch("sys.stderr", new_callable=io.StringIO):
                    self.assertTrue(prefs.is_directory_homepage_url("https://refero.design"))
                cfg.unlink()
                self.assertFalse(prefs.is_directory_homepage_url("https://example.org/curated"))
                self.assertTrue(prefs.is_directory_homepage_url("https://refero.design"))

    def test_soft_marks_and_legacy_keeps_compatibility(self):
        self.assertEqual(self.ingest(strict=False, url="https://refero.design", params=[])["inserted"], 1)
        p = self.payload()
        self.assertEqual((p["fidelity"], p["default_view"]), ("sketch", "media"))
        self.assertIn("directory_homepage_rejected", p["fidelity_issues"])
        self.assertEqual(self.ingest(date="2026-12-11", params=[])["inserted"], 1)

    def test_reject_incomplete_analysis_or_broken_demo_with_screenshot(self):
        for reason, fields in [
            ("insufficient_params", {"params": []}),
            ("insufficient_params", {"params": ["   ", {}, "TODO", "...", "radius:16px", "radius:16px"]}),
            ("missing_design_analysis", {"design_principle": "", "fresh": "无", "how": "点击"}),
            ("insufficient_palette", {"category": "color_surface"}),
            ("insufficient_palette", {"category": "color_surface", "palette": ["#123", "#112233", "#fff"]}),
            ("insufficient_type_scale", {"category": "typography"}),
            ("insufficient_type_scale", {"category": "typography", "type_scale": [{"size": "1em"}, {}]}),
            ("insufficient_code", {"code": ".demo {padding:2px}\n.demo:hover {color:red}"}),
            ("insufficient_code", {"code": "/* abc\ndef\nghi\njkl */\n// more\n.demo {color:#000}"}),
            ("missing_style_block", {"demo_html": "<div>short</div>"}),
            ("unbound_knob_vars:--d", {"knobs": [{"var": "--d", "label": "Duration"}]}),
            ("hard_pass_failed", {"craft_meta": {**SOLO, "hard_pass": False}}),
            ("hard_pass_failed", {"hard_failures": ["pageerror"]}),
            ("verification_below_threshold", {"craft_meta": {**SOLO, "scores": {"final": 74.9}}}),
            ("missing_verification", {"craft_meta": {"mode": "muse_only"}}),
            ("invalid_verification_score", {"craft_meta": {"mode": "dual_critic", "scores": {"final": "NaN"}}}),
            ("horizontal_overflow", {"fidelity_issues": ["horizontal_overflow"]}),
        ]:
            with self.subTest(reason=reason):
                r = self.ingest(date="2026-12-12", **{**HYBRID, **fields})
                self.assertEqual(r["filtered"], 1, r)
                self.assertIn(reason, r["warnings"][0]["issues"])
        self.assertEqual(self.c.execute("SELECT count(*) FROM feed_items").fetchone()[0], 0)
        self.assertEqual(self.ingest(design_principle=None, how="将指针悬停在卡片上", fresh="突出反馈焦点并保留上下文", **HYBRID)["inserted"], 1)

    def test_rejected_retry_does_not_replace_accepted_payload(self):
        self.assertEqual(self.ingest(item_id="design:ok", payload=HYBRID)["inserted"], 1)
        before = self.payload()
        self.assertEqual(self.ingest(item_id="design:ok", params=[])["filtered"], 1)
        self.assertEqual(self.payload(), before)
        self.assertEqual(self.ingest(item_id="design:ok", payload=HYBRID)["updated"], 1)

    def test_retry_validates_stored_fields_and_persists_corrected_url(self):
        self.assertEqual(self.ingest(date="0000", params=[])["reasons"], {"invalid_design_date": 1})
        item = {"item_id": "design:retry", "kind": "App", "url": "https://refero.design"}
        self.assertEqual(self.ingest(strict=False, **item)["inserted"], 1)
        retry = {"item_id": item["item_id"], "kind": None, **HYBRID}
        self.assertEqual(self.ingest(url=None, **retry)["reasons"], {"directory_homepage_rejected": 1})
        self.assertEqual(self.ingest(**retry)["updated"], 1)
        row = self.c.execute("SELECT url, url_norm, kind FROM feed_items").fetchone()
        self.assertEqual(tuple(row), (BASE["url"], prefs.normalize_url(BASE["url"]), "App"))
        self.assertEqual(self.payload()["default_view"], "media")
        self.assertEqual(self.ingest(item_id="design:other", url="https://other.test/")["inserted"], 1)
        self.assertEqual(self.ingest(url="https://other.test/", **retry)["duplicates"], 1)

    def test_payload_default_view_priorities(self):
        for index, (fields, fidelity, view) in enumerate([
            ({**HYBRID, "craft_meta": SOLO}, "verified", "demo"),
            ({**HYBRID, "category": "layout", "craft_meta": {"mode": "dual_critic", "scores": {"final": 78}}}, "verified", "demo"),
            ({**HYBRID, "category": "typography", "type_scale": SCALE}, "verified", "demo"),
            ({"category": "typography", "type_scale": SCALE}, "verified", "token"),
            ({"category": "color_surface", "palette": PALETTE}, "verified", "token"),
            ({**HYBRID, "kind": "App", "default_view": "demo"}, "verified", "media"),
            ({**HYBRID, "platform": "iOS"}, "verified", "media"),
            ({**HYBRID, "fidelity": "sketch"}, "sketch", "media"),
            ({"category": "color_surface", "palette": PALETTE, "fidelity": "reference_only"}, "reference_only", "media"),
            ({}, "reference_only", "media"),
        ]):
            with self.subTest(index=index):
                r = self.ingest(strict=fidelity != "sketch", item_id="design:one", **fields)
                self.assertEqual(r["filtered"], 0, r)
                p = self.payload()
                self.assertEqual((p["fidelity"], p["default_view"]), (fidelity, view))


class CaptureTests(unittest.TestCase):
    def test_inspect_records_actual_capture_scope_and_ignores_stale_file(self):
        class CaptureFailure(Exception):
            pass

        # 仅模拟浏览器 I/O，跑完整 inspect() 落盘路径，不依赖网络或本机 Chrome。
        page = mock.MagicMock(url="https://example.test")
        page.goto = page.wait_for_timeout = page.screenshot = mock.AsyncMock()
        page.evaluate = mock.AsyncMock(side_effect=lambda *_: {"dom_excerpt": "dom"})
        loc = page.locator.return_value.first
        loc.wait_for = mock.AsyncMock()
        loc.screenshot = mock.AsyncMock(return_value=b"png")
        ctx = mock.AsyncMock()
        ctx.new_page.return_value = page
        browser = mock.AsyncMock()
        browser.new_context.return_value = ctx
        api = mock.MagicMock(Error=CaptureFailure)
        api.async_playwright.return_value.__aenter__.return_value.chromium.launch = mock.AsyncMock(return_value=browser)
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(sys.modules, {"playwright.async_api": api}), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            args = mock.Mock(out_dir=root, mobile=False, w=1280, h=800, record_sec=0, selector=".btn", wait=0)
            for selector, scope in [(".btn", "component"), (None, "viewport"), (".missing", "viewport")]:
                args.selector = selector
                if selector == ".missing":
                    loc.wait_for.side_effect = CaptureFailure()
                asyncio.run(inspect_site.inspect(args))
                result = json.loads((Path(root) / "tokens.json").read_text())
                self.assertEqual(result["capture_scope"], scope)
                self.assertEqual(bool(result["files"]["crop"]), scope == "component")
                self.assertEqual(page.evaluate.call_args.args[1], ".btn" if scope == "component" else None)
            self.assertIn("--selector", err.getvalue())

    def test_viewport_weights_target_colors_motion_and_knobs(self):
        stats = dict(tone_score=95, palette_overlap=92, token_color_score=100,
                     structure_score=5, edge_balance=10, motion_change_ratio=0.03)

        def score(scope, active=1, passed=True, **kw):
            return render_diff.compute_objective_score(passed, {**stats, **kw}, True, True, 1, active, scope)

        self.assertGreater(score("viewport"), score("component"))
        self.assertLessEqual(score("viewport", passed=False), 45)
        self.assertGreater(score("viewport") - score("viewport", active=0), score("component") - score("component", active=0))
        for key in ("motion_change_ratio", "token_color_score", "tone_score", "palette_overlap"):
            with self.subTest(key=key):
                drop_v = score("viewport") - score("viewport", **{key: 0})
                drop_c = score("component") - score("component", **{key: 0})
                self.assertGreater(drop_v, drop_c)


if __name__ == "__main__":
    unittest.main()
