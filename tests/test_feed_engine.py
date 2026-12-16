#!/usr/bin/env python3
"""持久内容池与抖音式实时推荐引擎测试。"""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "src" / "daily-portal" / "bin"
sys.path.insert(0, str(BIN))
import feed_ranker  # noqa: E402
import prefs  # noqa: E402


class FeedEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.c = prefs.connect(self.tmp.name)

    def tearDown(self):
        self.c.close()
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_blog_day_uses_shanghai_ingestion_time_and_independent_week(self):
        now = datetime.datetime.now(prefs.SH)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        def stamp(dt):
            return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        for n, when in enumerate((start, start - datetime.timedelta(seconds=1),
                                  now - datetime.timedelta(days=6), now - datetime.timedelta(days=8), start)):
            self.c.execute(
                "INSERT INTO feed_items(item_id, channel, source, title, date, author, url_norm, ingested_at, status) "
                "VALUES(?, 'blog', 'blog', 'blog', '2026-01-01', ?, ?, ?, ?)",
                (f"blog:{n}", f"Author{n}", f"https://www.blog{n}.test/post", stamp(when),
                 "filtered" if n == 4 else "active"))
        result = prefs.recent_pushed(self.c, days=2)
        self.assertEqual(result["item_ids"], {"blog:0", "blog:1"})
        self.assertEqual(result["blog_today_count"], 1)
        self.assertEqual(result["blog_recent_sites"], {f"blog{n}.test" for n in range(3)} |
                                                     {f"author{n}" for n in range(3)})

    def test_large_pool_recall_and_lightweight_category_peek(self):
        c = self.c
        c.execute("DROP INDEX fi_chan_stat_ing")
        prefs.migrate(c)
        prefs.ingest_feed_items(c, [
            {"channel": "design", "title": "Card", "category": "card", "item_id": "design:one",
             "payload": {"demo_html": "x" * 50000}},
            {"channel": "blog", "title": "Post", "item_id": "blog:one"},
        ])
        c.execute("UPDATE feed_items SET ingested_at='2026-12-11T00:00:00Z'")
        c.executemany("INSERT INTO feed_items(item_id,channel,source,title,ingested_at) "
                      "VALUES(?,'news','hn','new','2026-12-12T00:00:00Z')",
                      [(f"hn:{i}",) for i in range(500)])
        trace = []
        c.set_trace_callback(trace.append)
        items = feed_ranker.rank_feed(c)["items"]
        self.assertEqual({i["channel"] for i in items}, {"news", "blog", "design"})
        self.assertEqual(sum("SELECT * FROM signals" in q for q in trace), 1)
        self.assertEqual(sum("FROM memories" in q for q in trace), 1)
        sql = next(q for q in trace if "UNION ALL" in q)
        plan = [row[-1] for row in c.execute("EXPLAIN QUERY PLAN " + sql)]
        self.assertEqual(sum("fi_chan_stat_ing" in step for step in plan), 3)
        trace.clear()
        self.assertEqual(feed_ranker.peek_feed(c)["unseen_count"], 502)
        self.assertEqual(feed_ranker.peek_feed(c, "design", category="card")["unseen_count"], 1)
        for cat in ("typography", "unknown"):
            self.assertEqual(feed_ranker.peek_feed(c, "design", category=cat)["unseen_count"], 0)
        self.assertFalse(any("SELECT f.*" in q or "SELECT * FROM signals" in q for q in trace))
        cat_query = next(q for q in trace if "fi_design_category" in q)
        self.assertTrue(any("fi_design_category" in step[-1] for step in c.execute("EXPLAIN QUERY PLAN " + cat_query)))
        self.assertEqual(feed_ranker.rank_feed(c, exclude_ids={f"hn:{i}" for i in range(499)})["unseen_remaining"], 0)
        self.assertEqual(feed_ranker.rank_feed(c, "news", exclude_ids={f"hn:{i}" for i in range(499)})["items"][0]["item_id"], "hn:499")

    def test_ingest_filters_slop_and_dedupes(self):
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        items = [
            {"item_id": "x:1", "channel": "news", "source": "x", "title": "新模型降价 50%", "url": "https://x.com/a/status/1?utm_source=abc", "author": "a", "event_cluster": "price-cut", "base_score": 70, "published_at": now_iso},
            {"item_id": "x:2", "channel": "news", "source": "x", "title": "同一条带追踪参数", "url": "https://x.com/a/status/1", "author": "a", "base_score": 68, "published_at": now_iso},
            {"item_id": "x:3", "channel": "news", "source": "x", "title": "同事件不同人发", "url": "https://x.com/b/status/3", "author": "b", "event_cluster": "price-cut", "base_score": 65, "published_at": now_iso},
            {"item_id": "x:4", "channel": "news", "source": "x", "title": "十月番剧定档 PV", "url": "https://x.com/c/status/4", "author": "c", "topic": "二次元/ACG", "base_score": 80, "published_at": now_iso},
            {"item_id": "x:5", "channel": "news", "source": "x", "title": "AI 凑数水文", "url": "https://x.com/d/status/5", "author": "d", "muse_scores": {"slop_risk": 8.5}, "base_score": 85, "published_at": now_iso},
        ]
        res = prefs.ingest_feed_items(self.c, items)
        self.assertEqual(res["inserted"], 1)
        self.assertEqual(res["duplicates"], 2)
        self.assertEqual(res["filtered"], 2)

    def test_realtime_rerank_after_dislike_and_like(self):
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        items = [
            {"item_id": "x:bad1", "channel": "news", "source": "x", "title": "营销号文章 1", "url": "https://x.com/spam/status/1", "author": "spam", "base_score": 82, "published_at": now_iso},
            {"item_id": "x:bad2", "channel": "news", "source": "x", "title": "营销号文章 2", "url": "https://x.com/spam/status/2", "author": "spam", "base_score": 81, "published_at": now_iso},
            {"item_id": "x:good1", "channel": "news", "source": "x", "title": "硬核实测 1", "url": "https://x.com/realdev/status/1", "author": "realdev", "base_score": 62, "published_at": now_iso},
            {"item_id": "x:good2", "channel": "news", "source": "x", "title": "硬核实测 2", "url": "https://x.com/realdev/status/2", "author": "realdev", "base_score": 61, "published_at": now_iso},
            {"item_id": "x:mid1", "channel": "news", "source": "x", "title": "普通工具", "url": "https://x.com/other/status/1", "author": "other", "base_score": 63, "published_at": now_iso},
        ]
        prefs.ingest_feed_items(self.c, items)

        # 用户对 bad1 点了 author_mute 踩，对 good1 点了赞
        prefs.add_signal(self.c, {
            "source_type": "news", "action": "dislike", "item_id": "x:bad1",
            "item_url": "https://x.com/spam/status/1", "author": "spam",
            "meta": {"reasons": ["author_mute"]},
        })
        prefs.add_signal(self.c, {
            "source_type": "news", "action": "like", "item_id": "x:good1",
            "item_url": "https://x.com/realdev/status/1", "author": "realdev",
            "meta": {"reasons": ["firsthand"]},
        })

        feed = feed_ranker.rank_feed(self.c, channel="news", limit=8)
        ids = [it["item_id"] for it in feed["items"]]
        # bad1 已踩不再出现；good1 已在 add_signal 记为 seen_count=1 所以未刷池里以 good2 为首、bad2 掉到最后
        self.assertNotIn("x:bad1", ids)
        self.assertEqual(ids[0], "x:good2")
        self.assertEqual(ids[-1], "x:bad2")
        bad2 = next(it for it in feed["items"] if it["item_id"] == "x:bad2")
        self.assertLess(bad2["key_factor"], 0.3)

    def test_implicit_rerank_after_skip_revisit_and_vote(self):
        prefs.ingest_feed_items(self.c, [
            {"item_id": "x:target", "channel": "news", "source": "x", "author": "reader",
             "url": "https://x.com/reader/status/10", "title": "同作者新文", "base_score": 70},
        ])

        def signal(item_id, action, **meta):
            prefs.add_signal(self.c, {"source_type": "news", "item_id": item_id, "author": "reader",
                                      "action": action, "meta": meta})
            return feed_ranker.rank_feed(self.c, channel="news")["items"][0]["key_factor"]

        self.assertEqual(signal("x:a", "quick_skip"), 1.0)
        self.assertEqual(signal("x:a", "quick_skip"), 1.0)
        self.assertAlmostEqual(signal("x:b", "quick_skip"), 1 - 0.35 * 0.36, places=4)
        self.assertAlmostEqual(signal("x:a", "dwell", dwell_ms=8000), 1 + 0.15 * 0.38, places=4)
        self.assertAlmostEqual(signal("x:a", "open", external_ms=60000), 1 + 0.15 * (0.8 + 0.38 * 0.4), places=4)
        self.assertAlmostEqual(signal("x:a", "interact", tool="copy_ai"), 1 + 0.15 * 1.05, places=4)
        self.assertEqual(signal("x:a", "like"), 1.15)
        self.assertLess(signal("x:a", "dislike"), 1.0)
        self.assertNotIn("x:@reader", prefs.feedback_from_db(self.c).boost)

    def test_checkpoint_only_advances_dwell_across_reopen(self):
        sig = {"source_type": "news", "item_id": "x:checkpoint"}
        prefs.add_signal(self.c, {**sig, "action": "read", "meta": {"dwell_ms": 2300}})
        self.c.execute("UPDATE user_impressions SET last_seen_at='2000-01-01T00:00:00Z'")
        before = dict(self.c.execute("SELECT * FROM user_impressions").fetchone())
        for ms in (12000, 22000, 12000):
            prefs.add_signal(self.c, {**sig, "action": "dwell", "meta": {"dwell_ms": ms, "checkpoint": True}})
        self.c.close()
        self.c = prefs.connect(self.tmp.name)
        after = dict(self.c.execute("SELECT * FROM user_impressions").fetchone())
        self.assertEqual(after, {**before, "max_dwell_ms": 22000})
        prefs.add_signal(self.c, {**sig, "action": "open", "meta": {"checkpoint": False}})
        row = self.c.execute("SELECT seen_count, max_dwell_ms, opened FROM user_impressions").fetchone()
        self.assertEqual(tuple(row), (2, 22000, 1))

    def test_all_channel_interleaves_design_and_blog_and_seen_replay(self):
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        batch = []
        for i in range(6):
            batch.append({
                "item_id": f"x:n{i}", "channel": "news", "source": "x",
                "title": f"资讯 {i}", "url": f"https://x.com/u{i}/status/{i}", "author": f"u{i}",
                "base_score": 70 - i, "published_at": now_iso,
            })
        for i in range(3):
            batch.append({
                "item_id": f"design:2026-12-10:d{i}", "channel": "design", "source": "design",
                "kind": "Web" if i != 1 else "macOS", "focus": "交互",
                "title": f"设计 {i}", "url": f"https://example{i}.com", "author": f"Studio{i}",
                "base_score": 68 - i, "published_at": now_iso,
            })
        batch.append({
            "item_id": "blog:fomoxx/post-1", "channel": "blog", "source": "blog",
            "title": "深度复盘博客", "url": "https://fomoxx.com/post-1", "author": "fomoxx",
            "base_score": 66, "published_at": now_iso,
        })
        prefs.ingest_feed_items(self.c, batch)

        page1 = feed_ranker.rank_feed(self.c, channel="all", limit=6)
        channels = [x["channel"] for x in page1["items"]]
        self.assertIn("design", channels)
        self.assertIn("blog", channels)

        # 全部标记曝光后，默认 rank_feed 返回空，include_seen=True 返回遗珠回放
        for it in batch:
            prefs.record_impression(self.c, it["item_id"], dwell_ms=3000)
        empty = feed_ranker.rank_feed(self.c, channel="all", limit=6, include_seen=False)
        self.assertEqual(len(empty["items"]), 0)
        replay = feed_ranker.rank_feed(self.c, channel="all", limit=6, include_seen=True)
        self.assertEqual(len(replay["items"]), 6)
        self.assertTrue(all(x["seen_replay"] for x in replay["items"]))

        # 收藏列表测试
        prefs.add_signal(self.c, {"source_type": "design", "action": "fav", "item_id": "design:2026-12-10:d0", "title": "设计 0"})
        favs = feed_ranker.list_favorites(self.c)
        self.assertEqual(len(favs), 1)
        self.assertEqual(favs[0]["item_id"], "design:2026-12-10:d0")

    def test_read_impression_prevents_repeat_and_exact_has_more(self):
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        batch = [
            {"item_id": f"x:r{i}", "channel": "news", "source": "x", "title": f"条目 {i}", "url": f"https://x.com/u{i}/status/{i}", "author": f"u{i}", "base_score": 70 - i, "published_at": now_iso}
            for i in range(4)
        ]
        prefs.ingest_feed_items(self.c, batch)

        # 模拟 1.5s-8s 停留触发的零权重 read 信号
        prefs.add_signal(self.c, {"source_type": "news", "action": "read", "item_id": "x:r0", "author": "u0", "meta": {"dwell_ms": 3200}})
        # seen_count=1，不再出现在未刷流中，且不产生偏好权重
        f1 = feed_ranker.rank_feed(self.c, channel="news", limit=8)
        self.assertNotIn("x:r0", [x["item_id"] for x in f1["items"]])
        self.assertEqual(prefs.item_factor(self.c, {"url": "https://x.com/u0/status/99", "author": "u0", "source": "news"})["factor"], 1.0)

        # 全部已刷后测试 include_seen=True 的精确 has_more
        for i in range(1, 4):
            prefs.add_signal(self.c, {"source_type": "news", "action": "read", "item_id": f"x:r{i}", "author": f"u{i}", "meta": {"dwell_ms": 2500}})
        p1 = feed_ranker.rank_feed(self.c, channel="news", limit=2, include_seen=True)
        self.assertEqual(len(p1["items"]), 2)
        self.assertTrue(p1["has_more"])
        p2 = feed_ranker.rank_feed(self.c, channel="news", limit=2, exclude_ids=[x["item_id"] for x in p1["items"]], include_seen=True)
        self.assertEqual(len(p2["items"]), 2)
        self.assertFalse(p2["has_more"])

    def test_design_downgrade_removes_favorite_and_muse_upgrade_on_url(self):
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        # 1) fallback 入库（无 muse_scores 且带非法 javascript: URL 应被过滤）
        res1 = prefs.ingest_feed_items(self.c, [
            {"item_id": "gh:repo/org/tool", "channel": "news", "source": "github", "title": "org/tool", "url": "https://github.com/org/tool?utm_source=x", "base_score": 55, "published_at": now_iso},
            {"item_id": "x:xss", "channel": "news", "source": "x", "title": "XSS", "url": "javascript:alert(1)", "base_score": 60, "published_at": now_iso},
            {"item_id": "design:2026-12-10:dstar", "channel": "design", "source": "design", "kind": "Web", "focus": "交互", "title": "Star Test", "url": "https://star.test", "base_score": 70, "published_at": now_iso},
        ])
        self.assertEqual(res1["inserted"], 3)
        xss_row = self.c.execute("SELECT url FROM feed_items WHERE item_id='x:xss'").fetchone()
        self.assertIsNone(xss_row["url"])

        # 2) Muse 带同 url_norm + 非空 muse_scores 再次入库：应原地升级而非丢弃
        res2 = prefs.ingest_feed_items(self.c, [
            {
                "item_id": "muse:custom-1", "channel": "news", "source": "github",
                "title": "中文升级标题", "summary": "中文深度摘要",
                "url": "https://github.com/org/tool",
                "event_cluster": "Org-Tool-Release",
                "muse_scores": {"info_gap": 8.5, "actionability": 8.0, "relevance": 9.0, "slop_risk": 1.0},
                "base_score": 82, "published_at": now_iso,
            }
        ])
        self.assertEqual(res2["updated"], 1)
        self.assertEqual(res2["duplicates"], 0)
        up = self.c.execute("SELECT title, summary, event_cluster, muse_scores FROM feed_items WHERE item_id='gh:repo/org/tool'").fetchone()
        self.assertEqual(up["title"], "中文升级标题")
        self.assertEqual(up["summary"], "中文深度摘要")
        self.assertEqual(up["event_cluster"], "org-tool-release")

        # 3) 设计项 5 星自动进收藏，降到 2 星后移出收藏且不再出现在推荐流
        prefs.add_signal(self.c, {"source_type": "design", "action": "rate", "value": 5, "item_id": "design:2026-12-10:dstar", "title": "Star Test"})
        self.assertEqual(len(feed_ranker.list_favorites(self.c)), 1)
        prefs.add_signal(self.c, {"source_type": "design", "action": "rate", "value": 2, "item_id": "design:2026-12-10:dstar", "title": "Star Test"})
        self.assertEqual(len(feed_ranker.list_favorites(self.c)), 0)
        df = feed_ranker.rank_feed(self.c, channel="design", limit=8)
        self.assertNotIn("design:2026-12-10:dstar", [x["item_id"] for x in df["items"]])


if __name__ == "__main__":
    unittest.main()
