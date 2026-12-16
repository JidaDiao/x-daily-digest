#!/usr/bin/env python3
"""api.py 端点集成测试（内存 HTTP 报文字节流直驱 api.H + 临时 SQLite DB，沙箱下零端口依赖）。"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = Path(tempfile.mkdtemp(prefix="diaobao-apitest-"))
os.environ.update({
    "DAILY_ROOT": str(TMP_ROOT),
    "DAILY_DATA_DIR": str(TMP_ROOT / "data"),
    "DAILY_SITE_DIR": str(TMP_ROOT / "site"),
    "DAILY_FAV_DIR": str(TMP_ROOT / "favorites"),
    "DAILY_WWW_DIR": str(TMP_ROOT / "www"),
    "PREFS_DB": str(TMP_ROOT / "data" / "prefs.db"),
    "DAILY_API_TOKEN": "test-secret-token-v2",
    "DAILY_SERVE_STATIC": "1",
})
(TMP_ROOT / "data").mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT / "src" / "daily-portal" / "bin"))
import api  # noqa: E402
import prefs  # noqa: E402


class _MemSock:
    def __init__(self, raw_req: bytes):
        self._r = io.BytesIO(raw_req)
        self._w = io.BytesIO()

    def makefile(self, mode, *args, **kwargs):
        return self._r if "r" in mode else self._w

    def sendall(self, data: bytes):
        self._w.write(data)

    def close(self):
        pass


class _DummyServer:
    server_name = "127.0.0.1"
    server_port = 9090


class ApiFeedIntegrationTests(unittest.TestCase):
    def setUp(self):
        db = mock.patch.object(prefs, "DB", str(TMP_ROOT / "data" / (self._testMethodName + ".db")))
        db.start()
        self.addCleanup(db.stop)
        api.HITS.clear()
        self.c = prefs.connect()
        self.addCleanup(self.c.close)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP_ROOT, ignore_errors=True)

    def _req(self, method: str, path: str, body=None, auth: bool = False, origin: str | None = None, extra_headers: dict | None = None, json_parse: bool = True):
        hdrs = {"Host": "127.0.0.1:9090", "User-Agent": "Mozilla/5.0 TestBrowser"}
        if auth:
            hdrs["Authorization"] = f"Bearer {api.TOKEN}"
        if origin:
            hdrs["Origin"] = origin
        if extra_headers:
            hdrs.update(extra_headers)
        payload = b""
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
            hdrs["Content-Length"] = str(len(payload))
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        sock = _MemSock(head.encode("utf-8") + payload)
        api.H(sock, ("127.0.0.1", 50000), _DummyServer())
        raw = sock._w.getvalue()
        h_bytes, _, b_bytes = raw.partition(b"\r\n\r\n")
        status_line = h_bytes.decode("latin1").splitlines()[0]
        code = int(status_line.split(" ", 2)[1])
        resp_body = b_bytes.decode("utf-8")
        return code, (json.loads(resp_body) if json_parse else resp_body), h_bytes.decode("latin1")

    def test_long_session_and_peek(self):
        origin = "https://daily.jidadiao.fun"
        items = [{"item_id": f"x:{i}", "channel": "news", "title": str(i)} for i in range(7)]
        prefs.ingest_feed_items(self.c, items)
        self.c.execute("UPDATE feed_items SET ingested_at='2026-12-16T00:00:00Z'")
        self.c.execute("UPDATE feed_items SET ingested_at='2026-12-16T02:00:00Z' WHERE item_id='x:6'")
        self.c.execute("UPDATE feed_items SET status='archived' WHERE item_id='x:2'")
        for i, action in [(3, "dislike"), (4, "rate"), (5, "read")]:
            prefs.add_signal(self.c, {"source_type": "news", "action": action,
                                      "value": 2, "item_id": f"x:{i}"})
        # 验证即使未计曝光也会过滤差评。
        self.c.execute("DELETE FROM user_impressions WHERE item_id IN ('x:3','x:4')")
        self.c.commit()
        exclude = [f"x:{i + 100}" for i in range(1199)] + ["x:1"]
        code, feed, _ = self._req("POST", "/api/feed", {"exclude": exclude, "channel": "news"}, origin=origin)
        self.assertEqual(code, 200)
        self.assertEqual({x["item_id"] for x in feed["items"]}, {"x:0", "x:6"})
        for method, query, body in [("GET", "?exclude=x:1&channel=news", None),
                                    ("POST", "", {"exclude": exclude, "channel": "news"})]:
            code, result, headers = self._req(method, "/api/feed/peek" + query, body, origin=origin)
            self.assertEqual(code, 200)
            self.assertIn("Access-Control-Allow-Origin: " + origin, headers)
            self.assertEqual(result, {"channel": "news", "unseen_count": 2,
                                      "latest_ingested_at": "2026-12-16T02:00:00Z"})
        for stamp, count in [("08:00", 1), ("10:00", 0)]:
            code, result, _ = self._req("POST", "/api/feed/peek", {"since": f"2026-12-16T{stamp}:00+08:00"}, origin=origin)
            self.assertEqual(result["unseen_count"], count)
            if not count:
                self.assertIsNone(result["latest_ingested_at"])
        for i in (3, 4):
            prefs.add_signal(self.c, {"item_id": f"x:{i}", "source_type": "news",
                                      "action": "unvote", "meta": {"target": "all"}})
        self.assertEqual(self._req("GET", "/api/feed/peek", origin=origin)[1]["unseen_count"], 5)

    def test_feed_query_contract(self):
        origin = "https://daily.jidadiao.fun"
        for path, bucket, maximum in [("/api/feed", "feed:", 90), ("/api/feed/peek", "peek:", 60)]:
            code, _, headers = self._req("OPTIONS", path, origin=origin, json_parse=False)
            self.assertEqual(code, 204)
            self.assertIn("Access-Control-Allow-Origin: " + origin, headers)
            self.assertEqual(self._req("POST", path, {}, origin="https://other.test")[0], 403)
            for bad in [[], {"exclude": ["x"] * 2001}, {"exclude": [[]]}, {"exclude": "x"}, {"channel": []}]:
                self.assertEqual(self._req("POST", path, bad, origin=origin)[0], 400)
            self.assertEqual(self._req("POST", path, {"exclude": ["x"] * 2000}, origin=origin)[0], 200)
            self.assertEqual(self._req("POST", path, {"extra": "x" * (128 * 1024)}, origin=origin)[0], 413)
            with mock.patch.object(api.H, "limited", return_value=True) as guard:
                self.assertEqual(self._req("POST", path, {}, origin=origin)[0], 429)
                guard.assert_called_once_with(maximum, bucket)
        self.assertEqual(self._req("POST", "/api/feed/peek", {"since": "bad"}, origin=origin)[0], 400)
        self.assertEqual(self._req("POST", "/api/feed", {"limit": []}, origin=origin)[0], 400)

    def test_full_feed_and_feedback_lifecycle(self):
        origin = "http://127.0.0.1:9090"

        # 1. 未带 Bearer 调 ingest 应被 401 拒绝
        code, _, _ = self._req("POST", "/api/feed/ingest", {"items": [{"title": "x"}]})
        self.assertEqual(code, 401)

        # 2. Muse 写入两条资讯 + 一条设计
        code, res, _ = self._req("POST", "/api/feed/ingest", {
            "items": [
                {"item_id": "x:9001", "channel": "news", "source": "x", "title": "实测新工具", "url": "https://x.com/dev1/status/9001", "author": "dev1", "base_score": 72},
                {"item_id": "x:9002", "channel": "news", "source": "x", "title": "水贴一条", "url": "https://x.com/spammer/status/9002", "author": "spammer", "base_score": 80},
                {"item_id": "design:2026-12-10:raycast", "channel": "design", "source": "design", "kind": "macOS", "focus": "交互", "title": "Raycast HUD", "url": "https://raycast.com", "author": "Raycast", "base_score": 70},
            ]
        }, auth=True)
        self.assertEqual(code, 200)
        self.assertEqual(res["inserted"], 3)

        # 3. 浏览器获取信息流与内置主题（含 CORS 头）
        code, theme, hdrs = self._req("GET", "/api/theme/current", origin=origin)
        self.assertEqual(code, 200)
        self.assertIn("Access-Control-Allow-Origin", hdrs)
        self.assertIsNotNone(theme["current"])
        self.assertGreaterEqual(len(theme["themes"]), 3)

        code, feed, _ = self._req("GET", "/api/feed?channel=all&limit=8", origin=origin)
        self.assertEqual(code, 200)
        self.assertEqual(len(feed["items"]), 3)
        self.assertTrue(all("muse_scores" in it and "key_why" in it for it in feed["items"]))

        # 4. 浏览器上报 dislike + 原因，再上报 design 收藏
        code, s1, _ = self._req("POST", "/api/signal", {
            "source_type": "news", "action": "dislike", "item_id": "x:9002",
            "author": "spammer", "meta": {"date": "2026-12-10", "reasons": ["author_mute"]},
        }, origin=origin)
        self.assertEqual(code, 200)
        self.assertIn("id", s1)

        code, s2, _ = self._req("POST", "/api/signal", {
            "source_type": "design", "action": "fav", "item_id": "design:2026-12-10:raycast",
            "title": "Raycast HUD", "author": "Raycast", "meta": {"kind": "macos", "date": "2026-12-10"},
        }, origin=origin)
        self.assertEqual(code, 200)

        # 5. 状态回显与收藏列表
        code, st, _ = self._req("GET", "/api/signals/state?ids=x:9002,design:2026-12-10:raycast", origin=origin)
        self.assertEqual(code, 200)
        self.assertEqual(st["states"]["x:9002"]["vote"], "dislike")
        self.assertTrue(st["states"]["design:2026-12-10:raycast"]["fav"])

        code, favs, _ = self._req("GET", "/api/favorites", origin=origin)
        self.assertEqual(code, 200)
        self.assertEqual(len(favs["items"]), 1)

        # 6. 再刷一次 feed，x:9002 不应再出现
        code, feed2, _ = self._req("GET", "/api/feed?channel=all&limit=8", origin=origin)
        self.assertEqual(code, 200)
        self.assertNotIn("x:9002", [x["item_id"] for x in feed2["items"]])

        # 7. Muse 获取 preference-brief 与推送新周皮肤
        code, brief, _ = self._req("GET", "/api/preference-brief?days=30", auth=True)
        self.assertEqual(code, 200)
        self.assertEqual(brief["dislike_reason_counts"]["author_mute"], 1)

        code, tw, _ = self._req("POST", "/api/theme/weekly", {
            "week": "2026-W52", "name": "薄荷编辑台", "stance": "极简薄荷点缀",
            "elements": ["mintlify-digit-in"], "vars": {"--bg": "#edf4f2", "--fg": "#10201c"},
        }, auth=True)
        self.assertEqual(code, 200)
        self.assertEqual(tw["theme"]["week"], "2026-W52")

        # 8. 静态首页可访问且是 feed.html
        code, body, _ = self._req("GET", "/", json_parse=False)
        self.assertEqual(code, 200)
        self.assertIn("DiaoDaily", body)
        self.assertIn("scroll-snap-type", body)

    def test_signal_same_origin_beacon_and_implicit_brief(self):
        sig = {"source_type": "news", "item_id": "x:beacon", "author": "reader"}
        with mock.patch.object(api, "STATIC_ENABLED", False):
            for action, meta in [
                ("read", {"dwell_ms": 2000}),
                ("dwell", {"dwell_ms": 12000, "checkpoint": True, "scroll_depth": 0.5}),
                ("open", {"via": "return_read", "external_ms": 34000}),
                ("interact", {"tool": "zoom_image"}),
            ]:
                code, body, _ = self._req("POST", "/api/signal", {**sig, "action": action, "meta": meta},
                                         extra_headers={"Sec-Fetch-Site": "same-origin"})
                self.assertEqual(code, 200)
                row = self.c.execute("SELECT meta FROM signals WHERE id=?", (body["id"],)).fetchone()
                self.assertEqual(json.loads(row["meta"]), {**meta, "origin": "browser"})
            code, _, _ = self._req("POST", "/api/signal", {**sig, "action": "read"}, origin="https://other.example")
            self.assertEqual(code, 403)
        self.assertEqual(self._req("GET", "/api/preference-brief")[0], 401)
        code, brief, _ = self._req("GET", "/api/preference-brief?days=30", auth=True)
        self.assertEqual(code, 200)
        summary = brief["implicit_summary"]
        self.assertEqual((summary["dwell_count"], summary["avg_dwell_ms"]), (1, 12000))
        self.assertEqual((summary["open_count"], summary["interact_count"], summary["quick_skip_count"]), (1, 1, 0))
        self.assertEqual(summary["top_engaged_keys"][0]["key"], "x:@reader")
        self.assertEqual(summary["top_skipped_keys"], [])

    def test_browser_signal_meta_bounds_and_invalid_values(self):
        def stored_meta(**meta):
            sig = {"source_type": "blog", "action": "dwell", "item_id": "blog:metrics", "meta": meta}
            code, body, _ = self._req("POST", "/api/signal", sig, origin=api.ALLOWED)
            self.assertEqual(code, 200)
            row = self.c.execute("SELECT meta FROM signals WHERE id=?", (body["id"],)).fetchone()
            return json.loads(row["meta"])

        self.assertEqual(stored_meta(dwell_ms=-12, external_ms=700000, scroll_depth=2, tool="a" * 40, checkpoint=False),
                         {"origin": "browser", "dwell_ms": 0, "external_ms": 600000, "scroll_depth": 1,
                          "tool": "a" * 40, "checkpoint": False})
        self.assertEqual(stored_meta(dwell_ms=10**100, external_ms=-20, scroll_depth=-0.01, tool="a" * 41),
                         {"origin": "browser", "dwell_ms": 600000, "external_ms": 0, "scroll_depth": 0})
        self.assertEqual(stored_meta(dwell_ms=5500.9, external_ms=8123.4, tool="switch_demo"),
                         {"origin": "browser", "dwell_ms": 5500, "external_ms": 8123, "tool": "switch_demo"})
        for bad in (None, {}, [], "bad / tool", float("nan"), float("inf"), 1):
            meta = stored_meta(dwell_ms=True, external_ms=False, scroll_depth="invalid", tool=bad, checkpoint=bad)
            self.assertEqual(meta, {"origin": "browser"})
        self.assertEqual(stored_meta(dwell_ms=float("inf"), external_ms="bad", scroll_depth=float("nan"), checkpoint="false"),
                         {"origin": "browser"})

    def test_browser_signal_rate_limit_per_minute(self):
        sig = {"source_type": "news", "action": "read", "item_id": "x:rate"}
        with mock.patch.object(api.time, "time", return_value=1800000000) as clock:
            for _ in range(120):
                self.assertEqual(self._req("POST", "/api/signal", sig, origin=api.ALLOWED)[0], 200)
            self.assertEqual(self._req("POST", "/api/signal", sig, origin=api.ALLOWED)[0], 429)
            self.assertEqual(self.c.execute("SELECT count(*) FROM signals").fetchone()[0], 120)
            clock.return_value += 60
            self.assertEqual(self._req("POST", "/api/signal", sig, origin=api.ALLOWED)[0], 200)

    def test_concurrent_checkpoints_record_one_impression(self):
        def checkpoint(ms):
            sig = {"source_type": "news", "item_id": "x:checkpoint", "action": "dwell",
                   "meta": {"dwell_ms": ms, "checkpoint": True}}
            return self._req("POST", "/api/signal", sig, origin=api.ALLOWED)[0]

        with ThreadPoolExecutor(max_workers=4) as pool:
            codes = list(pool.map(checkpoint, [12000, 36000, 24000, 12000]))
        self.assertEqual(codes, [200] * 4)
        self.assertEqual(self.c.execute("SELECT count(*) FROM signals").fetchone()[0], 4)
        row = self.c.execute("SELECT seen_count, max_dwell_ms FROM user_impressions").fetchone()
        self.assertEqual(tuple(row), (1, 36000))

    def test_signal_batch_rollback_and_retry_do_not_double_count(self):
        sig = {"source_type": "news", "item_id": "x:retry", "action": "read", "dedup_key": "news:read:retry"}
        checkpoint = {**sig, "action": "dwell", "dedup_key": "news:dwell:retry",
                      "meta": {"dwell_ms": 18000, "checkpoint": True}}
        batch = {"signals": [sig, checkpoint]}
        bad = {"signals": [sig, checkpoint, {"action": "invalid"}]}
        self.assertEqual(self._req("POST", "/api/signals/batch", bad, auth=True)[0], 400)
        self.assertEqual(self.c.execute("SELECT count(*) FROM signals").fetchone()[0], 0)
        self.assertEqual(self.c.execute("SELECT count(*) FROM user_impressions").fetchone()[0], 0)
        for inserted in [2, 0]:
            code, body, _ = self._req("POST", "/api/signals/batch", batch, auth=True)
            self.assertEqual(code, 200)
            self.assertEqual((body["inserted"], body["duplicate"]), (inserted, 2 - inserted))
            row = self.c.execute("SELECT seen_count, max_dwell_ms FROM user_impressions").fetchone()
            self.assertEqual(tuple(row), (1, 18000))

    def test_prod_same_origin_options_long_exclude_static_guard_and_concurrency(self):
        # 1) serve_static 必须拒绝 .py / .yaml / 路径穿越
        for bad_path in ("/build.py", "/api.py", "/sources.yaml", "/../bin/api.py"):
            code, _, _ = self._req("GET", bad_path)
            self.assertIn(code, (403, 404))
        code_py, _, _ = self._req("GET", "/build.py")
        self.assertEqual(code_py, 403)

        # 2) 生产模式 (DAILY_SERVE_STATIC=0)：Sec-Fetch-Site: same-origin 无 Referer 放行，且 OPTIONS 允许 SIG_ORIGINS[0]
        with mock.patch.object(api, "STATIC_ENABLED", False):
            code, _, _ = self._req("GET", "/api/feed?limit=4", extra_headers={"Sec-Fetch-Site": "same-origin"})
            self.assertEqual(code, 200)
            code, _, hdrs = self._req("OPTIONS", "/api/signal", origin="https://daily.jidadiao.fun", json_parse=False)
            self.assertEqual(code, 204)
            self.assertIn("Access-Control-Allow-Origin: https://daily.jidadiao.fun", hdrs)

        # 3) 超长 exclude (>2000 字符) 正常分页不截断
        long_items = [
            {
                "item_id": f"x:long_{i:03d}_{'a'*25}",
                "channel": "news", "source": "x",
                "title": f"分页条目 {i}", "url": f"https://x.com/p{i}/status/{i}",
                "author": f"p{i}", "base_score": 80 - i * 0.1,
            }
            for i in range(85)
        ]
        code, _, _ = self._req("POST", "/api/feed/ingest", {"items": long_items}, auth=True)
        self.assertEqual(code, 200)
        excl_str = ",".join(x["item_id"] for x in long_items[:80])
        self.assertGreater(len(excl_str), 2500)
        code, feed_res, _ = self._req("GET", f"/api/feed?channel=news&limit=10&exclude={excl_str}", origin="http://127.0.0.1:9090")
        self.assertEqual(code, 200)
        got_ids = {x["item_id"] for x in feed_res["items"]}
        self.assertFalse(got_ids & {x["item_id"] for x in long_items[:80]})
        self.assertTrue({x["item_id"] for x in long_items[80:]} <= got_ids)

        # 4) 多线程并发读 /api/feed + 写 /api/signal 无 database is locked
        api.HITS.clear()

        def worker(idx: int):
            if idx % 2 == 0:
                c, _, _ = self._req(
                    "GET", "/api/feed?limit=5",
                    extra_headers={"Origin": "http://127.0.0.1:9090", "X-Real-IP": f"10.0.0.{idx}"},
                )
            else:
                c, _, _ = self._req(
                    "POST", "/api/signal",
                    {"source_type": "news", "action": "read", "item_id": long_items[idx]["item_id"], "meta": {"dwell_ms": 2200}},
                    extra_headers={"Origin": "http://127.0.0.1:9090", "X-Real-IP": f"10.0.0.{idx}"},
                )
            return c

        with ThreadPoolExecutor(max_workers=12) as ex:
            codes = list(ex.map(worker, range(24)))
        self.assertTrue(all(c == 200 for c in codes), f"unexpected status codes: {codes}")


if __name__ == "__main__":
    unittest.main()
