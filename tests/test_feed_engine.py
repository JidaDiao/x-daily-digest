#!/usr/bin/env python3
"""持久内容池与抖音式实时推荐引擎测试。"""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_v52_platform_window_in_design_all_and_replay(self):
        designs = [
            {"channel": "design", "kind": kind, "category": "card", "score": 90 - i,
             "url": f"https://source{i}.test", "author": f"Designer {i}", "_explore_cand": i == 4}
            for i, kind in enumerate(["Web"] * 6 + ["App", "macOS"])
        ]
        news = [{"channel": "news", "score": 100, "author": f"Writer {i}"} for i in range(16)]
        for channel in ("design", "all"):
            for mixed in (False, True):
                with self.subTest(channel=channel, mixed=mixed):
                    pool = [dict(x) for x in (designs if mixed else designs[:6])]
                    if channel == "all":
                        pool.extend(dict(n) for n in news)
                    result = feed_ranker._interleave_and_diversify(pool, channel, len(pool))
                    self.assertEqual(len(result), len(pool))
                    kinds = [it["kind"] for it in result if it["channel"] == "design"]
                    expected = ["Web", "Web", "App", "Web", "Web", "macOS", "Web", "Web"]
                    self.assertEqual(kinds, expected if mixed else ["Web"] * 6)
        previous = [designs[0], news[0], {**designs[1], "kind": "web"}, news[1]]
        # 只看设计位，跨 seen 回放接续。首选其他平台若来源已满，仍不可突破上限。
        replay = feed_ranker._interleave_and_diversify(designs[2:], "all", 1, previous)
        self.assertEqual(replay[0]["kind"], "App")
        capped = [{**d, "author": designs[6]["author"]} if d["channel"] == "design" else d for d in previous]
        replay = feed_ranker._interleave_and_diversify(designs[2:], "design", 1, capped)
        self.assertEqual(replay[0]["kind"], "macOS")

    @staticmethod
    def _design(i, kind, score, category="card"):
        return {"item_id": f"design:{i}", "channel": "design", "source": "design", "kind": kind,
                "title": f"Card {i}", "category": category, "url": f"https://site{i}.test",
                "author": f"Designer {i}", "base_score": score}

    def test_rank_feed_retains_platform_before_diversifying(self):
        items = [self._design(i, kind, 96 - i) for i, kind in enumerate(["Web"] * 4 + ["App", "macOS"])]
        self.assertEqual(prefs.ingest_feed_items(self.c, items)["inserted"], 6)
        for channel in ("design", "all"):
            result = feed_ranker.rank_feed(self.c, channel=channel, limit=6)
            self.assertEqual([i["kind"] for i in result["items"]], ["Web", "Web", "App", "Web", "Web", "macOS"])

    def test_platform_choice_preserves_category(self):
        prefs.ingest_feed_items(self.c, [
            self._design(0, "Web", 98), self._design(1, "Web", 97, "motion"),
            self._design(2, "App", 94), self._design(3, "macOS", 93, "navigation"),
        ])
        items = feed_ranker.rank_feed(self.c, channel="design", limit=4)["items"]
        self.assertEqual((items[2]["kind"], items[2]["category"]), ("macOS", "navigation"))

    def test_category_relaxes_before_platform_and_recovers_for_web_only(self):
        pool = [
            {"channel": "design", "kind": "Web", "category": "card", "score": 98},
            {"channel": "design", "kind": "Web", "category": "motion", "score": 97},
            {"channel": "design", "kind": "Web", "category": "card", "score": 96},
            {"channel": "design", "kind": "Web", "category": "navigation", "score": 95},
        ]
        app = {"channel": "design", "kind": "App", "category": "card", "score": 50}
        for candidates, expected in ((pool + [app], 50), (pool, 95)):
            picked = feed_ranker._interleave_and_diversify(candidates, "design", 3)
            self.assertEqual(picked[2]["score"], expected)

    def test_platform_choice_preserves_exploration(self):
        prefs.ingest_feed_items(self.c, [
            self._design(0, "App", 99, "layout"), self._design(1, "macOS", 98, "component"),
            self._design(2, "Web", 97), self._design(3, "Web", 96, "motion"),
            self._design(4, "App", 95, "interaction"), self._design(5, "macOS", 70, "navigation"),
        ])

        def score(row, *args):
            return row["base_score"], {"factor": 1, "why": []}, row["kind"] == "macOS"

        with mock.patch.object(feed_ranker, "_score_row", score):
            items = feed_ranker.rank_feed(self.c, channel="design", limit=5)["items"]
        self.assertEqual([i["kind"] for i in items[2:]], ["Web", "Web", "macOS"])
        self.assertTrue(items[4]["explore"])

    def test_all_platform_choice_preserves_author_and_cluster_cooldown(self):
        for field in ("author", "event_cluster"):
            with self.subTest(field=field):
                pool = [{"channel": "news", "score": 100, "author": f"Writer {i}"} for i in range(6)]
                pool.extend([
                    {"channel": "design", "kind": "Web", "score": 95},
                    {"channel": "design", "kind": "Web", "score": 94, field: "OtherAuthor"},
                    {"channel": "design", "kind": "App", "score": 93, field: "OtherAuthor"},
                    {"channel": "design", "kind": "macOS", "score": 92, field: "FreshAuthor"},
                ])
                items = feed_ranker._interleave_and_diversify(pool, "all", 9)
                self.assertEqual([items[i]["kind"] for i in (2, 5, 8)], ["Web", "Web", "macOS"])

    def test_platform_window_across_ordered_pages_and_seen_replay(self):
        cards = [self._design(i, "Web", 90 - i) for i in range(3)] + [self._design(3, "App", 40)]
        prefs.ingest_feed_items(self.c, cards)
        for channel in ("design", "all"):
            with self.subTest(channel=channel):
                first = feed_ranker.rank_feed(self.c, channel, limit=2, exclude_ids=[])["items"]
                self.assertEqual([it["kind"] for it in first], ["Web", "Web"])
                ids = [it["item_id"] for it in first]
                second = feed_ranker.rank_feed(self.c, channel, limit=2, exclude_ids=ids)["items"]
                self.assertEqual([it["kind"] for it in second], ["App", "Web"])
        prefs.ingest_feed_items(self.c, [self._design(4, "macOS", 30),
                                         {"item_id": "news:1", "channel": "news", "title": "One"}])
        # 同一批 ID 的顺序决定窗口，资讯与失效 ID 不占设计位。无序集合只做排除。
        w0, w1 = cards[0]["item_id"], cards[1]["item_id"]
        for exclude, expected in [
            (("design:4", w0, "news:1", w1, "missing"), "App"),
            ((w0, w1, "design:4", "news:1", "missing"), "Web"),
            ({w0, w1, "missing"}, "Web"),
        ]:
            page = feed_ranker.rank_feed(self.c, "design", limit=1, exclude_ids=exclude)
            self.assertEqual(page["items"][0]["kind"], expected, exclude)

        # 前页一张 Web + 本页一张未读 Web，或前页两张 Web 后直接进入回看。
        for i in (2, 3, 4):
            prefs.record_impression(self.c, f"design:{i}", dwell_ms=3000)
        for exclude in ([w0], [w0, w1]):
            page = feed_ranker.rank_feed(self.c, "design", exclude_ids=exclude, include_seen=True)
            replay = [it for it in page["items"] if it["seen_replay"]]
            self.assertEqual(replay[0]["kind"], "App")

    def test_default_pages_diversify_until_alternatives_run_out(self):
        cards = [self._design(i, "Web", 90 - i) for i in range(12)]
        news = [{"item_id": f"news:{i}", "channel": "news", "title": f"News {i}",
                 "author": f"Writer {i}", "base_score": 99} for i in range(24)]
        prefs.ingest_feed_items(self.c, cards + news)
        for extra in (0, 6):
            if extra:
                prefs.ingest_feed_items(self.c, [self._design(12 + i, k, 40 - i)
                                                 for i, k in enumerate(["App"] * 3 + ["macOS"] * 3)])
            for channel in ("design", "all"):
                with self.subTest(channel=channel, extra=extra):
                    ids, kinds = [], []
                    total = len(cards) + extra + (len(news) if channel == "all" else 0)
                    while len(ids) < total:
                        page = feed_ranker.rank_feed(self.c, channel, exclude_ids=ids)["items"]
                        self.assertEqual(len(page), min(8, total - len(ids)))
                        ids.extend(it["item_id"] for it in page)
                        kinds.extend(it["kind"] for it in page if it["channel"] == "design")
                    self.assertEqual(len(set(ids)), total)
                    self.assertEqual(kinds.count("Web"), 12)
                    if extra:
                        self.assertNotIn("WWW", "".join(k[0] for k in kinds))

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
