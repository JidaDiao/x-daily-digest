#!/usr/bin/env python3
"""设计收藏馆 /api/vault/*、HMAC Range 媒体流、媒体上传、poor_repro 防误杀、双分融合与 build.py v5 回归测试。"""
from __future__ import annotations

import datetime
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = ROOT / "src" / "daily-portal" / "bin"
DESIGN_TOOLS = ROOT / "src" / "design" / "tools"
BUILD_DESIGN = ROOT / "src" / "design" / "build.py"
for p in (str(BIN_DIR), str(DESIGN_TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import api  # noqa: E402
import build as portal_build  # noqa: E402
import design_vault as dv  # noqa: E402
import feed_ranker  # noqa: E402
import fetch_pool  # noqa: E402
import learning  # noqa: E402
import prefs  # noqa: E402

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"0123456789abcdef"


class _MemSock:
    def __init__(self, raw: bytes):
        self._r = io.BytesIO(raw)
        self._w = io.BytesIO()

    def makefile(self, mode, *a, **kw):
        return self._r if "r" in mode else self._w

    def sendall(self, data: bytes):
        self._w.write(data)

    def close(self):
        pass


class _DummyServer:
    server_name = "127.0.0.1"
    server_port = 9090


def _raw_req(method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None):
    hdrs = {"Host": "daily.jidadiao.fun", "User-Agent": "Mozilla/5.0 Safari/605.1.15"}
    if headers:
        hdrs.update(headers)
    if body:
        hdrs.setdefault("Content-Length", str(len(body)))
    req = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
    sock = _MemSock(req.encode("utf-8") + body)
    api.H(sock, ("127.0.0.1", 50002), _DummyServer())
    h_bytes, _, b_bytes = sock._w.getvalue().partition(b"\r\n\r\n")
    lines = h_bytes.decode("latin1").splitlines()
    code = int(lines[0].split(" ", 2)[1])
    hmap = {k.lower(): v.strip() for ln in lines[1:] if ":" in ln for k, v in [ln.split(":", 1)]}
    return code, hmap, b_bytes


class DesignV5UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dd-v5-test-"))
        self.data_dir = self.tmp / "data"
        self.fav_dir = self.tmp / "favorites"
        self.site_dir = self.tmp / "site"
        self.www_dir = self.tmp / "www"
        for d in (self.data_dir, self.fav_dir, self.site_dir, self.www_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "prefs.db"
        self.c = prefs.connect(str(self.db_path))

    def tearDown(self):
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_preference_brief_recent_platform_and_focus_window(self):
        rows = [
            ("a", "Web", "交互", "2026-12-12T12:00:00Z", "active"),
            ("b", "App", "界面", "2026-12-16T12:00:00Z", "active"),
            ("c", "macOS", "兼具", "2026-12-19T12:00:00Z", "active"),
            ("d", "Web", "交互", "2026-12-12T11:59:59Z", "active"),
            ("e", "Web", "交互", "2026-12-19T12:00:01Z", "active"),
            ("f", "Web", "交互", "2026-12-17T05:00:00Z", "archived"),
        ]
        self.c.executemany(
            "INSERT INTO feed_items(item_id,channel,source,title,kind,focus,ingested_at,status) "
            "VALUES(?,'design','design','Sample',?,?,?,?)", rows)
        asof = datetime.datetime.fromisoformat("2026-12-19T20:00:00+08:00")
        brief = prefs.preference_brief(self.c, asof=asof)
        self.assertEqual(brief["design_kind_recent"], {"App": 1, "Web": 1, "macOS": 1})
        self.assertEqual(brief["design_focus_recent"], {"界面": 1, "交互": 1, "兼具": 1})
        self.assertEqual(sum(brief["design_category_recent"].values()), 3)

    def test_vault_pagination_auth_isolation_hmac_range_and_upload(self):
        # 写入 30 条收藏检验真分页不受 25 上限截断
        for i in range(30):
            dv.upsert_element(self.c, {
                "element_id": f"design:2026-12-12:item-{i:02d}",
                "title": f"Brand{i} · 卡片样式 {i}",
                "brand": f"Brand{i}",
                "platform": "web" if i % 2 == 0 else "macos",
                "category": "color_surface" if i % 3 == 0 else "card",
                "status": "favorite",
                "explicit_fav": 1,
                "rating": 5.0 if i == 0 else 4.0,
                "css": "background:#112233;color:#f5f1e8;",
                "date": "2026-12-12",
            })
        self.c.commit()

        p1 = dv.list_vault_elements(self.c, status="favorite", granularity="entry", limit=20, offset=0)
        p2 = dv.list_vault_elements(self.c, status="favorite", granularity="entry", limit=20, offset=20)
        self.assertEqual(p1["total"], 30)
        self.assertTrue(p1["has_more"])
        self.assertEqual(len(p2["items"]), 10)
        self.assertFalse(p2["has_more"])
        self.assertEqual(p1["items"][0]["color_swatches"][:2], ["#112233", "#f5f1e8"])

        # dual 语义标注高于 muse 且不被 muse 回覆盖
        dv.apply_enrichment(self.c, [{"element_id": "design:2026-12-12:item-00", "design_principle": "Dual principle"}], default_by="dual")
        dv.apply_enrichment(self.c, [{"element_id": "design:2026-12-12:item-00", "design_principle": "Muse overwrite attempt"}], default_by="muse")
        el0 = dv.get_element(self.c, "design:2026-12-12:item-00")
        self.assertEqual(el0["enriched_by"], "dual")
        self.assertEqual(el0["design_principle"], "Dual principle")

        with (
            mock.patch.object(api, "TOKEN", "admin-secret"),
            mock.patch.object(api, "VAULT_TOKEN", "ro-secret"),
            mock.patch.object(api, "DATA", str(self.data_dir)),
            mock.patch.object(api, "FAV", str(self.fav_dir)),
            mock.patch.object(api, "SITE", str(self.site_dir)),
            mock.patch.object(api, "STATIC_ENABLED", False),
            mock.patch.object(api, "pdb", lambda: prefs.connect(str(self.db_path))),
        ):
            # 原 /api/design/* 保持严格 401
            self.assertEqual(_raw_req("GET", "/api/design/catalog")[0], 401)
            # /api/vault/* 跨源 403，同源 200
            self.assertEqual(_raw_req("GET", "/api/vault/summary", headers={"Origin": "https://evil.test"})[0], 403)
            c_sum, _, b_sum = _raw_req("GET", "/api/vault/summary", headers={"Origin": "https://daily.jidadiao.fun"})
            self.assertEqual(c_sum, 200)
            self.assertEqual(json.loads(b_sum)["favorites"]["total"], 30)

            # 上传媒体：鉴权、伪造魔数拒收、合法 mp4 成功
            self.assertEqual(_raw_req("POST", "/api/design/media?date=2026-12-12&key=demo&ext=png", body=PNG_BYTES)[0], 401)
            self.assertEqual(_raw_req("POST", "/api/design/media?date=2026-12-12&key=fake&ext=webp", body=b"not-a-webp-file!", headers={"Authorization": "Bearer admin-secret"})[0], 400)
            c_up, _, b_up = _raw_req("POST", "/api/design/media?date=2026-12-12&key=clip&ext=mp4", body=MP4_BYTES, headers={"Authorization": "Bearer admin-secret"})
            self.assertEqual(c_up, 200)
            rel_url = json.loads(b_up)["url"]

            # 无 Origin/Referer/签名拒收 403；带有效 HMAC 签名免 Referer 放行且支持 Range 206
            self.assertEqual(_raw_req("GET", rel_url)[0], 403)
            signed = api._sign_media_path(rel_url, ttl=600)
            c_rng, h_rng, b_rng = _raw_req("GET", signed, headers={"Range": "bytes=4-11"})
            self.assertEqual(c_rng, 206)
            self.assertEqual(h_rng.get("accept-ranges"), "bytes")
            self.assertEqual(b_rng, MP4_BYTES[4:12])
            # 篡改签名 403
            self.assertEqual(_raw_req("GET", signed[:-2] + "00")[0], 403)
            # 过期签名 403
            pure = urlsplit(signed).path
            qs = parse_qs(urlsplit(signed).query)
            self.assertEqual(_raw_req("GET", f"{pure}?exp=1&sig={qs['sig'][0]}")[0], 403)

    def test_poor_repro_isolation_unvote_all_and_category_learning(self):
        # 仅含 poor_repro 不产生惩罚事件，且 Vault 归入 archived 而非 avoid
        ev_poor = learning.signal_event({
            "id": 1, "source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:bike",
            "author": "Bike Outliner", "meta": {"reasons": ["poor_repro"], "category": "interaction"},
        })
        self.assertIsNone(ev_poor)
        # 混选审美原因仍正常降权，并提取 design_category
        ev_mix = learning.signal_event({
            "id": 2, "source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:bike",
            "author": "Bike Outliner", "meta": {"reasons": ["poor_repro", "style_mismatch"], "category": "typography"},
        })
        self.assertIsNotNone(ev_mix)
        self.assertIn("design_category:typography", ev_mix[1]["keys"])
        # 正原因新增 great_color 额外加权
        ev_like = learning.signal_event({
            "id": 3, "source_type": "design", "action": "like", "item_id": "design:2026-12-12:pal",
            "author": "Radix", "meta": {"reasons": ["great_color"], "category": "color_surface"},
        })
        self.assertGreater(ev_like[1]["key_weights"]["design_category:color_surface"], learning.LIKE_WEIGHT)

        # 入库两张同站点卡，对第 1 张点 poor_repro：它归 archived 且被 feed 隐藏，但不降权第 2 张
        good_demo = "<div class='demo'><style>.demo{padding:20px;border-radius:14px;background:#111;color:#fff;transition:transform var(--d,240ms) ease;box-shadow:0 8px 24px rgba(0,0,0,.2)}.demo:hover{transform:translateY(-2px)}</style><p>High fidelity outline preview row with authentic typography hierarchy and subtle hover response.</p></div>"
        prefs.ingest_feed_items(self.c, [
            {"item_id": "design:2026-12-12:bike-1", "channel": "design", "kind": "macOS", "title": "Bike · 1", "author": "Bike", "category": "interaction", "payload": {"demo_html": good_demo, "poster": "/api/vault/media-file/2026-12-12/b.png"}},
            {"item_id": "design:2026-12-12:bike-2", "channel": "design", "kind": "macOS", "title": "Bike · 2", "author": "Bike", "category": "typography", "payload": {"demo_html": good_demo}},
        ])
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:bike-1", "author": "Bike", "title": "Bike · 1", "meta": {"reasons": ["poor_repro"]}})
        self.assertEqual(dv.get_element(self.c, "design:2026-12-12:bike-1")["status"], "archived")
        self.assertTrue(dv.get_element(self.c, "design:2026-12-12:bike-1")["has_media"])
        feed = feed_ranker.rank_feed(self.c, channel="design", limit=8)
        ids = [x["item_id"] for x in feed["items"]]
        self.assertNotIn("design:2026-12-12:bike-1", ids)
        self.assertIn("design:2026-12-12:bike-2", ids)
        b2 = next(x for x in feed["items"] if x["item_id"] == "design:2026-12-12:bike-2")
        self.assertEqual(b2["key_factor"], 1.0)

        # unvote target=all 同时清空 rate=1 与 dislike
        prefs.add_signal(self.c, {"source_type": "design", "action": "rate", "item_id": "design:2026-12-12:bike-2", "value": 1})
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:bike-2", "meta": {"reasons": ["generic"]}})
        self.assertEqual(dv.get_element(self.c, "design:2026-12-12:bike-2")["status"], "avoid")
        prefs.add_signal(self.c, {"source_type": "design", "action": "unvote", "item_id": "design:2026-12-12:bike-2", "meta": {"target": "all"}})
        self.assertEqual(dv.get_element(self.c, "design:2026-12-12:bike-2")["status"], "recommended")
        st_map = prefs.get_item_states(self.c, item_ids=["design:2026-12-12:bike-2"])
        self.assertIsNone(st_map["design:2026-12-12:bike-2"]["vote"])
        self.assertIsNone(st_map["design:2026-12-12:bike-2"]["rating"])

    def test_ingest_sketch_gate_dual_blend_wcag_and_category_diversify(self):
        sketch = {
            "item_id": "design:2026-12-12:bad", "channel": "design", "kind": "macOS", "title": "Bad Sketch",
            "payload": {"demo_html": "<div style='color:#111'>tiny</div>", "knobs": ["淡化程度"], "code": "opacity: .35"},
        }
        r_strict = prefs.ingest_feed_items(self.c, [sketch], strict_design=True)
        self.assertEqual(r_strict["filtered"], 1)
        self.assertEqual(r_strict["reasons"]["design_sketch_rejected"], 1)
        self.assertTrue(r_strict["warnings"])

        # 非 strict 下清洗坏 knobs 并保留告警；muse_only + 实拍锁死 default_view=media
        r_soft = prefs.ingest_feed_items(self.c, [
            {**sketch, "payload": {**sketch["payload"], "poster": "/api/vault/media-file/2026-12-12/s.png", "craft_meta": {"mode": "muse_only"}}},
        ], strict_design=False)
        self.assertEqual(r_soft["inserted"], 1)
        row = json.loads(self.c.execute("SELECT payload FROM feed_items WHERE item_id='design:2026-12-12:bad'").fetchone()["payload"])
        self.assertEqual(row["knobs"], [])
        self.assertEqual(row["fidelity"], "sketch")
        self.assertEqual(row["default_view"], "media")

        # 资讯双分融合与 grok_slop_risk 拦截
        self.assertEqual(feed_ranker._muse_composite({"composite": 60, "grok_composite": 90}), 75.0)
        r_news = prefs.ingest_feed_items(self.c, [
            {"item_id": "x:slop1", "channel": "news", "title": "营销水帖", "muse_scores": {"slop_risk": 3, "grok_scores": {"slop_risk": 8}}},
        ])
        self.assertEqual(r_news["reasons"].get("grok_slop_risk"), 1)

        # WCAG 对比度拦截低对比皮肤
        errs = prefs.validate_weekly_theme(self.c, {
            "week": "2026-W53", "name": "Low Contrast", "stance": "test",
            "vars": {"--bg": "#eeeeee", "--fg": "#cccccc"},
        }, strict=True)
        self.assertTrue(any("对比度" in e for e in errs))

        # 频道按 category 过滤 + 滑动窗口打散
        for idx, (cat, score) in enumerate([("motion", 95), ("motion", 94), ("motion", 93), ("typography", 80), ("color_surface", 79)]):
            prefs.ingest_feed_items(self.c, [{
                "item_id": f"design:2026-12-12:c{idx}", "channel": "design", "kind": "Web",
                "title": f"Card {idx}", "author": f"Author{idx}", "category": cat, "base_score": score,
            }])
        ranked = feed_ranker.rank_feed(self.c, channel="design", limit=4)["items"]
        self.assertGreaterEqual(len({x["category"] for x in ranked[:3]}), 3)
        only_typo = feed_ranker.rank_feed(self.c, channel="design", category="typography", limit=8)["items"]
        self.assertEqual([x["item_id"] for x in only_typo], ["design:2026-12-12:c3"])

        # preference_brief 包含新增 3 个汇总段
        brief = prefs.preference_brief(self.c, days=30)
        self.assertIn("design_quality_issues", brief)
        self.assertIn("design_category_recent", brief)
        self.assertIn("collab_scorecard", brief)

    def test_portal_build_outputs_vault_and_stage_js(self):
        with mock.patch.object(portal_build, "WWW", str(self.www_dir)), mock.patch.object(portal_build, "FAV", str(self.fav_dir)), mock.patch.object(portal_build, "STORE", str(self.data_dir / "fb.json")), mock.patch.object(portal_build, "LIB", str(self.data_dir / "lib.json")):
            portal_build.main()
        self.assertTrue((self.www_dir / "index.html").is_file())
        self.assertTrue((self.www_dir / "vault.html").is_file())
        self.assertTrue((self.www_dir / "design-stage.js").is_file())

    def test_design_build_v5_and_fetch_pool_diversity(self):
        blocks = self.tmp / "blocks"
        blocks.mkdir()
        asset_dir = ROOT / "src" / "design" / "assets" / "_test_tmp_v5"
        asset_dir.mkdir(parents=True, exist_ok=True)
        try:
            ref_rel = "assets/_test_tmp_v5/ref.png"
            (ROOT / "src" / "design" / ref_rel).write_bytes(PNG_BYTES)
            rich_demo = '<div class="demo" data-replay><style>.demo{padding:20px;border-radius:16px;background:#141416;color:#f5f5f7;transition:transform var(--dur,260ms) cubic-bezier(.22,1,.36,1)}.demo:hover{transform:translateY(-2px)}.row{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.08)}</style><div class="row"><span>Linear Spec</span><span>260ms</span></div><button class="replay">重播</button></div>'
            cats_ok = ["motion", "interaction", "card", "color_surface", "typography", "layout", "navigation", "component", "card", "motion"]
            for i, cat in enumerate(cats_ok, 1):
                pres = "media" if i in (4, 5) else "hybrid"
                meta = {
                    "key": f"v5-{i}", "name": f"Site{i} · 示例 {i}", "kind": "Web" if i <= 7 else "macOS",
                    "focus": "交互" if i <= 5 else "界面", "category": cat, "presentation": pres,
                    "elements": [f"el-v5-{i}"], "url": f"https://v5site{i}.test", "ref_media": ref_rel,
                    "why": "真实取样高保真展示。", "tags": [cat],
                    "params": ["实测圆角 16px", "实测内边距 20px"],
                    "design_principle": "通过错开的边距强调信息的阅读顺序",
                    "craft_meta": {"mode": "dual_critic", "winner": "grok", "hard_pass": True, "scores": {"final": 86}},
                }
                if cat == "color_surface":
                    meta["palette"] = ["#141416", "#f5f5f7", "#636366"]
                if cat == "typography":
                    meta["type_scale"] = [{"size": "24px"}, {"size": "16px"}]
                if i in (1, 2):
                    meta["url"] = f"https://21st.dev/r/acme/button-{i}"
                if i == 3:
                    meta["url"] = "https://mobbin.com/screens/one"
                if i <= 5:
                    meta["how"] = "点击或悬停卡片触发弹性反馈"
                    meta["fresh"] = "基于真实 CSS 变量还原层级与缓动"
                if pres == "hybrid":
                    meta["knobs"] = [{"var": "--dur", "label": "时长", "type": "range", "min": 120, "max": 600, "value": 260, "unit": "ms"}]
                demo_part = rich_demo if pres == "hybrid" else ""
                code_part = ".demo {\n  padding: 20px;\n  border-radius: 16px;\n  transition: transform 260ms ease;\n}" if pres == "hybrid" else ""
                (blocks / f"{i:02d}-v5-{i}.html").write_text(f"<!--meta {json.dumps(meta, ensure_ascii=False)}-->\n<!--demo-->{demo_part}<!--/demo-->\n<!--code-->{code_part}<!--/code-->\n", encoding="utf-8")

            feed_out = self.tmp / "feed-v5.json"
            hist_out = self.tmp / "hist-v5.json"
            p = subprocess.run(
                [sys.executable, str(BUILD_DESIGN), "2026-12-12", "--blocks", str(blocks), "--out", str(self.tmp / "v5.html"), "--export-feed", str(feed_out), "--history", str(hist_out), "--recommended", str(self.tmp / "none.md")],
                capture_output=True, text=True,
            )
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            exported = json.loads(feed_out.read_text(encoding="utf-8"))["items"]
            self.assertEqual(len(exported), 10)
            self.assertIn("poster", exported[0]["payload"])
            self.assertEqual(exported[0]["payload"]["craft_meta"]["winner"], "grok")
            hist = json.loads(hist_out.read_text(encoding="utf-8"))
            self.assertEqual(len(hist["entries"][0]["categories"]), 10)
            self.assertIn("mobbin.com/screens/one", hist["entries"][0]["sites"])
            result = prefs.ingest_feed_items(self.c, exported, strict_design=True)
            self.assertEqual(result["inserted"], 10, result)

            # 保留截图和完整复刻，只修改待校验字段，单独核对每条的拒收原因。
            defects = [
                (6, {"params": [{"name": "圆角", "value": []}, {"name": "间距", "value": []}]}, "insufficient_params"),
                (7, {"params": ["圆角: TODO", "间距: TODO"]}, "insufficient_params"),
                (8, {"design_principle": "TODO TODO"}, "missing_design_analysis"),
                (9, {"craft_meta": {"mode": "dual_critic", "scores": {}}}, "missing_verification"),
                (10, {"craft_meta": {"winner": "media_fallback"}}, "craft_media_fallback"),
            ]
            originals = {}
            for idx, fields, _ in defects:
                path = blocks / f"{idx:02d}-v5-{idx}.html"
                originals[path] = path.read_text()
                header, body = originals[path].split("-->", 1)
                meta = json.loads(header.removeprefix("<!--meta "))
                path.write_text(f"<!--meta {json.dumps({**meta, **fields}, ensure_ascii=False)}-->{body}")
            invalid = subprocess.run(p.args, capture_output=True, text=True)
            self.assertEqual(invalid.returncode, 2, invalid.stdout + invalid.stderr)
            for idx, _, reason in defects:
                self.assertIn(f"{idx:02d}-v5-{idx}.html: {reason}", invalid.stdout)
            self.assertEqual(json.loads(feed_out.read_text())["items"], exported)
            for path, content in originals.items():
                path.write_text(content)

            # 同一份合规输入修改为目录首页、空壳分析及短代码，严格构建应逐项报错且不覆盖已导出历史。
            saved = {}
            for idx, url in enumerate(("https://httpster.net", "https://www.footer.design",
                                      "https://21st.dev/community/components", "https://refero.design"), 1):
                path = blocks / f"{idx:02d}-v5-{idx}.html"
                saved[path] = path.read_text()
                data = saved[path].replace(exported[idx - 1]["url"], url)
                path.write_text(data.replace('"params":', '"removed_params":')
                                .replace('"palette":', '"removed_palette":')
                                .replace("  padding: 20px;\n  border-radius: 16px;\n", ""))
            for idx, field in ((5, "type_scale"), (6, "design_principle")):
                path = blocks / f"{idx:02d}-v5-{idx}.html"
                saved[path] = path.read_text()
                path.write_text(saved[path].replace(f'"{field}":', '"removed":'))
            bad = subprocess.run(p.args, capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2, bad.stderr)
            self.assertEqual(bad.stdout.count("directory_homepage_rejected"), 4)
            for reason in ("insufficient_params", "insufficient_palette", "insufficient_type_scale",
                           "insufficient_code", "missing_design_analysis"):
                self.assertIn(reason, bad.stdout)
            self.assertEqual(json.loads(hist_out.read_text()), hist)
            for path, content in saved.items():
                path.write_text(content)

            # 破坏第 1 条 knobs 为字符串数组应报错
            f1 = blocks / "01-v5-1.html"
            f1.write_text(f1.read_text(encoding="utf-8").replace('[{"var": "--dur", "label": "时长", "type": "range", "min": 120, "max": 600, "value": 260, "unit": "ms"}]', '["坏参数"]'), encoding="utf-8")
            p_bad = subprocess.run(
                [sys.executable, str(BUILD_DESIGN), "2026-12-12", "--blocks", str(blocks), "--out", str(self.tmp / "v5-bad.html"), "--history", str(self.tmp / "h2.json"), "--recommended", str(self.tmp / "none.md")],
                capture_output=True, text=True,
            )
            self.assertEqual(p_bad.returncode, 2)
            self.assertIn("knobs", p_bad.stdout)
        finally:
            shutil.rmtree(asset_dir, ignore_errors=True)

        # fetch_pool 欠账品类排前并产出 14 条全天建议槽位
        hp = self.tmp / "fp-hist.json"
        hp.write_text(json.dumps({"entries": [{"date": "2026-12-11", "sites": ["godly.website"], "categories": ["motion"] * 6 + ["interaction"] * 4}]}), encoding="utf-8")
        rec = fetch_pool.recommend_candidates("2026-12-12", history_path=hp)
        self.assertEqual(len(rec["suggested_slots"]), 14)
        self.assertGreaterEqual(len({s["category"] for s in rec["suggested_slots"]}), 6)
        self.assertNotIn("motion", rec["underrepresented_categories"][:5])
        self.assertTrue(any(s["collab_strategy"] == "dual_bakeoff" for s in rec["suggested_slots"]))
        self.assertTrue(len(rec["candidates_by_category"]["typography"]) >= 4)
        self.assertTrue(len(rec["candidates_by_category"]["color_surface"]) >= 4)

    def test_review_regressions_vault_signals_media_and_build(self):
        # 1) _extract_color_swatches 拒绝非法 hex
        self.assertEqual(dv._extract_color_swatches(["#zzzzzz", "#abc", "#112233"]), ["#aabbcc", "#112233"])

        # 2) sync_signal_state 子原子件随 poor_repro 归档后可恢复，但手工归档原子件保持 archived
        dv.upsert_element(self.c, {"element_id": "design:2026-12-12:par", "title": "Parent", "status": "favorite", "explicit_fav": 1, "surface_tone": "any", "demo_html": "<style>.a{color:red}</style><div class='a'>ok</div>"}, aliases=["design:2026-12-12:par-old"])
        dv.upsert_element(self.c, {"element_id": "atom:par-child", "granularity": "atom", "parent_id": "design:2026-12-12:par", "title": "Child", "status": "favorite", "css": "transition: all 200ms cubic-bezier(.22,1,.36,1);"})
        dv.upsert_element(self.c, {"element_id": "atom:par-manual-arch", "granularity": "atom", "parent_id": "design:2026-12-12:par", "title": "ManualArch", "status": "archived", "avoid_reason": "manual"})
        self.c.commit()
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:par", "meta": {"reasons": ["poor_repro"]}})
        self.assertEqual(dv.get_element(self.c, "design:2026-12-12:par")["status"], "archived")
        ch1 = dv.get_element(self.c, "atom:par-child")
        self.assertEqual(ch1["status"], "archived")
        self.assertEqual(ch1["avoid_reason"], "poor_repro:parent")
        prefs.add_signal(self.c, {"source_type": "design", "action": "unvote", "item_id": "design:2026-12-12:par", "meta": {"target": "all"}})
        ch1_after = dv.get_element(self.c, "atom:par-child")
        self.assertEqual(ch1_after["status"], "recommended")
        self.assertIsNone(ch1_after["avoid_reason"])
        self.assertEqual(dv.get_element(self.c, "atom:par-manual-arch")["status"], "archived")

        # 3) 普通 unvote / like 改票清空 vote_reasons，后续无 reason 的 dislike 必须进入 avoid
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:par", "meta": {"reasons": ["poor_repro"]}})
        prefs.add_signal(self.c, {"source_type": "design", "action": "like", "item_id": "design:2026-12-12:par"})
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:par"})
        self.assertEqual(dv.get_element(self.c, "design:2026-12-12:par")["status"], "avoid")

        # 4) collapse_vote_signals 在 unvote(target="rate") 时保留 active dislike
        collapsed = learning.collapse_vote_signals([
            {"id": 1, "item_id": "design:2026-12-12:x", "action": "dislike", "meta": json.dumps({"reasons": ["generic"]})},
            {"id": 2, "item_id": "design:2026-12-12:x", "action": "rate", "value": 5, "meta": "{}"},
            {"id": 3, "item_id": "design:2026-12-12:x", "action": "unvote", "meta": json.dumps({"target": "rate"})},
        ])
        self.assertEqual([r["action"] for r in collapsed], ["dislike"])

        # 5) _feed_payload_extras 通过别名解析 + list_vault_elements 过滤与缩略图载荷
        self.c.execute(
            "INSERT INTO feed_items(item_id,channel,source,title,payload,ingested_at,date,status) VALUES(?,?,?,?,?,?,?,?)",
            ("design:2026-12-12:par-old", "design", "design", "Parent", json.dumps({"stage_bg": "#101114"}), "2026-12-12T00:00:00Z", "2026-12-12", "active"),
        )
        self.c.commit()
        self.assertEqual(dv.get_element(self.c, "design:2026-12-12:par").get("stage_bg"), "#101114")
        res_dark = dv.list_vault_elements(self.c, status="avoid", granularity="entry", surface_tone="dark")
        self.assertEqual(res_dark["total"], 1)
        self.assertIn("<style>", res_dark["items"][0].get("demo_html") or "")
        res_atom = dv.list_vault_elements(self.c, status="avoid", granularity="atom")
        self.assertIn("cubic-bezier", res_atom["items"][0].get("css") or "")
        self.assertEqual(dv.list_vault_elements(self.c, status="all", category="not-a-real-cat")["total"], 0)

        # 6) api 媒体装饰、ASCII exp、HEAD、严格 Range 与截断上传
        dec = api._decorate_media_list("design:2026-12-12:m", [
            {"kind": "image", "inline": True},
            {"kind": "video", "src": "/design/assets/clip.mp4.b64", "encoded": "b64"},
        ])
        self.assertEqual(len(dec), 1)
        self.assertEqual(dec[0]["encoded"], "")
        self.assertIn("/api/vault/media/", dec[0]["signed_src"])
        with (
            mock.patch.object(api, "TOKEN", "admin-secret"),
            mock.patch.object(api, "DATA", str(self.data_dir)),
            mock.patch.object(api, "STATIC_ENABLED", False),
            mock.patch.object(api, "pdb", lambda: prefs.connect(str(self.db_path))),
        ):
            c_up, _, b_up = _raw_req("POST", "/api/design/media?date=2026-12-12&key=r&ext=mp4", body=MP4_BYTES, headers={"Authorization": "Bearer admin-secret"})
            self.assertEqual(c_up, 200)
            rel = json.loads(b_up)["url"]
            signed = api._sign_media_path(rel, ttl=600)
            self.assertEqual(_raw_req("GET", f"{rel}?exp=²&sig=deadbeef")[0], 403)
            c_hd, h_hd, b_hd = _raw_req("HEAD", signed)
            self.assertEqual(c_hd, 200)
            self.assertEqual(b_hd, b"")
            self.assertEqual(int(h_hd["content-length"]), len(MP4_BYTES))
            self.assertEqual(_raw_req("GET", signed, headers={"Range": "bytes=10"})[0], 416)
            self.assertEqual(_raw_req("GET", signed, headers={"Range": "bytes=-"})[0], 416)
            # 截断请求体应返回 400
            c_tr, _, _ = _raw_req("POST", "/api/design/media?date=2026-12-12&key=tr&ext=png", body=PNG_BYTES[:10], headers={"Authorization": "Bearer admin-secret", "Content-Length": "40"})
            self.assertEqual(c_tr, 400)

        # 7) 非法数值/NaN/bool 与 0 分安全处理
        self.assertEqual(feed_ranker._single_composite({"composite": 0}), 0.0)
        self.assertEqual(feed_ranker._single_composite({"info_gap": 0, "actionability": 0, "relevance": 0}), 0.0)
        self.assertEqual(feed_ranker._muse_composite({"composite": 80, "grok_composite": "nan"}), 80.0)
        self.assertIsNone(prefs.hard_block_reason({"title": "ok", "muse_scores": {"slop_risk": "bad", "grok_slop_risk": float("nan")}}))

        # 8) 3 位简写 hex WCAG 对比度拦截
        errs3 = prefs.validate_weekly_theme(self.c, {"week": "2026-W54", "name": "ShortHex", "stance": "test", "vars": {"--bg": "#eee", "--fg": "#ccc"}}, strict=True)
        self.assertTrue(any("对比度" in e for e in errs3))

        # 9) portal build 原地二次构建仍可更新 vault.html 中的 BOOT_THEMES
        themes_tmp = self.tmp / "themes"
        themes_tmp.mkdir()
        (themes_tmp / "2026-W50.json").write_text(json.dumps({"week": "2026-W50", "name": "ThemeV1", "stance": "s", "vars": {"--bg": "#f5f1e8", "--fg": "#181715"}, "active": True}), encoding="utf-8")
        with (
            mock.patch.object(portal_build, "WWW", str(self.www_dir)),
            mock.patch.object(portal_build, "FAV", str(self.fav_dir)),
            mock.patch.object(portal_build, "STORE", str(self.data_dir / "fb.json")),
            mock.patch.object(portal_build, "LIB", str(self.data_dir / "lib.json")),
            mock.patch.object(portal_build, "find_themes_dir", lambda *_: str(themes_tmp)),
        ):
            portal_build.main()
            self.assertIn("ThemeV1", (self.www_dir / "vault.html").read_text(encoding="utf-8"))
            (themes_tmp / "2026-W50.json").write_text(json.dumps({"week": "2026-W50", "name": "ThemeV2", "stance": "s", "vars": {"--bg": "#f5f1e8", "--fg": "#181715"}, "active": True}), encoding="utf-8")
            with mock.patch.object(portal_build, "find_web_asset", lambda name, *_: str(self.www_dir / name) if (self.www_dir / name).is_file() else None):
                portal_build.main()
            html_v2 = (self.www_dir / "vault.html").read_text(encoding="utf-8")
            self.assertIn("ThemeV2", html_v2)
            self.assertNotIn("ThemeV1", html_v2)

        # 10) src/design/build.py 远程 thumb、media 空 demo 渲染与视频 ref_media 归入 video_src
        bdir = self.tmp / "b-media"
        bdir.mkdir()
        (bdir / "_short.json").write_text(json.dumps({"short_reason": "test"}), encoding="utf-8")
        meta_m = {
            "key": "vidcard", "name": "Studio · Clip", "kind": "Web", "focus": "界面",
            "category": "motion", "presentation": "media", "url": "https://studio.test",
            "thumb": "https://cdn.studio.test/thumb.webp",
            "ref_media": "/api/vault/media-file/2026-12-12/clip-12345678.mp4",
            "why": "远程缩略图与视频 ref_media 测试。",
        }
        (bdir / "01-vidcard.html").write_text(f"<!--meta {json.dumps(meta_m, ensure_ascii=False)}-->\n<!--demo--><!--/demo-->\n<!--code--><!--/code-->\n", encoding="utf-8")
        out_html = self.tmp / "m.html"
        out_feed = self.tmp / "m-feed.json"
        pm = subprocess.run(
            [sys.executable, str(BUILD_DESIGN), "2026-12-12", "--allow-short", "--blocks", str(bdir), "--out", str(out_html), "--export-feed", str(out_feed), "--history", str(self.tmp / "hm.json"), "--recommended", str(self.tmp / "none.md")],
            capture_output=True, text=True,
        )
        self.assertEqual(pm.returncode, 0, pm.stdout + pm.stderr)
        rendered_m = out_html.read_text(encoding="utf-8")
        self.assertIn('src="https://cdn.studio.test/thumb.webp"', rendered_m)
        self.assertIn('data-src="/api/vault/media-file/2026-12-12/clip-12345678.mp4"', rendered_m)
        exp_pay = json.loads(out_feed.read_text(encoding="utf-8"))["items"][0]["payload"]
        self.assertEqual(exp_pay.get("video_src"), "/api/vault/media-file/2026-12-12/clip-12345678.mp4")
        self.assertEqual(exp_pay.get("poster"), "https://cdn.studio.test/thumb.webp")
        self.assertNotIn("demo_html", exp_pay)

        # 11) fetch_pool 冷启动满足交互(含兼具)>=4、界面(含兼具)>=3、兼具<=2
        cold = fetch_pool.recommend_candidates("2026-12-12", history_path=self.tmp / "missing-hist.json")["suggested_slots"]
        self.assertGreaterEqual(sum(1 for s in cold if s["focus_hint"] in ("交互", "兼具")), 4)
        self.assertGreaterEqual(sum(1 for s in cold if s["focus_hint"] in ("界面", "兼具")), 3)
        self.assertLessEqual(sum(1 for s in cold if s["focus_hint"] == "兼具"), 2)


if __name__ == "__main__":
    unittest.main()
