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
import design_collab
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

    def test_v52_lists_and_detail_paths_with_and_without_catalog(self):
        rejected = [
            "60fps.design/motion", "macosicons.com/editor", "emilkowal.ski", "jakub.kr",
            "rauno.me/craft", "ui-patterns.com/patterns", "craftofui.dev/work",
            "www.designspells.com/spells/page/2?order=new", "www.60fps.design/%6dotion/#all",
        ]
        allowed = [
            "ui-patterns.com/patterns/NavigationTabs", "designspells.com/spells/foo",
            "rauno.me/craft/interaction-design", "emilkowal.ski/ui/building-a-drawer",
            "60fps.design/motion/spring", "macosicons.com/icons/my-clock", "jakub.kr/work/detail",
        ]
        for env in ({}, {"DESIGN_SOURCES_YAML": "/nonexistent/catalog.yaml"}):
            with mock.patch.dict(os.environ, env):
                for path in rejected:
                    self.assertTrue(prefs.is_directory_homepage_url("https://" + path), path)
                for path in allowed:
                    self.assertFalse(prefs.is_directory_homepage_url("https://" + path), path)
        for path in rejected[:6]:
            r = self.ingest(date="2026-12-19", url="https://" + path)
            self.assertEqual(r["reasons"], {"directory_homepage_rejected": 1}, path)
        for path in rejected[:6]:
            self.assertEqual(self.ingest(date="2026-12-18", url="https://" + path)["inserted"], 1, path)

    def test_v52_static_interaction_gate_uses_effective_date_and_focus(self):
        static = ("<style>.demo { color: teal; padding: 12px; }</style>"
                  "<!-- <button> --> <div class='demo'>" + "static layout " * 26 + "</div>")
        day = "2026-12-19"
        for fields in ({"category": "motion"}, {"category": "interaction"}, {"focus": "交互"}):
            rejected = self.ingest(date=day, **fields, **{**HYBRID, "demo_html": static})
            self.assertEqual(rejected["reasons"], {"static_interaction_demo": 1})
        self.assertEqual(self.ingest(date=day, category="motion")["inserted"], 1)
        self.assertEqual(self.ingest(date="2026-12-18", url="https://example.org/old", category="interaction",
                                     **{**HYBRID, "demo_html": static})["inserted"], 1)
        self.assertEqual(self.ingest(date=day, item_id="design:retry", url="https://example.org/new",
                                     focus="交互", **HYBRID)["inserted"], 1)
        r = self.ingest(item_id="design:retry", url=None, **{**HYBRID, "demo_html": static})
        self.assertEqual(r["reasons"], {"static_interaction_demo": 1})
        stored = self.c.execute("SELECT payload FROM feed_items WHERE item_id='design:retry'").fetchone()[0]
        self.assertEqual(json.loads(stored)["demo_html"], DEMO)
        for css in ("cursor:pointer", "transition: none", "animation: NONE !important",
                    "transition-property: none; animation-name: /* no motion */ none; cursor: pointer"):
            with self.subTest(css=css):
                demo = static.replace("color: teal", css)
                rejected = self.ingest(date=day, category="motion", **{**HYBRID, "demo_html": demo})
                self.assertEqual(rejected["reasons"], {"static_interaction_demo": 1})
        for feature in ("<button>Go</button>", "<input>", "<script>go()</script>", ".demo:hover {}",
                        "transition: none; animation: jump .3s", "cursor: pointer; .demo:focus-visible {}",
                        "transition: all 1s", "animation: jump .3s", "@keyframes jump {}", ":active {}"):
            p = {**BASE, **HYBRID, "date": day, "demo_html": static + feature, "category": "motion"}
            self.assertNotIn("static_interaction_demo", prefs.design_quality_issues(BASE["url"], p), feature)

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

    def test_params_count_distinct_substantive_values(self):
        invalid = [
            [{"name": "圆角", "value": []}, {"name": "间距", "value": []}],
            ["圆角: TODO", "间距: TODO"],
            ["radius: 8px", "Radius：8px", {"name": "Radius", "value": "8px"}],
        ]
        for value in (None, {}, [], "  ", "TODO", "TBD", "n/a", "None", "null", "待补充", "占位", "...",
                      ["TODO"], {"min": None, "max": ""}):
            invalid.append(["圆角 8px", {"name": "间距", "value": value}])
            if isinstance(value, str):
                invalid.append(["圆角 8px", f"Spacing：{value}"])
        for params in invalid:
            with self.subTest(params=params):
                r = self.ingest(params=params, **HYBRID)
                self.assertEqual(r["reasons"], {"insufficient_params": 1})
        valid = [{"name": "间距", "value": 0}, "圆角: TBD", "Transition: 240ms ease-out"]
        self.assertEqual(self.ingest(params=valid, **HYBRID)["inserted"], 1)

    def test_placeholder_analysis_cannot_substitute_for_explanation(self):
        how = "Press the button to reveal details"
        fresh = "用亮度变化提示按钮已被按下"
        for text in ("TODO TODO", "TBD / n/a / null", "待补充，待补充，占位", "测试测试测试测试"):
            for principle, action, effect in ((text, "", ""), ("", text, fresh), ("", how, text)):
                with self.subTest(principle=principle, how=action, fresh=effect):
                    r = self.ingest(design_principle=principle, how=action, fresh=effect, **HYBRID)
                    self.assertEqual(r["reasons"], {"missing_design_analysis": 1})
        self.assertEqual(self.ingest(design_principle="TODO TODO", how=how, fresh=fresh, **HYBRID)["inserted"], 1)

    def test_craft_metadata_requires_explicit_pass_and_passing_score(self):
        for mode in ("muse_only", "dual_bakeoff", "dual_critic", "dual_review"):
            threshold = 75 if mode == "muse_only" else 78
            valid = {"mode": mode, "hard_pass": True, "scores": {"final": threshold}}
            for cm, reason in [
                ({"mode": mode, "scores": {}}, "missing_verification"),
                ({"mode": mode, "scores": valid["scores"]}, "missing_verification"),
                ({**valid, "scores": {}}, "missing_verification"),
                ({**valid, "hard_pass": 1}, "hard_pass_failed"),
                ({**valid, "scores": {"final": True}}, "invalid_verification_score"),
                ({**valid, "scores": {"final": threshold - 0.1}}, "verification_below_threshold"),
                ({**valid, "winner": "media_fallback"}, "craft_media_fallback"),
            ]:
                with self.subTest(cm=cm):
                    item = {**HYBRID, "craft_meta": cm}
                    self.assertEqual(self.ingest(**item)["reasons"], {reason: 1})
                    self.assertEqual(design_collab.default_design_view(item, "verified"), "media")
            r = self.ingest(craft_meta=valid, **HYBRID)
            self.assertEqual(r["inserted"] + r["updated"], 1, r)
            self.assertEqual(self.payload()["default_view"], "demo")

    def test_unverified_hybrid_strict_rejects_and_soft_marks_without_prefilled_fidelity(self):
        for cm, reason in [
            ({}, "missing_verification"),
            ({"mode": "dual_critic", "scores": {}}, "missing_verification"),
            ({"mode": "dual_critic", "winner": "media_fallback", "scores": {}}, "craft_media_fallback"),
            ({"winner": "media_fallback"}, "craft_media_fallback"),
        ]:
            with self.subTest(cm=cm):
                item = {"demo_html": DEMO, "code": CODE, "presentation": "hybrid", "craft_meta": cm}
                strict = self.ingest(payload=item)
                self.assertEqual(strict["reasons"], {reason: 1})
                self.assertEqual(strict["inserted"] + strict["updated"], 0)
                soft = self.ingest(strict=False, payload=item)
                self.assertEqual(soft["inserted"] + soft["updated"], 1)
                p = self.payload()
                self.assertEqual((p["fidelity"], p["default_view"]), ("sketch", "media"))
                self.assertIn(reason, p["fidelity_issues"])

    def test_legacy_hybrid_keeps_reference_without_promoting_unverified_demo(self):
        item = {"date": "2026-12-11", "params": [], "demo_html": DEMO, "craft_meta": {"winner": "media_fallback"}}
        self.assertEqual(self.ingest(**item)["inserted"], 1)
        p = self.payload()
        self.assertEqual((p["fidelity"], p["default_view"]), ("sketch", "media"))
        self.assertEqual(p["fidelity_issues"], ["craft_media_fallback"])
        self.assertEqual(self.ingest(date="2026-12-11", params=[], demo_html=DEMO)["updated"], 1)
        self.assertEqual(self.payload()["default_view"], "demo")

    def test_whitespace_demo_does_not_require_code_or_override_stage(self):
        for fields, view in [({}, "media"), ({"category": "typography", "type_scale": SCALE}, "token")]:
            with self.subTest(view=view):
                item = {**fields, "demo_html": " \n\t ", "craft_meta": {"mode": "dual_critic", "scores": {}}}
                self.assertEqual(design_collab.default_design_view(item, "verified"), view)
                self.assertEqual(self.ingest(**item)["filtered"], 0)
                self.assertEqual(self.payload()["default_view"], view)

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
            ({**HYBRID, "category": "layout", "craft_meta": {"mode": "dual_critic", "hard_pass": True, "scores": {"final": 78}}}, "verified", "demo"),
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
