#!/usr/bin/env python3
"""推荐打分（去副业/博客多批次/Muse 融合与降级）及并发采集测试。"""
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(SRC / "digests" / "lib"))
sys.path.insert(0, str(SRC / "daily-portal" / "collectors"))
sys.path.insert(0, str(SRC / "daily-portal" / "bin"))

import collect  # noqa: E402
import prefs  # noqa: E402
import score  # noqa: E402


class ScoreAndCollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.db_path = str(self.tmp_dir / "prefs.db")
        c = prefs.connect(self.db_path)
        c.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_score_ignores_sidehustle_and_supports_explicit_blog_limit(self):
        dt = "2026-12-09"
        # 故意放一个遗留周六副业文件，验证 score.py 彻底忽略
        (self.tmp_dir / f"items-sidehustle-{dt}.json").write_text(
            json.dumps({"items": [{"source": "副业", "id": "sh-1", "title": "做副业月入5万", "url": "https://example.com/sh"}]}),
            encoding="utf-8",
        )
        (self.tmp_dir / f"items-{dt}.json").write_text(
            json.dumps({
                "items": [
                    {"source": "x", "id": "1001", "title": "搬瓦工 Reality SNI 实测防盗刷 30MB/s", "url": "https://x.com/u1/status/1001", "summary": "实测换掉公共 CDN SNI 后流量从 30MB/s 降到 0，完整步骤。", "handle": "u1", "likes": 300, "published_at": f"{dt}T09:00:00+08:00"},
                    {"source": "x", "id": "1002", "title": "二次元新作动画定档", "url": "https://x.com/acg/status/1002", "topic": "二次元/ACG", "handle": "acg", "likes": 999},
                ]
            }),
            encoding="utf-8",
        )
        (self.tmp_dir / f"items-public-{dt}.json").write_text(
            json.dumps({
                "items": [
                    {"source": "blog", "id": "blog:a/p1", "title": "生产环境 SQLite WAL 踩坑复盘", "url": "https://a.dev/p1", "summary_zh": "实测 10 万 QPS 下 WAL 锁冲突优化，减少 60% 延迟。", "author": "a", "blog_rank": 7.5, "published_at": f"{dt}T08:00:00+08:00"},
                    {"source": "blog", "id": "blog:b/p2", "title": "另一篇博客", "url": "https://b.dev/p2", "summary_zh": "第二篇博客文章，用于检验上限 1 篇。", "author": "b", "blog_rank": 6.1, "published_at": f"{dt}T08:00:00+08:00"},
                    {"source": "hn", "id": "hn:999", "title": "Show HN: Local MCP inspector", "url": "https://github.com/org/mcp-insp", "summary_zh": "本地调试 MCP 协议的开源工具。", "points": 240, "comments": 45, "published_at": f"{dt}T07:00:00+08:00"},
                ]
            }),
            encoding="utf-8",
        )

        # 1) 纯确定性降级模式（无 --muse-scores）
        res = score.pick(dt, prefs_db=self.db_path, root=self.tmp_dir, min_quality=20.0, record_pushed=True, blog_limit=1)
        self.assertEqual(res["rerank_mode"], "deterministic")
        self.assertEqual(len(res["blog_pick"]), 1)
        self.assertEqual(res["blog_pick"][0]["id"], "blog:a/p1")
        sel_ids = [x["id"] for x in res["selected"]]
        self.assertNotIn("sh-1", sel_ids)
        self.assertNotIn("1002", sel_ids)
        self.assertIn("1001", sel_ids)
        self.assertEqual(res["ingest"]["inserted"], len(res["selected"]) + 1)

        # 2) 次日再次跑，已入库条目会被 14 天去重拦截
        res_next = score.pick("2026-12-10", prefs_db=self.db_path, root=self.tmp_dir, min_quality=20.0)
        # 放同样文件在 12-10 验证去重
        (self.tmp_dir / "items-2026-12-10.json").write_text((self.tmp_dir / f"items-{dt}.json").read_text(), encoding="utf-8")
        res_dup = score.pick("2026-12-10", prefs_db=self.db_path, root=self.tmp_dir, min_quality=20.0)
        self.assertEqual(res_dup["selected_count"], 0)
        self.assertGreater(res_dup["excluded"].get("recent_pushed", 0), 0)

    def test_score_with_muse_scores_blending_and_slop_filter(self):
        dt = "2026-12-09"
        (self.tmp_dir / f"items-{dt}.json").write_text(
            json.dumps({
                "items": [
                    {"source": "x", "id": "x1", "title": "看似热门的水帖", "url": "https://x.com/u/status/1", "summary": "10% 提升，开源工具。", "likes": 500},
                    {"source": "x", "id": "x2", "title": "实测有效的架构调整", "url": "https://x.com/v/status/2", "summary": "实测降低延迟 40ms。", "likes": 50},
                ]
            }),
            encoding="utf-8",
        )
        muse_path = str(self.tmp_dir / "muse.json")
        Path(muse_path).write_text(
            json.dumps({
                "items": [
                    {"id": "x1", "slop_risk": 8.2, "info_gap": 2, "actionability": 2, "relevance": 3},
                    {"id": "x2", "title": "实测架构调整降 40ms 延迟", "blurb": "作者实测移除多余中间件后 P99 降 40ms。", "slop_risk": 1.0, "info_gap": 9.0, "actionability": 8.5, "relevance": 9.0, "event_cluster": "arch-40ms"},
                ]
            }),
            encoding="utf-8",
        )
        res = score.pick(dt, prefs_db=self.db_path, muse_scores_path=muse_path, root=self.tmp_dir, min_quality=20.0)
        self.assertEqual(res["rerank_mode"], "muse_blended")
        self.assertEqual(res["excluded"].get("muse_slop"), 1)
        self.assertEqual([x["id"] for x in res["selected"]], ["x2"])
        self.assertEqual(res["selected"][0]["event_cluster"], "arch-40ms")

    def test_collect_blog_relevance_and_batch_cap(self):
        # 哲学读书会应被门控拦截，工程复盘文正常入选
        ok1, reason1 = collect.blog_relevance_ok("《人的境况》读书会第二期实录", "阿伦特在第一章讨论了劳动与公共领域...", ["哲学"])
        self.assertFalse(ok1)
        self.assertEqual(reason1, "offtopic")

        ok2, reason2 = collect.blog_relevance_ok("Why we migrated our API gateway latency", "In production, our benchmark showed 40ms latency trade-off in Docker and Linux server...", ["engineering"])
        self.assertTrue(ok2)

        # select_blog 每批至多 2 篇，低于 BLOG_MIN_RANK 不入选
        picked = collect.select_blog([
            {"id": "blog:a/1", "source": "blog", "site": "A", "title": "高分深文", "summary": "架构复盘", "author": "A", "tags": ["ai"], "think_score": 6.5},
            {"id": "blog:b/2", "source": "blog", "site": "B", "title": "普通文", "summary": "架构", "author": "B", "tags": ["ai"], "think_score": 5.0},
            {"id": "blog:c/3", "source": "blog", "site": "C", "title": "低分短文", "summary": "随笔", "author": "C", "tags": [], "think_score": 2.0},
        ], {"exploit": [], "explore": []})
        self.assertEqual(len(picked), 2)
        self.assertEqual(picked[0]["id"], "blog:a/1")

    def test_batch_dedup_and_blog_daily_cap(self):
        today = datetime.datetime.now(collect.SH).date()
        day = today.isoformat()
        def blogs(n):
            return [collect.it("blog", f"site{i}/post", f"Backend {i}", f"https://b{i}.dev/post",
                               author=f"Writer{i}", think_score=5) for i in range(n)]
        sources = {
            "blog": lambda: blogs(9),
            "github": lambda: [collect.it("github", "trending/DEV/X", "Git", "https://github.com/DEV/X")],
            "hn": lambda: [collect.it("hn", "1", "HN", "https://example.com/a/?utm_source=h")],
            "ai": lambda: [collect.it("ai", "feed/a", "AI", "https://ai.test/post")],
        }
        def run(*args):
            with mock.patch.dict(os.environ, {"PREFS_DB": self.db_path}), \
                 mock.patch.object(collect, "SOURCES", sources), \
                 mock.patch.object(collect, "profile", return_value={}), \
                 mock.patch("sys.argv", ["collect", "--no-push", "--out-dir", str(self.tmp_dir), *args]), \
                 mock.patch("sys.stdout", new_callable=io.StringIO) as capture:
                self.assertEqual(collect.main(), 0)
                path = Path(json.loads(capture.getvalue())["file"])
                return path.name, json.loads(path.read_text())
        # 已入库的 URL、不同形式的 GitHub ID 和不同 URL 的相同 ID 均不占用新名额。
        c = prefs.connect(self.db_path)
        self.addCleanup(c.close)
        prefs.ingest_feed_items(c, [
            {"item_id": "gh:repo/dev/x", "title": "Repo"},
            {"item_id": "other:1", "url": "http://www.example.com/a#x", "title": "Article"},
            {"item_id": "ai:feed/a", "title": "AI"},
        ])
        (self.tmp_dir / f"items-public-{today-datetime.timedelta(days=1)}T22.json").write_text(
            json.dumps({"items": [dict(blogs(1)[0], id="blog:other", url="https://b0.dev/old")]}))
        name, first = run("--batch", "auto")
        self.assertRegex(name, rf"items-public-{day}T\d\d.json")
        self.assertEqual(name, "items-public-" + first["batch"] + ".json")
        self.assertEqual([i["id"] for i in first["items"]], ["blog:site1/post", "blog:site2/post"])
        prefs.ingest_feed_items(c, collect.to_feed_items(first["items"][:1], day))
        remaining = []
        for batch in ("am", "pm", "late"):
            _, doc = run("--batch", batch)
            remaining.append([x["id"] for x in doc["items"]])
        self.assertEqual(remaining, [["blog:site3/post", "blog:site4/post"],
                                     ["blog:site5/post", "blog:site6/post"], []])
        self.assertEqual(json.loads((self.tmp_dir / name).read_text()), first)
        legacy, doc = run()
        self.assertEqual(legacy, f"items-public-{day}.json")
        self.assertNotIn("batch", doc)

    def test_file_history_all_sources_and_replay(self):
        day = "2026-12-16"
        path = self.tmp_dir / f"items-public-{day}T08.json"
        items = [collect.it(src, "1", src, f"https://{src}.dev/p") for src in ("github", "hn", "ai", "blog")]
        path.write_text(json.dumps({"items": items}))
        pool = {i["source"]: [i] for i in items}
        with mock.patch.dict(os.environ, {"PREFS_DB": self.db_path}):
            self.assertEqual(collect._filter_history(pool, day, path), 6)
            self.assertTrue(all(pool.values()))
            self.assertEqual(collect._filter_history(pool, day, self.tmp_dir / "later.json"), 5)
            self.assertFalse(any(pool.values()))
        now = datetime.datetime.now(collect.SH)
        posts = [collect.it("blog", str(i), "post", f"https://site{i}.dev/1", think_score=score,
                            published_at=(now - datetime.timedelta(days=age)).isoformat())
                 for i, (age, score) in enumerate([(31, 9), (1, 3.5), (3, 5), (2, 3.49)])]
        self.assertEqual([i["id"] for i in collect.select_blog(posts, {})], ["blog:2", "blog:1"])

    def test_score_merges_batches_and_time(self):
        day = datetime.datetime.now(score.SH).date().isoformat()
        names = [f"items-{day}.json", f"items-{day}T12.json", f"items-public-{day}T08.json", f"items-public-{day}T18.json"]
        titles = ["Cache latency", "Storage pricing", "Kernel tuning", "Cloud profiles",
                  "Build times", "Apple hardware", "Speech inference", "SQLite WAL"]
        for i, name in enumerate(names):
            items = [collect.it("blog", str(j), titles[j], f"https://b{j}.dev/1", blog_rank=6 + j)
                     for j in (i*2, i*2 + 1)]
            (self.tmp_dir / name).write_text(json.dumps({"items": items}))
        (self.tmp_dir / f"items-{day}T12.status.json").write_text("invalid")
        (self.tmp_dir / f"items-public-{day}-sidehustle.json").write_text("invalid")
        self.assertEqual([i["_file"] for i in score.load_items(day, self.tmp_dir)], [x for x in names for _ in range(2)])
        result = score.pick(day, prefs_db=self.db_path, root=self.tmp_dir, min_quality=0, record_pushed=True)
        self.assertEqual(len(result["blog_pick"]), 6)
        self.assertEqual(result["ingest"]["inserted"], 6)
        again = score.pick(day, prefs_db=self.db_path, root=self.tmp_dir, min_quality=0)
        self.assertFalse(again["blog_pick"])
        self.assertLess(abs((score.scoring_time(day) - datetime.datetime.now(score.SH)).total_seconds()), 5)
        self.assertEqual(score.scoring_time("2026-01-01").isoformat(), "2026-01-01T12:00:00+08:00")

    def test_cached_ai_and_github_query(self):
        data = "<rss>" + "".join(f"<item><title>AI</title><link>https://ai.test/{x}</link></item>" for x in range(5)) + "</rss>"
        feed = {"id": "dev", "url": "https://ai.test/feed"}
        cache = {feed["url"]: {"etag": "tag", "last_modified": "when", "body": data}}
        unchanged = collect.urllib.error.HTTPError(feed["url"], 304, "cached", {}, None)
        with mock.patch.object(collect, "_load_sources_yaml", return_value={"ai_feeds": [feed]}), \
             mock.patch.object(collect, "_load_feed_cache", return_value=cache), \
             mock.patch.object(collect, "_save_feed_cache"), \
             mock.patch.object(collect.urllib.request, "urlopen", side_effect=unchanged) as get:
            self.assertEqual(len(collect.ai_release()), 4)
            headers = get.call_args.args[0].headers
            self.assertEqual(headers["If-none-match"], "tag")
            self.assertEqual(headers["If-modified-since"], "when")
        marker = "fixture"
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": marker}), mock.patch.object(collect, "get", return_value="{}") as get:
            collect.gh_search()
            self.assertIn("per_page=60", get.call_args.args[0])
            self.assertIn("stars:>40", collect.urllib.parse.unquote(get.call_args.args[0]))
            self.assertEqual(get.call_args.kwargs["extra_headers"]["Authorization"], f"Bearer {marker}")

    def test_hourly_candidate_identity_and_failure_recovery(self):
        item = collect.it("hn", "42", "Latency report", "https://example.org/42", pick="exploit", match=[])
        keys = []
        with mock.patch.object(collect, "VPS", "offline"), mock.patch.object(collect, "ssh", return_value=("ok", "")) as send:
            for batch in ["2026-12-16T07", "2026-12-16T07", "2026-12-16T13"]:
                collect.push([item], "2026-12-16", batch=batch)
                sig = json.loads(send.call_args.args[1])["signals"][0]
                self.assertEqual(sig["meta"]["batch"], batch)
                keys.append(sig["dedup_key"])
        self.assertEqual(keys[0], keys[1])
        self.assertNotEqual(keys[0], keys[2])
        output = self.tmp_dir / "items-public-2026-12-16T07.json"
        output.write_text("original")
        with mock.patch.object(collect.os, "replace", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                collect._write_json(output, {"items": [item]})
        self.assertEqual(output.read_text(), "original")
        self.assertEqual({p.name for p in self.tmp_dir.iterdir()}, {output.name, "prefs.db"})

    def test_collect_hn_mocked(self):
        fake_top = [101, 102]
        fake_show = [103]
        now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        details = {
            101: {"id": 101, "type": "story", "title": "Fast SQLite Proxy", "url": "https://example.com/sqlite", "score": 80, "descendants": 44, "by": "alice", "time": now_ts},
            102: {"id": 102, "type": "story", "title": "Low score post", "url": "https://example.com/low", "score": 20, "descendants": 2, "by": "bob", "time": now_ts},
            103: {"id": 103, "type": "story", "title": "Show HN: macOS Notch Tool", "url": "https://example.com/notch", "score": 30, "descendants": 18, "by": "carol", "time": now_ts},
        }

        def fake_get(url, *args, **kwargs):
            if "topstories" in url:
                return json.dumps(fake_top)
            if "showstories" in url:
                return json.dumps(fake_show)
            hid = int(url.rsplit("/", 1)[-1].split(".")[0])
            return json.dumps(details[hid])

        with mock.patch.object(collect, "get", side_effect=fake_get):
            items = collect.hn()
        ids = {x["id"] for x in items}
        self.assertEqual(ids, {"hn:101", "hn:103"})

    def test_blog_no_double_key_factor_topic_cap_rust_tag_and_gh_id(self):
        # 1) 纯 rust tag（标题不含 rust）在 score.hard_exclude 与 prefs.hard_block_reason 均可拦截
        rust_item = {"title": "高性能异步调度器发布", "tags": ["rust", "async"], "url": "https://example.com/sched"}
        self.assertEqual(score.hard_exclude(rust_item), "rust")
        self.assertEqual(prefs.hard_block_reason(rust_item), "rust")

        # 2) collect.to_feed_items 产出规范 gh:repo/owner/repo
        gh_items = collect.to_feed_items([
            {"source": "github", "id": "github:trending/org/repoA", "title": "org/repoA", "url": "https://github.com/org/repoA", "summary": "tool", "author": "org", "tags": ["Python"]},
            {"source": "github", "id": "github:new/org/repoB", "title": "org/repoB", "url": "https://github.com/org/repoB", "summary": "tool", "author": "org", "tags": ["Go"]},
        ], "2026-12-09")
        self.assertEqual(gh_items[0]["item_id"], "gh:repo/org/repoA")
        self.assertEqual(gh_items[1]["item_id"], "gh:repo/org/repoB")

        # 3) TOPIC_CAP = 2 生效 + blog 不二次乘 key_factor
        c = prefs.connect(self.db_path)
        try:
            # 给 author=boostblog 点赞使其 key_factor = 1.15
            prefs.add_signal(c, {"source_type": "blog", "action": "like", "item_id": "blog:seed/0", "author": "boostblog", "item_url": "https://boostblog.dev/0"})
        finally:
            c.close()

        dt = "2026-12-09"
        (self.tmp_dir / f"items-{dt}.json").write_text(json.dumps({
            "items": [
                {"source": "x", "id": "t1", "title": "MCP Server 实测 1", "url": "https://x.com/a1/status/1", "topic": "MCP", "summary": "实测降低 40ms 延迟，开源仓库可用。", "likes": 300, "published_at": f"{dt}T09:00:00+08:00"},
                {"source": "x", "id": "t2", "title": "MCP Gateway 实测 2", "url": "https://x.com/a2/status/2", "topic": "MCP", "summary": "实测吞吐提升 3 倍，开源可跑。", "likes": 280, "published_at": f"{dt}T09:00:00+08:00"},
                {"source": "x", "id": "t3", "title": "MCP Router 实测 3", "url": "https://x.com/a3/status/3", "topic": "MCP", "summary": "实测减少 50% token，开源可跑。", "likes": 260, "published_at": f"{dt}T09:00:00+08:00"},
            ]
        }), encoding="utf-8")
        (self.tmp_dir / f"items-public-{dt}.json").write_text(json.dumps({
            "items": [
                # 无 blog_rank，验证 score.total 不被二次乘 key_factor
                {"source": "blog", "id": "blog:boost/1", "title": "生产环境 API 网关排障复盘", "url": "https://boostblog.dev/1", "summary_zh": "实测 40ms 延迟优化与架构取舍。", "author": "boostblog", "published_at": f"{dt}T08:00:00+08:00"},
                {"source": "blog", "id": "blog:other/2", "title": "另一篇同分工程复盘", "url": "https://otherblog.dev/2", "summary_zh": "实测 40ms 延迟优化与架构取舍。", "author": "otherblog", "published_at": f"{dt}T08:00:00+08:00"},
            ]
        }), encoding="utf-8")

        res = score.pick(dt, prefs_db=self.db_path, root=self.tmp_dir, min_quality=20.0)
        self.assertEqual(res["selected_count"], 2)
        self.assertEqual(res["excluded"].get("topic_cap"), 1)
        b_pick = res["blog_pick"][0]
        self.assertEqual(b_pick["id"], "blog:boost/1")
        # 确认 key_factor 只在 score.total 乘过一次（与 det_total * key_factor 一致）
        self.assertAlmostEqual(b_pick["score"]["total"], round(b_pick["score"]["det_total"] * b_pick["key_factor"], 2), places=1)

    def test_news_payload_passthrough_across_collect_score_and_prefs(self):
        feed_rows = collect.to_feed_items([
            {
                "source": "github",
                "id": "github:new/org/cli",
                "title": "org/cli",
                "url": "https://github.com/org/cli",
                "summary": "fast cli",
                "author": "org",
                "language": "TypeScript",
                "stars": 4280,
                "stars_today": 0,
                "tags": ["TypeScript"],
            },
            {
                "source": "hn",
                "id": "hn:999",
                "title": "Show HN: SQLite benchmark",
                "url": "https://example.com/sqlite",
                "summary": "120k qps",
                "author": "kylec",
                "points": 312,
                "comments": 148,
                "discuss": "https://news.ycombinator.com/item?id=999",
            },
            {
                "source": "x",
                "id": "x:plain",
                "title": "plain note",
                "url": "https://x.com/u/status/1",
                "summary": "short",
            },
        ], "2026-12-11")
        self.assertEqual(feed_rows[0]["payload"]["metrics"], {"stars": 4280, "language": "TypeScript"})
        self.assertEqual(feed_rows[1]["payload"]["metrics"], {"points": 312, "comments": 148})
        self.assertEqual(feed_rows[1]["payload"]["discuss"], "https://news.ycombinator.com/item?id=999")
        self.assertNotIn("payload", feed_rows[2])

        row = score._serialize_row({
            "id": "x:42",
            "source": "x",
            "title": "API credits retroactive",
            "url": "https://x.com/OfficialLoganK/status/42",
            "summary": "可直接补领",
            "likes": 1800,
            "retweets": 342,
            "replies": 129,
            "quote": "Retroactive for active plans.",
            "bullets": ["Pro/Ultra 均含", "Studio 内领取"],
            "also": [{"source": "hn", "title": "HN thread", "url": "https://news.ycombinator.com/item?id=42"}],
            "score": {"total": 82.0},
        }, rank=1)
        payloads = score.to_feed_payload({"date": "2026-12-11", "selected": [row], "blog_pick": []})
        p = payloads[0]["payload"]
        self.assertEqual(p["metrics"], {"likes": 1800, "reposts": 342, "replies": 129})
        self.assertEqual(p["quote"], "Retroactive for active plans.")
        self.assertEqual(len(p["bullets"]), 2)
        self.assertEqual(p["also"][0]["url"], "https://news.ycombinator.com/item?id=42")

        # 部分 payload 与顶层扩展字段并存时，ingest_feed_items 不应丢弃顶层字段
        c = prefs.connect(self.db_path)
        try:
            prefs.ingest_feed_items(c, [{
                "item_id": "x:merge-test",
                "channel": "news",
                "source": "x",
                "title": "merge check",
                "summary": "body",
                "url": "https://x.com/u/status/99",
                "payload": {"metrics": {"likes": 50}},
                "quote": "top-level quote",
                "discuss": "https://news.ycombinator.com/item?id=99",
                "date": "2026-12-11",
            }])
            stored = json.loads(c.execute("SELECT payload FROM feed_items WHERE item_id='x:merge-test'").fetchone()[0])
            self.assertEqual(stored["metrics"]["likes"], 50)
            self.assertEqual(stored["quote"], "top-level quote")
            self.assertEqual(stored["discuss"], "https://news.ycombinator.com/item?id=99")

            # 冲突更新与 url_norm 升级传入部分 payload 时，保留既有 metrics 与 discuss/site
            prefs.ingest_feed_items(c, [{
                "item_id": "gh:repo/org/merge",
                "channel": "news",
                "source": "github",
                "title": "org/merge",
                "summary": "raw",
                "url": "https://github.com/org/merge",
                "payload": {"metrics": {"stars": 500, "language": "Python"}, "discuss": "https://news.ycombinator.com/item?id=1", "site": "GitHub"},
                "date": "2026-12-11",
            }])
            prefs.ingest_feed_items(c, [{
                "item_id": "muse:org-merge",
                "channel": "news",
                "source": "github",
                "title": "org/merge 中文标题",
                "summary": "rewritten",
                "url": "https://github.com/org/merge?utm_source=test",
                "muse_scores": {"info_gap": 8.5, "fit_reason": "实用"},
                "payload": {"metrics": {"stars_today": 120}, "quote": "new quote"},
                "date": "2026-12-11",
            }])
            upgraded = json.loads(c.execute("SELECT payload FROM feed_items WHERE item_id='gh:repo/org/merge'").fetchone()[0])
            self.assertEqual(upgraded["metrics"], {"stars": 500, "language": "Python", "stars_today": 120})
            self.assertEqual(upgraded["discuss"], "https://news.ycombinator.com/item?id=1")
            self.assertEqual(upgraded["site"], "GitHub")
            self.assertEqual(upgraded["quote"], "new quote")

            # 顶层 language / read_min / word_count / stars 应规整写入 payload.metrics 而非根级
            prefs.ingest_feed_items(c, [{
                "item_id": "blog:top-metrics",
                "channel": "blog",
                "source": "blog",
                "title": "essay",
                "summary": "deep dive",
                "url": "https://example.com/essay",
                "language": "English",
                "read_min": 7,
                "word_count": 1540,
                "stars": 88,
                "date": "2026-12-11",
            }])
            bm = json.loads(c.execute("SELECT payload FROM feed_items WHERE item_id='blog:top-metrics'").fetchone()[0])
            self.assertEqual(bm["metrics"], {"language": "English", "read_min": 7, "word_count": 1540, "stars": 88})
            for root_k in ("language", "read_min", "word_count", "stars"):
                self.assertNotIn(root_k, bm)

            # 非有限浮点与超大整数在 collect / score / prefs 三层均被剔除且可 allow_nan=False 序列化
            dirty = {
                "source": "x",
                "id": "x:nonfinite",
                "title": "dirty numbers",
                "url": "https://x.com/u/status/777",
                "summary": "body",
                "likes": float("inf"),
                "reposts": float("nan"),
                "retweets": 120,
                "views": 10**400,
                "payload": {"metrics": {"points": float("inf"), "comments": float("nan")}},
            }
            c_clean = collect.to_feed_items([dirty], "2026-12-11")[0]
            self.assertEqual(c_clean["payload"]["metrics"], {"reposts": 120})
            json.dumps(c_clean, allow_nan=False)

            long_url = "https://example.com/articles/" + "a" * 280
            s_clean = score._extract_news_payload({
                **dirty,
                "also": [
                    {"source": "hn", "title": "  ", "url": "javascript:alert(1)"},
                    {"source": "hn", "title": "long valid", "url": long_url},
                ],
            })
            self.assertEqual(s_clean["metrics"], {"reposts": 120})
            self.assertEqual(s_clean["also"][0]["url"], long_url)
            json.dumps(s_clean, allow_nan=False)

            s_drop_also = score._extract_news_payload({
                "payload": {"also": [{"title": "   ", "url": "ftp://bad.example"}]}
            })
            self.assertNotIn("also", s_drop_also)

            prefs.ingest_feed_items(c, [{**dirty, "item_id": "x:nonfinite", "channel": "news", "date": "2026-12-11"}])
            raw_p = c.execute("SELECT payload FROM feed_items WHERE item_id='x:nonfinite'").fetchone()[0]
            parsed_p = json.loads(raw_p)
            self.assertEqual(parsed_p["metrics"], {"reposts": 120})
            json.dumps(parsed_p, allow_nan=False)
        finally:
            c.close()

    def test_collect_blog_skips_read_time_for_short_rss_excerpt(self):
        pub_str = datetime.datetime.now(datetime.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        short_rss = (
            '<?xml version="1.0"?><rss version="2.0"><channel><title>Ex</title><item>'
            '<title>Agent architecture postmortem lessons</title>'
            '<link>https://exblog.dev/p1</link>'
            '<description>' + ("agent latency cache benchmark debugging lesson " * 10) + '</description>'
            f'<pubDate>{pub_str}</pubDate>'
            '</item></channel></rss>'
        )
        feeds = [{"id": "ex", "name": "Ex", "rss": "https://exblog.dev/feed", "topics": ["ai"]}]
        with mock.patch.object(collect, "_blog_feeds", return_value=feeds), \
             mock.patch.object(collect, "_load_feed_cache", return_value={}), \
             mock.patch.object(collect, "_save_feed_cache"), \
             mock.patch.object(collect, "get_cached", return_value=(short_rss, False)), \
             mock.patch.object(collect, "_article_text", return_value=""), \
             mock.patch.object(collect, "blog_relevance_ok", return_value=(True, "ok")):
            picks = collect.blog()
        self.assertEqual(len(picks), 1)
        self.assertNotIn("word_count", picks[0])
        self.assertNotIn("read_min", picks[0])

        full_body = "agent latency cache benchmark debugging lesson " * 80
        with mock.patch.object(collect, "_blog_feeds", return_value=feeds), \
             mock.patch.object(collect, "_load_feed_cache", return_value={}), \
             mock.patch.object(collect, "_save_feed_cache"), \
             mock.patch.object(collect, "get_cached", return_value=(short_rss, False)), \
             mock.patch.object(collect, "_article_text", return_value=full_body), \
             mock.patch.object(collect, "blog_relevance_ok", return_value=(True, "ok")):
            full_picks = collect.blog()
        self.assertEqual(full_picks[0]["word_count"], 480)
        self.assertEqual(full_picks[0]["read_min"], 2)


if __name__ == "__main__":
    unittest.main()
