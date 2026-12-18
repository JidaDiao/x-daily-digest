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

    def test_v52_catalog_and_per_site_metadata(self):
        candidates = fetch_pool._candidates(self.cfg["sources"])
        apps = [s for s in candidates if s["kind"] == "App"]
        macs = [s for s in candidates if s["group"] == "macos_apps"]
        self.assertGreaterEqual(len(apps), 15)
        self.assertTrue(all(s["capture_mode"] == "media" for s in apps))
        self.assertTrue({"Screenlane", "Page Flows", "Ripplix", "ScreensDesign"} <=
                        {s["name"] for s in apps if s["group"] == "app_curated"})
        self.assertGreaterEqual(len(macs), 32)
        self.assertTrue(all(s["kind"] == "macOS" and "Hero" in s["target_ui"] for s in macs))
        icons = {s["name"] for s in candidates if s.get("subtopic") == "iconography"}
        self.assertGreaterEqual(len(icons), 8)
        self.assertTrue({"Lucide", "SVGL", "Tabler Icons", "Phosphor Icons", "macOSicons"} <= icons)
        self.assertTrue(all(s["capture_mode"] == "demo" for s in candidates if s["group"] == "color_tools"))
        row = dict(self.cfg["sources"]["mobbin"])
        override = fetch_pool._candidates({"mixed": {"kind": "Web", "sites": [row]}})[0]
        self.assertEqual(override["kind"], "App")
        self.assertEqual([override[k] for k in ("weekly_limit", "daily_limit", "batch_limit")], [14, 4, 2])

    def test_v52_mobbin_pressure_and_limits(self):
        def plan(past, today=0, config=None):
            entries = [
                {"date": "2026-12-18", "sites": [f"mobbin.com/screens/{i}" for i in range(past)]},
                {"date": "2026-12-19", "batch": "am", "sites": [f"mobbin.com/flows/{i}" for i in range(today)]},
            ]
            self.history.write_text(json.dumps({"entries": entries}))
            return fetch_pool.recommend_candidates("2026-12-19", history_path=self.history,
                                                   sources_path=config, batch="pm")

        for past in range(6, 11):
            result = plan(past)
            q = result["source_quotas"]["Mobbin"]
            self.assertEqual((q["weekly_used"], q["weekly_limit"], q["daily_limit"], q["batch_limit"]),
                             (past, 14, 4, 2))
            self.assertIsNone(q["excluded_reason"])
            self.assertIn("Mobbin", {s["name"] for s in result["app_candidates"]})
            kinds = Counter(s["sample_sources"][0]["kind"] for s in result["suggested_slots"])
            self.assertEqual(result["warnings"], [])
            self.assertEqual(kinds, {"App": 2, "macOS": 2, "Web": 3})
        self.assertEqual(plan(14)["source_quotas"]["Mobbin"]["excluded_reason"], "weekly_limit")
        self.assertEqual(plan(6, 4)["source_quotas"]["Mobbin"]["excluded_reason"], "daily_limit")
        # 唯一 App 站点且复刻位不足时，不能吞掉 App 保底，也不得突破站点上限。
        self.cfg["sources"].pop("app_curated")
        self.cfg["source_quota"]["min_reproductions"] = 7
        config = self.history.with_name("pressure.yaml")
        config.write_text(yaml.safe_dump(self.cfg))
        for past, today, expected in [(6, 2, 2), (6, 3, 1), (13, 0, 1)]:
            result = plan(past, today, config)
            self.assertEqual(result["source_quotas"]["Mobbin"]["selected"], expected)
            self.assertIn("insufficient_reproductions", result["warnings"])

    def test_v52_history_overlay_and_evening_deficit(self):
        day = "2026-12-19"
        rows = [
            {"date": "2026-12-11", "kinds": ["Web"]},
            {"date": "2026-12-12", "kinds": ["macOS"]},
            {"date": day, "batch": "am", "kinds": ["Web"] * 7},
            {"date": day, "batch": "am", "kinds": ["Web"] * 4 + ["macOS"] * 2,
             "subtopics": ["iconography"], "sites": ["lucide.dev/icons/alarm"]},
        ]
        self.history.write_text(json.dumps({"entries": rows}))
        prefs.ingest_feed_items(self.db_conn, [
            {"date": "2026-12-18", "channel": "design", "title": "Past", "kind": "App", "item_id": "design:past"},
            {"date": day, "channel": "design", "title": "Icon", "kind": "Web",
             "url": "https://lucide.dev/icons/alarm", "payload": {"subtopic": "iconography"}},
            {"date": day, "channel": "design", "title": "Phone", "kind": "App",
             "url": "https://mobbin.com/screens/one", "subtopic": "empty_feedback"},
        ])
        result = fetch_pool.recommend_candidates(day, str(self.db), self.history, batch="pm")
        self.assertEqual(result["today_kind_counts"], {"Web": 4, "macOS": 2, "App": 1})
        self.assertEqual(result["recent_kind_counts"], {"App": 1, "macOS": 1})
        self.assertEqual(result["today_subtopic_counts"], {"iconography": 1, "empty_feedback": 1})
        self.assertEqual(Counter(s["sample_sources"][0]["kind"] for s in result["suggested_slots"]),
                         {"App": 3, "macOS": 1, "Web": 3})

    def test_v52_five_card_batches_use_remaining_day_quota(self):
        day = "2026-12-19"
        for batch, expected in (("am", {"App": 1, "macOS": 1, "Web": 3}),
                                ("pm", {"App": 2, "macOS": 1, "Web": 2})):
            plan = fetch_pool.recommend_candidates(day, history_path=self.history, batch=batch, target=5)
            kinds = [s["sample_sources"][0]["kind"] for s in plan["suggested_slots"]]
            self.assertEqual(plan["warnings"], [])
            self.assertEqual(Counter(kinds), expected)
            if batch == "am":
                self.history.write_text(json.dumps({"entries": [{"date": day, "batch": batch, "kinds": kinds}]}))

    def test_v52_short_batch_and_depleted_pool(self):
        for size in (5, 6, 8):
            plan = fetch_pool.recommend_candidates("2026-12-19", history_path=self.history, batch="am", target=size)
            self.assertEqual(plan["warnings"], [])
            self.assertEqual(plan["kind_quota"]["Web"]["max"], 3 if size == 5 else 4)
            self.assertEqual(plan["kind_quota"]["macOS"]["target"], 1 if size == 5 else 2)
            slots = plan["suggested_slots"]
            self.assertEqual(len(slots), size)
            for focus in ("交互", "界面"):
                self.assertGreaterEqual(sum(s["focus_hint"] in (focus, "兼具") for s in slots), 2 if size == 5 else 3)
        for key in ("mobbin", "app_curated", "macos_apps"):
            del self.cfg["sources"][key]
        config = self.history.with_name("web-only.yaml")
        config.write_text(yaml.safe_dump(self.cfg))
        plan = fetch_pool.recommend_candidates("2026-12-19", sources_path=config, history_path=self.history, batch="am")
        self.assertEqual(len(plan["suggested_slots"]), 4)
        self.assertTrue({"insufficient_app_sources", "insufficient_macos_sources", "web_ratio_exceeded"}
                        <= set(plan["warnings"]))

    def test_v52_rolling_fifteen_days_both_batches(self):
        entries = []
        for offset in range(15):
            day = (datetime.date(2026, 12, 19) + datetime.timedelta(days=offset)).isoformat()
            day_kinds, day_cats, day_subtopics = Counter(), Counter(), Counter()
            for batch in ("am", "pm"):
                self.history.write_text(json.dumps({"entries": entries}))
                plan = fetch_pool.recommend_candidates(day, history_path=self.history, batch=batch, target=7)
                self.assertEqual(plan["warnings"], [], (day, batch))
                slots = plan["suggested_slots"]
                leads = [s["sample_sources"][0] for s in slots]
                kinds = [c["kind"] for c in leads]
                cats = [s["category"] for s in slots]
                subs = [c["subtopic"] for c in leads if c.get("subtopic")]
                self.assertEqual(len(slots), 7)
                self.assertEqual(kinds.count("App"), 2)
                self.assertIn(kinds.count("macOS"), (1, 2))
                self.assertIn(kinds.count("Web"), (3, 4))
                self.assertGreaterEqual(len(set(cats)), 4)
                self.assertLessEqual(max(Counter(cats).values()), 2)
                self.assertGreaterEqual(sum(s["repro_required"] for s in slots), 3)
                self.assertLessEqual(sum(s["focus_hint"] == "兼具" for s in slots), 2)
                for focus in ("交互", "界面"):
                    self.assertGreaterEqual(sum(s["focus_hint"] in (focus, "兼具") for s in slots), 3)
                self.assertTrue(all(c.get("target_ui") for c in leads if c["kind"] == "macOS"))
                self.assertEqual(plan["today_kind_counts"], day_kinds)
                self.assertEqual(plan["today_subtopic_counts"], day_subtopics)
                day_kinds.update(kinds)
                day_cats.update(cats)
                day_subtopics.update(subs)
                entries.append({"date": day, "batch": batch, "sites": [c["url"] for c in leads],
                                "kinds": kinds, "categories": cats, "subtopics": subs})
            self.assertEqual(day_kinds, {"App": 4, "macOS": 3, "Web": 7})
            self.assertGreaterEqual(len(day_cats), 5)
            self.assertLessEqual(max(day_cats.values()), 3)
            self.assertTrue({"card", "color_surface"} <= day_cats.keys())
            self.assertGreaterEqual(day_subtopics["iconography"], 1)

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
