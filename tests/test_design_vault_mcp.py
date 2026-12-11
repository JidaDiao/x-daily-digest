#!/usr/bin/env python3
"""Design Vault 三视角向量客户端（design_embed.py）与极薄 MCP/VaultClient 测试（零外网）。"""
import base64
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "daily-portal" / "bin"))
sys.path.insert(0, str(ROOT / "src" / "design-vault-mcp"))

import design_embed as demb  # noqa: E402
import design_vault as dv  # noqa: E402
import server as mcp_server  # noqa: E402
from vault_client import VaultClient, _extract_keyframes  # noqa: E402


def _fake_vec(text: str, dim: int = 6) -> list[float]:
    """确定性基向量：按语义关键词映射到 6 个正交方向，便于验证多视角变权、MMR 与反例排斥。"""
    low = text.lower()
    v = [0.05] * dim
    if any(k in low for k in ("filter", "筛选", "dropdown", "下拉", "categories")):
        v[0] += 1.0
    if any(k in low for k in ("search", "搜索", "suggest", "联想")):
        v[1] += 1.0
    if any(k in low for k in ("spring", "回弹", "bounce", "lift", "上浮")):
        v[2] += 1.0
    if any(k in low for k in ("palette-cmd", "keyboard", "命令面板", "即时过滤")):
        v[3] += 1.0
    if any(k in low for k in ("calm", "grayscale", "极简", "柔影", "minimal")):
        v[4] += 1.0
    if any(k in low for k in ("neon", "rainbow", "花哨", "炫光")):
        v[5] += 1.0
    return v


class _FakeResp:
    def __init__(self, status: int, data: bytes, ctype: str = "application/json"):
        self.status = status
        self._buf = io.BytesIO(data)
        self.headers = {"Content-Type": ctype}

    def read(self):
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


class DesignEmbedAndMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="diaobao-mcptest-"))
        self.db_path = str(self.tmp / "vault.db")
        self.media_dir = str(self.tmp / "media")
        self.site_dir = self.tmp / "site"
        (self.site_dir / "design" / "assets").mkdir(parents=True, exist_ok=True)
        (self.site_dir / "design" / "assets" / "clip.mp4.b64").write_text(
            "data:video/mp4;base64," + base64.b64encode(b"MP4DATA").decode("ascii"), encoding="utf-8"
        )
        self.c = sqlite3.connect(self.db_path)
        self.c.row_factory = sqlite3.Row
        dv.ensure_schema(self.c, commit=True)
        demb.clear_query_cache()
        self.cfg = {
            "enabled": True,
            "base_url": "https://embed.example/v1",
            "api_key": "dummy",
            "model": "Qwen/Qwen3-Embedding-4B",
            "dim": 6,
            "instruct": True,
            "timeout": 2.0,
            "dtype": "float16",
        }
        self._seed()

    def tearDown(self):
        self.c.close()
        mcp_server.set_client(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed(self):
        dv.upsert_element(self.c, {
            "element_id": "atom:pill-a", "granularity": "atom", "parent_id": "design:2026-12-01:a",
            "atom_role": "affordance", "title": "ChatLab · 分类筛选胶囊 A", "brand": "ChatLab",
            "platform": "web", "category": "interaction", "status": "favorite", "explicit_fav": 1, "rating": 5,
            "use_cases": ["分类筛选", "replace dropdown"], "retrieval_queries": ["filter categories inline without dropdown"],
            "design_principle": "弹簧上浮回弹", "aesthetic": ["neon"],
            "css": "display:flex;border-radius:999px;background:#ee4567",
            "demo_html": "<div>HUGE DEMO</div>",
            "media": [{"kind": "video", "src": "/design/assets/clip.mp4.b64", "encoded": "b64"}],
        }, commit=False)
        dv.upsert_element(self.c, {
            "element_id": "atom:pill-b", "granularity": "atom", "parent_id": "design:2026-12-02:b",
            "atom_role": "affordance", "title": "Acme · 分类筛选胶囊 B", "brand": "Acme",
            "platform": "web", "category": "interaction", "status": "favorite", "explicit_fav": 1, "rating": 4.9,
            "use_cases": ["分类筛选"], "retrieval_queries": ["filter categories without dropdown"],
            "design_principle": "弹簧上浮回弹", "aesthetic": ["minimal", "grayscale"],
        }, commit=False)
        dv.upsert_element(self.c, {
            "element_id": "atom:cmd-filter", "granularity": "atom", "parent_id": "design:2026-12-03:c",
            "atom_role": "affordance", "title": "Linear · 命令面板即时过滤", "brand": "Linear",
            "platform": "web", "category": "interaction", "status": "favorite", "explicit_fav": 1, "rating": 4.8,
            "use_cases": ["分类筛选"], "retrieval_queries": ["filter categories keyboard"],
            "design_principle": "命令面板 keyboard 即时过滤", "aesthetic": ["calm", "grayscale"],
        }, commit=False)
        dv.upsert_element(self.c, {
            "element_id": "atom:calm-card", "granularity": "atom", "parent_id": "design:2026-12-04:d",
            "atom_role": "surface", "title": "Things · 极简柔影卡片", "brand": "Things",
            "platform": "web", "category": "card", "status": "favorite", "explicit_fav": 1, "rating": 5,
            "summary": "纯白极简柔影卡片", "aesthetic": ["calm", "grayscale", "minimal"],
        }, commit=False)
        dv.upsert_element(self.c, {
            "element_id": "atom:rec-neon", "granularity": "atom",
            "atom_role": "surface", "title": "Random · 炫光筛选条", "brand": "Random",
            "platform": "web", "category": "interaction", "status": "recommended",
            "use_cases": ["分类筛选"], "aesthetic": ["neon", "rainbow", "花哨"],
        }, commit=False)
        dv.upsert_element(self.c, {
            "element_id": "atom:avoid-neon", "granularity": "atom",
            "atom_role": "surface", "title": "Bad · 炫光彩虹按钮", "brand": "Bad",
            "platform": "web", "category": "component", "status": "avoid",
            "aesthetic": ["neon", "rainbow", "花哨"], "avoid_reason": "太花哨",
        }, commit=False)
        self.c.commit()

    def test_aspect_cards_strip_brand_hex_and_raw_css(self):
        row = dict(self.c.execute("SELECT * FROM design_elements WHERE element_id='atom:pill-a'").fetchone())
        cards = demb.build_aspect_cards(row, model=self.cfg["model"], dim=6)
        self.assertEqual(set(cards.keys()), {"intent", "mechanism", "vibe"})
        for text, _h in cards.values():
            self.assertNotIn("display:flex", text)
            self.assertNotIn("border-radius", text)
            self.assertNotIn("#ee4567", text)
            self.assertNotIn("ChatLab", text)
        self.assertIn("filter categories inline", cards["intent"][0])

    def test_sync_incremental_lru_instruct_mrl_and_py_numpy_parity(self):
        calls = []

        def transport(inputs, cf):
            calls.append(list(inputs))
            # 返回 8 维以校验 MRL 客户端截断到 dim=6
            return [_fake_vec(t, dim=6) + [0.9, -0.9] for t in inputs]

        s1 = demb.sync_embeddings(self.c, cfg=self.cfg, transport=transport)
        self.assertEqual(s1["embedded"], 18)  # 6 rows * 3 slots
        self.assertEqual(s1["skipped"], 0)
        s2 = demb.sync_embeddings(self.c, cfg=self.cfg, transport=transport)
        self.assertEqual(s2["embedded"], 0)
        self.assertEqual(s2["skipped"], 18)

        # 查询侧 instruct 包装 + LRU 命中
        prev_calls = len(calls)
        q1 = demb.embed_batch([("intent", "filter categories")], is_query=True, cfg=self.cfg, transport=transport)
        q2 = demb.embed_batch([("intent", "filter categories")], is_query=True, cfg=self.cfg, transport=transport)
        self.assertEqual(len(calls), prev_calls + 1)
        self.assertTrue(calls[-1][0].startswith("Instruct:"))
        self.assertEqual(len(q1[0]), 6)
        self.assertEqual(q1, q2)

        # float16 pure-stdlib 点乘与 numpy 点乘一致
        blobs = [bytes(r["vec"]) for r in self.c.execute("SELECT vec FROM design_element_embeddings WHERE slot='intent'")]
        py_s = demb.dot_matrix_py(blobs, 6, "float16", q1[0])
        fast_s = demb.dot_matrix(blobs, 6, "float16", q1[0])
        for a, b in zip(py_s, fast_s):
            self.assertAlmostEqual(a, b, places=3)

    def test_multi_aspect_weights_mmr_batch_coalesce_vibe_penalty_and_fallback(self):
        transport_calls = 0

        def transport(inputs, cf):
            nonlocal transport_calls
            transport_calls += 1
            return [_fake_vec(t, dim=6) for t in inputs]

        demb.sync_embeddings(self.c, cfg=self.cfg, transport=transport)
        cids = ["atom:pill-a", "atom:calm-card"]

        r_func, _ = demb.multi_aspect_search(self.c, {"intent": "filter dropdown", "vibe": "calm grayscale"}, demb.WEIGHT_PRESETS["functional"], cids, cfg=self.cfg, transport=transport)
        r_vis, _ = demb.multi_aspect_search(self.c, {"intent": "filter dropdown", "vibe": "calm grayscale"}, demb.WEIGHT_PRESETS["visual"], cids, cfg=self.cfg, transport=transport)
        self.assertEqual(r_func[0][0], "atom:pill-a")
        self.assertEqual(r_vis[0][0], "atom:calm-card")

        # match_slots 将全部槽位合并为 1 次 batch HTTP 请求
        demb.clear_query_cache()
        transport_calls = 0
        dv.match_slots(
            self.c, goal="build page", platform="web",
            slots=[
                {"slot": "s1", "intent_query": "filter dropdown"},
                {"slot": "s2", "intent_query": "search suggest", "vibe_query": "calm minimal"},
            ],
            embed_cfg=self.cfg, transport=transport,
        )
        self.assertEqual(transport_calls, 1)

        # MMR 高 diversity 把与 pill-a 机制不同的 cmd-filter 提前到 pill-b 之前
        sr = dv.search_elements(
            self.c, intent_query="filter dropdown", mechanism_query="spring bounce",
            diversity=0.6, platform="web", category="interaction", limit=3,
            embed_cfg=self.cfg, transport=transport,
        )
        self.assertEqual(sr["mode"], "hybrid_rrf_mmr")
        top2 = [x["element_id"] for x in sr["items"][:2]]
        self.assertIn("atom:cmd-filter", top2)

        # vibe 负面软排斥仅标记 recommended，绝不标记 favorite（即便 pill-a 也有 neon）
        sr_rec = dv.search_elements(
            self.c, intent_query="filter", include_recommended=True, limit=6,
            embed_cfg=self.cfg, transport=transport,
        )
        by_id = {x["element_id"]: x for x in sr_rec["items"]}
        self.assertIn("vibe_risk_warning", by_id["atom:rec-neon"])
        self.assertNotIn("vibe_risk_warning", by_id["atom:pill-a"])

        # API 超时自动降级纯 FTS5
        demb.clear_query_cache()

        def failing_transport(inputs, cf):
            raise TimeoutError("boom")

        sr_fb = dv.search_elements(self.c, query="柔影", embed_cfg=self.cfg, transport=failing_transport)
        self.assertEqual(sr_fb["mode"], "lexical_fts5")
        self.assertEqual(sr_fb["items"][0]["element_id"], "atom:calm-card")

    def test_mcp_tools_resources_and_remote_client(self):
        cli = VaultClient(mode="local", db_path=self.db_path, media_dir=self.media_dir, site_dir=str(self.site_dir))
        mcp_server.set_client(cli)

        prof = mcp_server.get_taste_profile(platform="web")
        self.assertEqual(prof["favorites"]["total"], 4)
        self.assertIn("个人设计品味", mcp_server.taste_profile_resource())
        self.assertIn("类目与模式索引", mcp_server.catalog_index_resource())

        el = mcp_server.get_design_element("atom:pill-a", include_demo=False, download_media=True)
        self.assertNotIn("demo_html", el)
        self.assertEqual(len(el["local_media"]), 1)
        self.assertEqual(Path(el["local_media"][0]["path"]).read_bytes(), b"MP4DATA")

        us = mcp_server.record_design_usage("atom:pill-a", project="demo-app", feature="filter-bar")
        self.assertEqual(us["usage_count"], 1)

        # remote 模式 mock HTTP 与 403 usage 静默跳过
        seen_urls = []

        def fake_open(req, timeout=15.0):
            seen_urls.append((req.method, req.full_url, req.headers.get("Authorization")))
            if req.full_url.endswith("/api/design/usage"):
                return _FakeResp(403, b'{"error":"usage logging disabled"}')
            return _FakeResp(200, b'{"items":[],"avoid_matches":[]}')

        rcli = VaultClient(mode="remote", base_url="https://daily.example", token="tok-1", opener=fake_open)
        rcli.search(intent_query="filter")
        skip = rcli.record_usage("atom:pill-a", "p", "f")
        self.assertTrue(skip["skipped"])
        self.assertEqual(seen_urls[0], ("POST", "https://daily.example/api/design/search", "Bearer tok-1"))

    def test_debrand_respects_ascii_word_boundaries(self):
        on_cards = demb.build_aspect_cards({
            "brand": "On", "title": "On · button transition",
            "summary": "On icon action motion feedback button",
        }, model="m", dim=6)
        self.assertIn("button transition", on_cards["intent"][0])
        self.assertIn("icon action motion", on_cards["intent"][0])
        self.assertNotRegex(on_cards["intent"][0], r"(?<![A-Za-z])On(?![A-Za-z])")

        arc_cards = demb.build_aspect_cards({"brand": "Arc", "title": "Arc search bar", "summary": "Arc instant search"}, model="m", dim=6)
        self.assertIn("search bar", arc_cards["intent"][0])
        self.assertIn("instant search", arc_cards["intent"][0])

    def test_embed_batch_chunking_per_chunk_commit_and_validation(self):
        chunk_sizes = []
        cfg = {**self.cfg, "max_batch": 4}

        def chunk_transport(inputs, cf):
            chunk_sizes.append(len(inputs))
            return [_fake_vec(t, dim=6) for t in inputs]

        items = [("intent", f"query-{i}") for i in range(9)]
        out = demb.embed_batch(items, is_query=True, cfg=cfg, transport=chunk_transport)
        self.assertEqual(len(out), 9)
        self.assertEqual(chunk_sizes, [4, 4, 1])

        # sync_embeddings 在下次 HTTP 调用前已 commit，且第二批失败不回滚第一批
        seen_in_tx = []

        def flaky_transport(inputs, cf):
            seen_in_tx.append(self.c.in_transaction)
            if len(seen_in_tx) == 2:
                raise TimeoutError("chunk2 failed")
            return [_fake_vec(t, dim=6) for t in inputs]

        stats = demb.sync_embeddings(self.c, batch_size=3, cfg=cfg, transport=flaky_transport)
        self.assertTrue(all(flag is False for flag in seen_in_tx))
        self.assertEqual(stats["embedded"], 15)
        self.assertEqual(stats["errors"], 3)

        # NaN / Inf / 短维度 / 长度不匹配 / None 均安全降级为 None，不抛异常也不写缓存
        demb.clear_query_cache()
        for bad_fn in (
            lambda inp, cf: [[float("nan")] * 6 for _ in inp],
            lambda inp, cf: [[float("inf")] * 6 for _ in inp],
            lambda inp, cf: [[1.0, 2.0] for _ in inp],
            lambda inp, cf: [],
            lambda inp, cf: [None for _ in inp],
        ):
            self.assertIsNone(demb.embed_batch([("intent", "bad-check")], is_query=True, cfg=cfg, transport=bad_fn))

        # 全零向量不落库且计入 errors
        self.c.execute("DELETE FROM design_element_embeddings")
        self.c.commit()
        zstats = demb.sync_embeddings(self.c, element_ids=["atom:pill-a"], cfg=cfg, transport=lambda inp, cf: [[0.0] * 6 for _ in inp])
        self.assertEqual(zstats["embedded"], 0)
        self.assertEqual(zstats["errors"], 3)

        # _http_embed 校验 index 集合严格为 0..n-1
        bad_payload = json.dumps({"data": [{"index": 0, "embedding": [1.0] * 6}, {"index": 0, "embedding": [1.0] * 6}]}).encode("utf-8")
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(200, bad_payload)):
            with self.assertRaises(ValueError):
                demb._http_embed(["a", "b"], cfg)

    def test_match_slots_and_search_fail_fast_on_upstream_error(self):
        demb.clear_query_cache()
        calls = 0

        def failing(inputs, cf):
            nonlocal calls
            calls += 1
            raise TimeoutError("down")

        mres = dv.match_slots(
            self.c, goal="dashboard", platform="web",
            slots=[
                {"slot": f"s{i}", "intent_query": f"intent {i}", "mechanism_query": f"mech {i}", "vibe_query": f"vibe {i}"}
                for i in range(3)
            ],
            embed_cfg=self.cfg, transport=failing,
        )
        self.assertEqual(calls, 1)
        self.assertTrue(all(s["mode"] == "lexical_fts5" for s in mres["slots"]))

        calls = 0
        sres = dv.search_elements(self.c, query="柔影", embed_cfg=self.cfg, transport=failing)
        self.assertEqual(calls, 1)
        self.assertEqual(sres["mode"], "lexical_fts5")

    def test_remote_record_usage_non_json_local_allowlist_and_ffmpeg_timeout(self):
        rcli = VaultClient(mode="remote", base_url="https://daily.example", token="tok-1", opener=lambda req, timeout=15.0: _FakeResp(502, b"<html>Bad Gateway</html>", "text/html"))
        with self.assertRaises(RuntimeError) as ctx:
            rcli.record_usage("atom:pill-a", "p", "f")
        self.assertIn("HTTP 502", str(ctx.exception))

        (self.site_dir / "design" / "secret.html").write_text("<html>nope</html>", encoding="utf-8")
        dv.upsert_element(self.c, {
            "element_id": "atom:bad-media", "title": "Bad Media", "status": "favorite",
            "media": [{"kind": "image", "src": "/design/secret.html"}],
        }, commit=True)
        lcli = VaultClient(mode="local", db_path=self.db_path, media_dir=self.media_dir, site_dir=str(self.site_dir))
        self.assertEqual(lcli.get_element("atom:bad-media", download_media=True)["local_media"], [])

        vid = self.tmp / "sample.mp4"
        vid.write_bytes(b"FAKE")
        kf_dir = self.tmp / "kf"
        kf_dir.mkdir()
        with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="ffmpeg", timeout=15)):
            self.assertEqual(_extract_keyframes(str(vid), str(kf_dir), "media-0"), [])
        self.assertEqual(list(kf_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
