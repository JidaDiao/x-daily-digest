#!/usr/bin/env python3
"""设计灵感 2.0 构建器（固定 10 条 / Web+macOS+App 自由配比 / 外置视频 / 30天冷却 / feed 导出）单测。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_PY = ROOT / "src" / "design" / "build.py"


def _make_block(blocks_dir: Path, idx: int, kind: str, focus: str, key: str, name: str, url: str, asset_rel: str | None = None):
    meta = {
        "key": key,
        "name": name,
        "kind": kind,
        "focus": focus,
        "elements": [f"{key}-elem"],
        "url": url,
        "ref": name,
        "subtitle": f"{kind} demo",
        "tags": ["motion", "clean"],
        "why": "交互顺滑且视觉克制，值得拆解。",
        "params": ["duration: 240ms"],
    }
    if focus in ("交互", "兼具"):
        meta["how"] = "点击或悬停按钮触发微动效反馈"
        meta["fresh"] = "用纯 CSS 变量和弹簧曲线实现无卡顿切换"

    if kind in ("Web", "macOS"):
        cls = "mac-win" if kind == "macOS" else "demo-box"
        demo = f"""<div class="{cls}" data-replay><style>.{cls}{{padding:18px;transition:transform .25s ease}}.{cls}:hover{{transform:scale(1.02)}}</style><button class="replay">重播</button><p>{name} live demo</p><script>console.log("{key}")</script></div>"""
        code = f"<div class='{cls}'>demo</div>"
    else:
        demo = f'<div class="am"><div class="am-ph"><video muted loop playsinline preload="metadata" data-src="{asset_rel}"></video><button class="am-tap"><span>播放</span></button></div></div>'
        code = ""

    content = f"<!--meta {json.dumps(meta, ensure_ascii=False)}-->\n<!--demo-->{demo}<!--/demo-->\n<!--code-->{code}<!--/code-->\n"
    (blocks_dir / f"{idx:02d}-{key}.html").write_text(content, encoding="utf-8")


class DesignBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.blocks = self.tmp / "blocks"
        self.blocks.mkdir()
        # 在 src/design 下若需要引用本地测试素材，使用相对路径或写到临时 assets 后从工作目录检查
        self.design_dir = ROOT / "src" / "design"
        self.temp_asset_dir = self.design_dir / "assets" / "_test_tmp_20261210"
        self.temp_asset_dir.mkdir(parents=True, exist_ok=True)
        (self.temp_asset_dir / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.temp_asset_dir, ignore_errors=True)

    def _run_build(self, date: str, extra_args=()):
        out_html = self.tmp / f"{date}.html"
        hist_json = self.tmp / "history.json"
        cmd = [
            sys.executable, str(BUILD_PY), date,
            "--blocks", str(self.blocks),
            "--out", str(out_html),
            "--history", str(hist_json),
            "--recommended", str(self.tmp / "none.md"),
            *extra_args,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True)
        return p, out_html

    def _v52_blocks(self, kinds, ix=3, *, repeat=False):
        self.blocks = Path(tempfile.mkdtemp(dir=self.tmp))
        cats = ["motion", "interaction", "navigation", "card", "component", "layout", "color_surface"]
        for i, kind in enumerate(kinds):
            name = "Brand" if repeat and i == 0 else " brand " if repeat and i == 1 else f"Brand {i}"
            meta = {
                "key": f"s{i}", "name": f"{name} · 预览", "kind": kind,
                "url": f"https://www.mobbin.com/screens/{i}" if kind == "App" else f"https://site{i}.test",
                "category": cats[i % len(cats)], "focus": "交互" if i < ix else "界面",
                "presentation": "media", "ref_media": "https://img.test/sample.png",
                "params": ["圆角 12px", "内边距 16px"], "design_principle": "通过间距变化表达信息层次",
                "how": "点击卡片展开更多详细内容", "fresh": "通过平滑过渡保留当前位置",
            }
            if meta["category"] == "color_surface":
                meta["palette"] = ["#123", "#456", "#789"]
            if i == 4:
                meta["subtopic"] = "  IconoGRAPHY  "
            if i == 3:
                meta["subtopic"] = "   "
            demo = '<img src="https://img.test/sample.png">' if kind == "App" else ""
            (self.blocks / f"{i:02}.html").write_text(
                f"<!--meta {json.dumps(meta)}-->\n<!--demo-->{demo}<!--/demo-->")

    def test_v52_batch_platform_focus_brand_history_and_retry(self):
        day = "2026-12-19"
        valid = ["App"] * 2 + ["macOS"] * 2 + ["Web"] * 3
        export = self.tmp / "feed.json"
        args = ("--batch", "am", "--export-feed", str(export))
        self._v52_blocks(valid)
        p, _ = self._run_build(day, args)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        history = self.tmp / "history.json"
        original = history.read_bytes(), export.read_bytes()
        entry, = json.loads(original[0])["entries"]
        self.assertEqual(entry["kinds"], valid)
        self.assertEqual(entry["subtopics"], ["iconography"])
        self.assertNotIn("subtopic", json.loads(original[1])["items"][3]["payload"])
        self.assertEqual(json.loads(original[1])["items"][4]["payload"]["subtopic"], "iconography")
        for kinds, ix, repeat, error in [
            (["Web"] * 7, 3, False, "Web=7"),
            (["macOS"] * 3 + ["Web"] * 4, 3, False, "App=0"),
            (["App"] * 3 + ["Web"] * 4, 3, False, "macOS=0"),
            (["App", "macOS"] + ["Web"] * 5, 3, False, "Web=5"),
            (["App"] + ["Web"] * 4, 2, False, "Web≤3"),
            (valid, 2, False, "交互 2/3"),
            (valid, 5, False, "界面 2/3"),
            (valid, 3, True, "Mobbin 同批 App 品牌"),
        ]:
            with self.subTest(error=error):
                self._v52_blocks(kinds, ix, repeat=repeat)
                p, _ = self._run_build(day, (*args, "--allow-short"))
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertIn(error, p.stdout)
                self.assertEqual((history.read_bytes(), export.read_bytes()), original)
        self._v52_blocks(["App", "macOS"] + ["Web"] * 3, ix=2)
        p, _ = self._run_build(day, args)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        entry, = json.loads(history.read_bytes())["entries"]
        self.assertEqual(len(entry["kinds"]), 5)

    def test_v52_date_boundary_and_daily_build(self):
        self._v52_blocks(["Web"] * 7, ix=2)
        for day in ("2026-12-16", "2026-12-18"):
            p, _ = self._run_build(day, ("--batch", "am"))
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for app, mac, web, error in [(2, 3, 5, "App=2"), (4, 1, 5, "macOS=1"), (3, 2, 9, "Web=9"),
                                     (3, 2, 5, None), (4, 3, 7, None)]:
            self._v52_blocks(["App"] * app + ["macOS"] * mac + ["Web"] * web, ix=4)
            p, _ = self._run_build("2026-12-19")
            self.assertEqual(p.returncode, 2 if error else 0, p.stdout + p.stderr)
            if error:
                self.assertIn(error, p.stdout)

    def test_batch_history_cooldown_limits_and_restart(self):
        # 复制构建入口到临时目录，验证默认输出名不会污染真实历史或覆盖早批。
        design = self.tmp / "design"
        design.mkdir()
        for name in ("build.py", "sources.yaml", "template.html"):
            shutil.copy2(self.design_dir / name, design)
        day = "2026-12-16"
        history = design / "design-history.json"

        def build(batch, size, broken=False):
            blocks = self.tmp / f"{batch}-{size}"
            blocks.mkdir(exist_ok=True)
            cats = ["motion", "interaction", "layout", "card", "component", "card", "layout", "navigation"]
            for i in range(size):
                key = f"{batch}-{i}"
                meta = {
                    "name": key, "key": key, "kind": "Web", "focus": "交互" if i < 2 else "界面",
                    "category": cats[i % len(cats)], "presentation": "media", "elements": ["el-" + key],
                    "url": f"https://21st.dev/r/org/{key}" if not i else f"https://{key}.test/start",
                    "ref_media": "https://img.test/sample.png",
                    "params": ["圆角 12px", "内边距 16px"], "design_principle": "通过间距变化表达信息层次",
                    "how": "点击卡片展开更多详细内容", "fresh": "通过平滑过渡保留当前位置",
                }
                if broken:
                    meta.update(focus="界面", category="card")
                    if i == 0:
                        meta["url"] = "https://21st.dev/r/org/am-0/?utm_source=x"
                    if i == 1:
                        meta["url"] = "https://www.am-1.test/other"
                    if i == 2:
                        meta["key"] = "am-2"
                    if i == 3:
                        meta["elements"] = ["EL-AM-3"]
                (blocks / f"{i}.html").write_text(f"<!--meta {json.dumps(meta)}-->")
            return subprocess.run(
                [sys.executable, str(design / "build.py"), day, "--blocks", str(blocks), "--batch", batch,
                 "--export-feed", str(design / f"{batch}.json"), "--recommended", str(self.tmp / "none.md")],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})

        am = build("am", 5)
        self.assertEqual(am.returncode, 0, am.stdout + am.stderr)
        self.assertTrue((design / f"{day}-am.html").exists())
        snapshot = history.read_bytes()
        bad = build("pm", 4, broken=True)
        self.assertNotEqual(bad.returncode, 0)
        for needle in ["5–8", "focus", "category", "21st.dev/r/org/am-0", "am-1.test", "am-2", "el-am-3"]:
            self.assertIn(needle, bad.stdout)
        self.assertNotEqual(build("pm", 9).returncode, 0)
        self.assertEqual(history.read_bytes(), snapshot)
        for batch, size in (("pm", 8), ("pm", 7), ("am", 5)):
            result = build(batch, size)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            items = json.loads((design / f"{batch}.json").read_text())["items"]
            self.assertEqual(len(items), size)
            self.assertEqual({x["payload"]["batch"] for x in items}, {batch})
        entries = json.loads(history.read_text())["entries"]
        self.assertEqual([(e["batch"], len(e["sites"])) for e in entries], [("am", 5), ("pm", 7)])
        self.assertTrue((design / f"{day}-pm.html").exists())
        self.assertFalse((design / f"{day}.html").exists())
        history.write_text("{")
        self.assertNotEqual(build("pm", 7).returncode, 0)
        self.assertEqual(history.read_text(), "{")

    def test_stage_batch_isolation(self):
        tools = self.tmp / "tools"
        tools.mkdir()
        stage = shutil.copy2(self.design_dir / "tools" / "stage.py", tools)

        def run(*args):
            return subprocess.check_output([sys.executable, stage, "2026-12-16", *args], text=True).strip()

        self.assertEqual(run("--batch", "am", "done", "pick", "ready"), "ok pick")
        self.assertEqual(run("next", "--batch", "am"), "assets")
        self.assertEqual(run("next", "--batch", "pm"), "pick")
        self.assertEqual(run("next"), "pick")
        self.assertEqual(json.loads(run("show", "--batch", "am"))["pick"]["note"], "ready")

    def test_v4_10_items_free_mix_and_export_feed(self):
        # 5 Web + 3 macOS + 2 App = 10 条（打破旧 Web4+App4 限制）
        specs = [
            ("Web", "交互", "s1", "Site One", "https://site1.test"),
            ("Web", "界面", "s2", "Site Two", "https://site2.test"),
            ("Web", "兼具", "s3", "Site Three", "https://site3.test"),
            ("Web", "界面", "s4", "Site Four", "https://site4.test"),
            ("Web", "交互", "s5", "Site Five", "https://site5.test"),
            ("macOS", "交互", "m1", "Raycast HUD", "https://raycast.test"),
            ("macOS", "兼具", "m2", "Alcove Notch", "https://alcove.test"),
            ("macOS", "界面", "m3", "Things Soft", "https://things.test"),
            ("App", "交互", "a1", "Amie · 日历拖拽", "https://mobbin.com/flows/1"),
            ("App", "界面", "a2", "Linear · 列表卡片", "https://mobbin.com/screens/2"),
        ]
        for i, (kind, focus, key, name, url) in enumerate(specs, 1):
            _make_block(self.blocks, i, kind, focus, key, name, url, "assets/_test_tmp_20261210/clip.mp4")

        feed_out = self.tmp / "design-feed.json"
        p, out_html = self._run_build("2026-12-10", ["--export-feed", str(feed_out)])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        html = out_html.read_text(encoding="utf-8")
        self.assertIn("data-sig-id=\"design:2026-12-10:m1\"", html)
        self.assertIn("kind macos", html)

        feed_doc = json.loads(feed_out.read_text(encoding="utf-8"))
        self.assertEqual(len(feed_doc["items"]), 10)
        kinds = {x["kind"] for x in feed_doc["items"]}
        self.assertEqual(kinds, {"Web", "macOS", "App"})
        app_it = next(x for x in feed_doc["items"] if x["kind"] == "App")
        self.assertIn("video_src", app_it["payload"])

    def test_v4_rejects_short_without_flag_and_enforces_30d_cooldown(self):
        # 仅放 8 条，在 >=2026-12-10 应报错（必须 10 条）
        for i in range(1, 9):
            _make_block(self.blocks, i, "Web", "交互" if i <= 5 else "界面", f"k{i}", f"Site {i}", f"https://s{i}.test")
        p, _ = self._run_build("2026-12-10")
        self.assertEqual(p.returncode, 2)
        self.assertIn("10", p.stdout)

        # 加 --allow-short + _short.json 放行
        (self.blocks / "_short.json").write_text(json.dumps({"short_reason": "测试不足放行"}), encoding="utf-8")
        p_ok, _ = self._run_build("2026-12-10", ["--allow-short"])
        self.assertEqual(p_ok.returncode, 0, p_ok.stdout + p_ok.stderr)

        # 写入 30 天冷却历史，再构建 2026-12-20 应拦住冷却站点
        (self.tmp / "history.json").write_text(
            json.dumps({"entries": [{"date": "2026-12-10", "sites": ["s1.test"], "elements": ["k1-elem"]}]}),
            encoding="utf-8",
        )
        p_cd, _ = self._run_build("2026-12-20", ["--allow-short"])
        self.assertEqual(p_cd.returncode, 2)
        self.assertIn("冷却期", p_cd.stdout)

    def test_v3_legacy_date_keeps_8_rule(self):
        for i in range(1, 5):
            _make_block(self.blocks, i, "Web", "交互", f"w{i}", f"Web {i}", f"https://w{i}.test")
        for i in range(5, 9):
            _make_block(self.blocks, i, "App", "界面", f"a{i}", f"App {i}", f"https://mobbin.com/screens/{i}", "assets/_test_tmp_20261210/clip.mp4")
        p, _ = self._run_build("2026-11-15")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_relative_paths_xss_escaping_textarea_and_fetch_pool_alignment(self):
        # 1) 特殊字符转义 + javascript: URL 过滤 + 相对路径调用
        _make_block(
            self.blocks, 1, "Web", "交互", "xss1",
            "CleanShot X Demo",
            "https://cleanshot.com",
        )
        # 手动补含特殊字符的 meta 字段（不污染 demo HTML）
        b1 = self.blocks / "01-xss1.html"
        txt = b1.read_text(encoding="utf-8")
        meta = json.loads(txt.split("<!--meta ", 1)[1].split("-->", 1)[0])
        meta["name"] = 'CleanShot X · "Demo" <script>alert(1)</script>'
        meta["url"] = "javascript:alert(1)"
        meta["tags"] = ['<img src=x>', 'ok"tag']
        meta["params"] = ['dur < 200ms "fast"']
        meta["subtitle"] = 'sub <script>'
        meta["why"] = 'why <b>bold</b> "quote"'
        meta["how"] = '点击 <script>alert(1)</script> 触发交互反馈'
        meta["fresh"] = '用 "css" 变量 <style> 切换动效'
        b1.write_text(
            f"<!--meta {json.dumps(meta, ensure_ascii=False)}-->\n"
            + txt.split("-->\n", 1)[1],
            encoding="utf-8",
        )
        for i in range(2, 11):
            _make_block(self.blocks, i, "Web", "交互" if i <= 5 else "界面", f"ok{i}", f"Ok {i}", f"https://ok{i}.test")

        # 从 self.tmp 目录用相对路径调用 build.py（v4 规则窗口）+ --record-history + --export-feed
        cmd = [
            sys.executable, str(BUILD_PY), "2026-12-11",
            "--blocks", "blocks",
            "--out", "rel-out.html",
            "--export-feed", "rel-feed.json",
            "--history", "rel-hist.json",
            "--recommended", "none.md",
            "--record-history",
        ]
        p = subprocess.run(cmd, cwd=str(self.tmp), capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out_html = (self.tmp / "rel-out.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", out_html)
        self.assertNotIn("javascript:alert(1)", out_html)
        self.assertIn("‹script›alert(1)‹/script›", out_html)
        feed_doc = json.loads((self.tmp / "rel-feed.json").read_text(encoding="utf-8"))
        self.assertEqual(feed_doc["items"][0]["url"], "")

        # 2) 大小写无关拦截 </TEXTAREA>
        b2 = self.blocks / "02-ok2.html"
        b2.write_text(b2.read_text(encoding="utf-8").replace("<!--/code-->", "</TEXTAREA><script>evil()</script><!--/code-->"), encoding="utf-8")
        p_bad = subprocess.run(cmd, cwd=str(self.tmp), capture_output=True, text=True)
        self.assertNotEqual(p_bad.returncode, 0)

        # 3) recommended.md 在 v4 按 30 天窗口生效（非仅最近一天）
        rec_md = self.tmp / "rec.md"
        rec_md.write_text(
            "| 2026-12-01 | Old Site | https://ok3.test |\n"
            "| 2026-12-10 | Newer Site | https://other.test |\n",
            encoding="utf-8",
        )
        # 还原 b2
        _make_block(self.blocks, 2, "Web", "交互", "ok2", "Ok 2", "https://ok2.test")
        p_rec = subprocess.run([
            sys.executable, str(BUILD_PY), "2026-12-15",
            "--blocks", "blocks", "--out", "rec-out.html",
            "--history", "empty-hist.json", "--recommended", "rec.md",
        ], cwd=str(self.tmp), capture_output=True, text=True)
        self.assertEqual(p_rec.returncode, 2)
        self.assertIn("ok3.test", p_rec.stdout)

        # 4) build.py 冷却历史 + prefs 回避站点 与 fetch_pool.py 对齐
        sys.path.insert(0, str(ROOT / "src" / "design" / "tools"))
        sys.path.insert(0, str(ROOT / "src" / "daily-portal" / "bin"))
        import fetch_pool  # noqa
        import prefs  # noqa

        hist_file = self.tmp / "pool-hist.json"
        hist_file.write_text(json.dumps({
            "entries": [{"date": "2026-12-10", "sites": ["cleanshot.com"], "elements": []}]
        }), encoding="utf-8")
        db_file = self.tmp / "pool.db"
        c = prefs.connect(str(db_file))
        try:
            prefs.add_signal(c, {
                "source_type": "design", "action": "dislike",
                "ts": "2026-12-10T06:00:00Z",
                "item_id": "design:2026-12-10:rauno", "title": "Rauno Freiberg · Craft",
                "author": "Rauno Freiberg", "meta": {"reasons": ["author_mute"]},
            })
        finally:
            c.close()
        cand = fetch_pool.recommend_candidates("2026-12-15", prefs_db=str(db_file), history_path=hist_file)
        mac_names = {x["name"] for x in cand["macos_candidates"]}
        web_names = {x["name"] for x in cand["web_candidates"]}
        self.assertNotIn("CleanShot X", mac_names)
        self.assertNotIn("Rauno Freiberg", web_names)


if __name__ == "__main__":
    unittest.main()
