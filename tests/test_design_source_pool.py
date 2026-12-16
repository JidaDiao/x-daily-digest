"""设计选题的只读偏好、配额、旧历史兼容与来源多样性回归。"""
from collections import Counter
import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/design/tools"))
import fetch_pool
import feed_ranker
import prefs


class PoolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.history = Path(tmp.name) / "history.json"
        self.db = Path(tmp.name) / "pool.db"
        self.db_conn = prefs.connect(str(self.db))
        self.addCleanup(self.db_conn.close)
        self.cfg = yaml.safe_load((fetch_pool.DESIGN_ROOT / "sources.yaml").read_text())

    def plan(self, date="2026-12-14", entries=None):
        self.history.write_text(json.dumps({"entries": entries or []}))
        return fetch_pool.recommend_candidates(date, str(self.db), self.history)

    def signal(self, iid, name, action, meta=None, **kw):
        prefs.add_signal(self.db_conn, {
            "item_id": "design:" + iid, "author": name, "source_type": "design",
            "ts": "2026-12-14T01:00:00Z", "action": action, "meta": meta or {}, **kw,
        })

    def test_catalog_and_scope(self):
        sources = self.cfg["sources"]
        rows = [s for g in sources.values() for s in g.get("sites", g.get("apps", [g]))]
        urls = {x["url"].rstrip("/") for x in rows}
        self.assertEqual(len(rows), len(urls))
        self.assertEqual(len(rows), len({x["name"].casefold() for x in rows}))
        self.assertGreater(len(rows), 120)
        self.assertEqual(len(rows), len(self.plan()["source_quotas"]))
        self.assertEqual(sources["mobbin"]["ui_elements_url"], "https://mobbin.com/browse/ios/ui-elements")
        required = """
            mobbin.com 21st.dev/community/components refero.design recent.design
            motion-primitives.com coss.com/ui smoothui.dev animate-ui.com www.cult-ui.com
            www.kibo-ui.com skiper-ui.com reactbits.dev magicui.design ui.aceternity.com base-ui.com uiverse.io
            devouringdetails.com animations.dev www.userinterface.wiki www.uilabs.dev benji.org www.ripplix.com
            nicelydone.club pageflows.com screensdesign.com saasinterface.com growth.design/case-studies
            builtformars.com www.checklist.design lawsofux.com ui-patterns.com layers.to www.cosmos.so
            tweakcn.com www.happyhues.co huemint.com oklch.com leonardocolor.io uicolors.app/generate
            hihayk.github.io/scale www.joshwcomeau.com/shadow-palette www.joshwcomeau.com/gradient-generator
            fontpair.co www.beautifulwebtype.com typescale.com designsystems.surf vercel.com/geist/introduction
            primer.style shopify.dev/docs/api/polaris lucide.dev tabler.io/icons svgl.app
            attio.com www.framer.com spline.design www.lottielab.com obsidian.md heptabase.com
            www.sunsama.com mymind.com readwise.io www.warp.dev www.tldraw.com rows.com www.hey.com
            family.co vercel.com ia.net/writer raindrop.io pitch.com capacities.io www.notion.com/product/calendar
            www.are.na cursor.com
        """.split()
        self.assertFalse({"https://" + u for u in required} - urls)
        for row in rows:
            url = row["url"]
            self.assertRegex(url, r"^https://[a-zA-Z0-9.-]+\.[a-z]+(?:/[^\s]*)?$")
            self.assertNotIn(urlsplit(url).hostname.removeprefix("www."), {"arc.net", "read.cv", "height.app"})
            self.assertIn(row["source_type"], ("directory", "direct", "tool"))
            self.assertEqual(prefs.is_directory_homepage_url(url), row["source_type"] == "directory", url)
        self.assertTrue(all(prefs.directory_host("https://" + u) for u in required[:16]))

    def test_same_day_batch_sums_then_db_overlay(self):
        day = "2026-12-16"
        entries = [
            {"date": day, "batch": "am", "sites": ["21st.dev/r/obsolete"]},
            {"date": day, "batch": "am", "sites": ["21st.dev/r/a", "21st.dev/r/b"], "categories": ["card", "motion"]},
            {"date": day, "batch": "pm", "sites": ["21st.dev/r/c"], "categories": ["motion"]},
        ]
        self.history.write_text(json.dumps({"entries": entries}))
        prefs.ingest_feed_items(self.db_conn, [
            {"date": day, "channel": "design", "title": "Sample " + x, "category": "motion",
             "url": f"https://21st.dev/r/{x}"} for x in ("a", "b")
        ])
        plan = fetch_pool.recommend_candidates(day, str(self.db), self.history, batch="pm", target=6)
        self.assertEqual(plan["source_quotas"]["21st.dev"]["daily_used"], 3)
        self.assertEqual(plan["today_category_counts"]["motion"], 2)
        self.assertEqual(len(plan["suggested_slots"]), 6)
        self.assertNotIn("motion", plan["underrepresented_categories"][:6])
        self.assertTrue(all(s["category"] not in ("card", "motion") for s in plan["suggested_slots"]))
        tomorrow = fetch_pool.recommend_candidates("2026-12-17", str(self.db), self.history, batch="am")
        self.assertEqual(tomorrow["source_quotas"]["21st.dev"]["excluded_reason"], "weekly_limit")
        self.assertEqual(tomorrow["recent_category_counts"]["motion"], 2)
        self.assertEqual(len(tomorrow["suggested_slots"]), 7)
        self.assertLessEqual(sum(s["collab_strategy"] == "dual_bakeoff" for s in tomorrow["suggested_slots"]), 1)
        self.assertEqual(tomorrow["category_quota"]["min_distinct"], 4)
        self.assertEqual(tomorrow["category_quota"]["max_per_category"], 2)

    def test_calendar_boundaries_and_archive_db_overlap(self):
        entries = [
            {"date": "2026-11-13", "sites": ["linear.app"]},
            {"date": "2026-11-14", "sites": ["www.raycast.com/store"]},
            {"date": "2026-12-07", "sites": ["21st.dev/r/old", "refero.design/old"]},
            {"date": "2026-12-08", "sites": ["21st.dev/r/a", "refero.design/page"]},
            {"date": "2026-12-13", "sites": ["21st.dev/r/b"]},
            {"date": "2026-12-14", "sites": ["mobbin.com/screens/old"]},
            {"date": "2026-12-15", "sites": ["linear.app", "refero.design/new"]},
        ]
        prefs.ingest_feed_items(self.db_conn, [
            {"date": "2026-12-08", "channel": "design", "title": "Other", "url": "https://refero.design/page"},
            {"date": "2026-12-12", "channel": "design", "title": "App", "url": "https://mobbin.com/flows/1"},
        ])
        q = self.plan(entries=entries)["source_quotas"]
        self.assertIsNone(q["Linear"]["excluded_reason"])
        self.assertEqual(q["Raycast"]["excluded_reason"], "cooldown")
        self.assertEqual(q["21st.dev"]["weekly_used"], 2)
        self.assertIsNone(q["21st.dev"]["excluded_reason"])
        self.assertEqual(q["Refero"]["weekly_used"], 1)
        self.assertIsNone(q["Refero"]["excluded_reason"])
        self.assertEqual(q["Mobbin"]["weekly_used"], 2)
        self.assertEqual(q["Mobbin"]["excluded_reason"], "daily_limit")

    def test_real_signals_cap_mute_low_rating_poor_repro_and_undo(self):
        for i, action in enumerate(("like", "fav", "rate")):
            self.signal(f"fav{i}", "Sample App", action, item_url=f"https://mobbin.com/screens/{i}",
                        **({"value": 5} if action == "rate" else {}))
        self.signal("poor", "21st.dev", "dislike", {"reasons": ["poor_repro"]})
        self.signal("poor2", "21st.dev", "rate", {"reasons": ["poor_repro"]}, value=1)
        self.signal("low", "Refero", "rate", value=2)
        self.signal("mute", "Recent.design", "dislike", {"reasons": ["author_mute"]})
        self.signal("linear", "Linear", "like")
        with mock.patch.object(prefs, "connect", side_effect=AssertionError("不得初始化数据库")):
            r = self.plan()
        q = r["source_quotas"]
        self.assertEqual(q["Mobbin"]["weekly_limit"], 6)
        self.assertEqual(q["Mobbin"]["daily_limit"], 3)
        self.assertEqual(q["Mobbin"]["selected"], 3)
        self.assertEqual(r["candidates_by_category"]["component"][0]["name"], "Mobbin")
        self.assertEqual(q["Linear"]["weekly_limit"], 1)
        self.assertEqual(q["21st.dev"]["preference_score"], 0)
        self.assertEqual(q["21st.dev"]["weekly_limit"], 3)
        self.assertEqual(len(r["poor_repro_rework"]), 2)
        self.assertLess(q["Refero"]["preference_score"], 0)
        self.assertEqual(q["Refero"]["weekly_limit"], 1)
        self.assertEqual(q["Recent.design"]["excluded_reason"], "avoided")
        self.assertNotIn("Recent.design", {x["name"] for x in r["web_candidates"]})
        self.signal("mute", "Recent.design", "unvote")
        r = self.plan(entries=[{"date": "2026-12-14", "sites": ["mobbin.com/screens/a"]},
                                {"date": "2026-12-12", "sites": ["mobbin.com/screens/b", "mobbin.com/screens/c"]}])
        self.assertEqual(r["source_quotas"]["Mobbin"]["selected"], 2)
        self.assertIsNone(r["source_quotas"]["Recent.design"]["excluded_reason"])

    def test_category_tags_blacklist_and_infeasible_quota(self):
        self.signal("interest", "App", "like", {"category": "motion"}, tags=["iconography"])
        q = self.plan()["source_quotas"]
        self.assertGreater(q["Phosphor Icons"]["preference_score"], 0)
        self.assertGreater(q["Easing.dev"]["preference_score"], 0)
        self.cfg["source_quota"]["blacklist"] = ["21st.dev", "design_site:refero", "Recent.design"]
        self.cfg["sources"] = {"web_curated": self.cfg["sources"]["web_curated"]}
        config = self.history.with_name("test.yaml")
        config.write_text(yaml.safe_dump(self.cfg))
        r = fetch_pool.recommend_candidates("2026-12-14", sources_path=config, history_path=self.history)
        self.assertIn("insufficient_sources", r["warnings"])
        self.assertEqual(len(r["suggested_slots"]), 3)
        for site in self.cfg["sources"]["web_curated"]["sites"]:
            if site["name"] in ("21st.dev", "Refero", "Recent.design"):
                self.assertEqual(r["source_quotas"][site["name"]]["weekly_limit"], 0)

    def test_rolling_exploration_and_reproduction_with_history(self):
        entries = []
        seen = set()
        for offset in range(15):
            date = (datetime.date(2026, 12, 14) + datetime.timedelta(days=offset)).isoformat()
            plan = self.plan(date, entries)
            slots = plan["suggested_slots"]
            self.assertEqual(plan["warnings"], [], date)
            if not offset:
                self.assertEqual(slots, self.plan(date, entries)["suggested_slots"])
            leads = [slot["sample_sources"][0] for slot in slots]
            self.assertEqual(len(slots), 14)
            self.assertEqual(len({urlsplit(c["url"]).hostname for c in leads}), 14)
            self.assertLessEqual(max(Counter(c["group"] for c in leads).values()), 3)
            self.assertGreaterEqual(len({s["category"] for s in slots}), 5)
            self.assertGreaterEqual(sum(s["exploration"] for s in slots), 2)
            self.assertGreaterEqual(sum(s["repro_required"] for s in slots), 4)
            for slot, lead in zip(slots, leads):
                self.assertEqual(slot["source_type"], lead["source_type"])
                self.assertEqual(slot["repro_required"], slot["capture_mode"] in ("hybrid", "demo"))
                if lead["source_type"] != "directory" or slot["exploration"]:
                    self.assertNotIn(lead["url"], seen)
                seen.add(lead["url"])
            entries.append({"date": date, "sites": [x["url"] for x in leads],
                            "categories": [s["category"] for s in slots]})

    def test_ranker_caps_domain_even_with_mixed_authors_and_replay(self):
        items = [
            {"channel": "design", "url": f"https://{host}/r/{idx}", "score": 100 - idx,
             "author": f"Author {idx}", "category": "layout" if idx % 2 else "motion"}
            for idx, host in enumerate(["21st.dev", "www.21st.dev", "21st.dev", "refero.design", "linear.app"])
        ]
        picked = feed_ranker._interleave_and_diversify(items, "design", 5)
        hosts = [prefs.design_url_parts(it["url"])[0] for it in picked]
        self.assertEqual(hosts.count("21st.dev"), 2)
        self.assertTrue(all(a != b for a, b in zip(hosts, hosts[1:])))
        self.assertEqual(feed_ranker._interleave_and_diversify(items[:2], "design", 2, picked), [])


if __name__ == "__main__":
    unittest.main()
