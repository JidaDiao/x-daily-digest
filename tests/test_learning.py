#!/usr/bin/env python3
"""钥匙级偏好学习 v2 与 Schema v6 集成单测。"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "src" / "daily-portal" / "bin"
sys.path.insert(0, str(BIN))
import learning  # noqa: E402
import prefs  # noqa: E402

NOW = 1_800_000_000_000  # ms


def fb(**kw):
    return learning.Feedback(kw, NOW)


class LearningPureV2(unittest.TestCase):
    def test_constants(self):
        self.assertEqual((learning.BOOST_PER, learning.BOOST_CAP, learning.PENALTY_FLOOR), (0.15, 0.65, 0.12))
        self.assertEqual(learning.DISLIKE_WEIGHT, 0.85)
        self.assertEqual(learning.PENALTY_PER, 0.35)

    def test_dislike_specific_repo(self):
        one = fb(disliked=[{"id": "a", "at": NOW, "keys": ["repo:a/b"], "weight": 0.5}])
        self.assertEqual(one.factor(["repo:a/b"]), 0.825)  # 1 - 0.35*0.5
        self.assertEqual(one.factor(["repo:other/x"]), 1.0)

    def test_kw_gated_and_brand_exempt(self):
        d = fb(disliked=[{"id": "a", "at": NOW, "keys": ["kw:scion", "kw:claude", "feed:openai-news", "x:@q"], "weight": 0.85}])
        self.assertEqual(d.factor(["kw:scion"]), 1.0)
        self.assertEqual(d.factor(["feed:openai-news"]), 1.0)
        self.assertEqual(d.factor(["kw:claude"]), 1.0)
        self.assertLess(d.factor(["x:@q"]), 1.0)
        d2 = fb(disliked=[{"id": i, "at": NOW, "keys": ["kw:scion", "kw:claude"], "weight": 0.85} for i in "ab"])
        self.assertLess(d2.factor(["kw:scion"]), 1.0)
        self.assertEqual(d2.factor(["kw:claude"]), 1.0)

    def test_reason_ungated_author_mute_and_not_interested(self):
        # author_mute 单次免门控强降权
        r1 = {
            "id": 1, "source_type": "news", "action": "dislike", "item_id": "x:101",
            "item_url": "https://x.com/spammer/status/101", "author": "spammer",
            "topic": "quantization", "tags": ["quantization"], "ts": NOW,
            "meta": {"reasons": ["author_mute"]},
        }
        _, ev1 = learning.signal_event(r1)
        f1 = fb(disliked=[ev1])
        self.assertLessEqual(f1.factor(["x:@spammer"]), 0.2)

        # not_interested 对细粒度 kw: 单次免门控生效（且量化不再被 BROAD 吞掉）
        r2 = {
            "id": 2, "source_type": "news", "action": "dislike", "item_id": "x:102",
            "item_url": "https://x.com/someone/status/102", "author": "someone",
            "topic": "quantization", "tags": ["topic:quantization"], "ts": NOW,
            "meta": {"reasons": ["not_interested"]},
        }
        _, ev2 = learning.signal_event(r2)
        f2 = fb(disliked=[ev2])
        self.assertLess(f2.factor(["kw:quantization"]), 0.6)

    def test_implicit_quick_skip_gated_and_dwell_boost(self):
        # quick_skip 单次不罚，两次才轻罚
        s1 = {"id": 1, "source_type": "news", "action": "quick_skip", "item_id": "x:201", "item_url": "https://x.com/a1/status/201", "author": "a1", "tags": [], "ts": NOW}
        s2 = {"id": 2, "source_type": "news", "action": "quick_skip", "item_id": "x:202", "item_url": "https://x.com/a1/status/202", "author": "a1", "tags": [], "ts": NOW}
        _, e1 = learning.signal_event(s1)
        _, e2 = learning.signal_event(s2)
        self.assertEqual(fb(disliked=[e1]).factor(["x:@a1"]), 1.0)
        self.assertLess(fb(disliked=[e1, e2]).factor(["x:@a1"]), 1.0)

        # dwell 正向轻加权
        sd = {"id": 3, "source_type": "news", "action": "dwell", "item_id": "x:203", "item_url": "https://x.com/good/status/203", "author": "good", "tags": [], "ts": NOW}
        _, ed = learning.signal_event(sd)
        self.assertGreater(fb(liked=[ed]).factor(["x:@good"]), 1.0)

    def test_dismiss_and_unvote_action_side(self):
        self.assertIsNone(learning.ACTION_SIDE["dismiss"])
        self.assertIsNone(learning.ACTION_SIDE["skip"])
        self.assertIsNone(learning.ACTION_SIDE["read"])
        self.assertIsNone(learning.ACTION_SIDE["unvote"])

    def test_implicit_gradients_and_caps(self):
        for ms, expected in [
            (None, 0.35), (0, 0.15), (3999, 0.15), (4000, 0.25),
            (6000, 0.315), (8000, 0.38), (13000, 0.48), (18000, 0.58),
            (31500, 0.68), (45000, 0.78), (90000, 0.78),
        ]:
            with self.subTest(dwell_ms=ms):
                meta = {} if ms is None else {"dwell_ms": ms}
                self.assertAlmostEqual(learning._implicit_weight("dwell", meta), expected)
        for depth, expected in [(0.49, 0.38), (0.5, 0.46), (1, 0.46)]:
            meta = {"dwell_ms": 8000, "scroll_depth": depth}
            self.assertAlmostEqual(learning._implicit_weight("dwell", meta), expected)
        self.assertEqual(learning._implicit_weight("dwell", {"dwell_ms": 45000, "scroll_depth": 1}), 0.82)
        for ms, expected in [(None, 0.42), (7999, 0.42), (8000, 0.62), (34000, 0.71), (60000, 0.8), (600000, 0.8)]:
            with self.subTest(external_ms=ms):
                meta = {} if ms is None else {"external_ms": ms}
                self.assertAlmostEqual(learning._implicit_weight("open", meta), expected)

    def test_interaction_tiers_and_historical_meta(self):
        for expected, tools in [
            (0.32, ("expand_summary", "expand_note", "zoom_image", "card_scroll", "detail_click")),
            (0.55, ("demo", "video", "expand", "knob", "switch_media", "switch_token", "other", None, [])),
            (0.82, ("copy_ai", "palette_copy")),
        ]:
            for tool in tools:
                with self.subTest(tool=tool):
                    meta = {} if tool is None else {"tool": tool}
                    self.assertEqual(learning._implicit_weight("interact", meta), expected)
        for bad in (True, "bad", {}, [], float("nan"), float("inf")):
            self.assertEqual(learning._implicit_weight("dwell", {"dwell_ms": bad, "scroll_depth": bad}), 0.35)
            self.assertEqual(learning._implicit_weight("open", {"external_ms": bad}), 0.42)

    def _events(self, *signals):
        rows = [{"id": i, "source_type": "news", "item_id": "x:1", "author": "reader", "ts": NOW,
                 **({"action": s} if isinstance(s, str) else s)} for i, s in enumerate(signals)]
        return [event for r in learning.collapse_vote_signals(rows) if (event := learning.signal_event(r))]

    def test_final_vote_supersedes_implicit_and_undo_restores_it(self):
        for vote, side in [
            ("dislike", "disliked"), ({"action": "rate", "value": 2}, "disliked"),
            ("like", "liked"), ("fav", "liked"), ({"action": "rate", "value": 4}, "liked"),
        ]:
            with self.subTest(vote=vote):
                events = self._events("dwell", vote, "open", "interact")
                self.assertEqual([s for s, _ in events], [side])
                self.assertEqual(events[0][1]["weight"], 0.85 if side == "disliked" else 1.0)
        low = {"action": "rate", "value": 1}
        undo_rating = {"action": "unvote", "meta": {"target": "rate"}}
        for history in [("like", "unvote"), ("dislike", "unvote"), (low, undo_rating),
                        (low, {"action": "rate", "value": 3}), ({"action": "like", "meta": {"test": True}},)]:
            self.assertEqual([e["action"] for _, e in self._events("open", *history)], ["open"])
        self.assertEqual([e["action"] for _, e in self._events("open", "dislike", low, undo_rating)], ["dislike"])

    def test_only_subsequent_positive_cancels_quick_skip(self):
        for positive in ("dwell", "open", "interact", "like", "fav", {"action": "rate", "value": 4}):
            with self.subTest(positive=positive):
                events = self._events("quick_skip", positive)
                self.assertEqual([s for s, _ in events], ["liked"])
        events = self._events("open", "quick_skip", "quick_skip", "read", {"action": "rate", "value": 3},
                              {"item_id": "x:2", "action": "dwell"})
        skips = [e for s, e in events if s == "disliked"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["weight"], 0.18)
        self.assertEqual(set(skips[0]["require_gate_keys"]), {"x:@reader"})
        self.assertEqual(fb(disliked=skips * 2).factor(["x:@reader"]), 1)

    def test_implicit_latest_per_action_and_complementary_weights(self):
        events = self._events("dwell", "open", "interact", {"action": "dwell", "meta": '{"dwell_ms": 4000}'})
        self.assertEqual(len(events), 3)
        expected = {"interact": 0.55, "open": 0.42 * 0.4, "dwell": 0.25 * 0.4}
        for _, event in events:
            self.assertAlmostEqual(event["weight"], expected[event["action"]])
        strong = [
            {"action": "open", "meta": {"external_ms": 60000}},
            {"action": "dwell", "meta": {"dwell_ms": 45000}},
            {"action": "interact", "meta": {"tool": "copy_ai", "reasons": ["firsthand"], "_implicit_weight": 99}},
        ]
        self.assertEqual(learning.IMPLICIT_ITEM_CAP, 1.05)
        for order in (strong, reversed(strong)):
            liked = [event for _, event in self._events(*order)]
            self.assertEqual(max(e["weight"] for e in liked), 0.82)
            self.assertAlmostEqual(sum(e["weight"] for e in liked), 1.05)
            self.assertAlmostEqual(fb(liked=liked).boost["x:@reader"], 1.05)

    def test_boost_cap_and_floor(self):
        b = fb(liked=[{"id": f"l{i}", "at": NOW, "keys": ["x:@good", "repo:g/h"], "weight": 1.5} for i in range(4)])
        self.assertEqual(b.factor(["x:@good", "repo:g/h"]), 1.65)
        self.assertEqual(fb(liked=[{"id": "l", "at": NOW, "keys": ["x:@good"]}]).factor(["x:@good"]), 1.15)
        many = fb(
            trashed=[{"id": f"t{i}", "at": NOW, "keys": ["x:@q", "sub:y", "repo:a/b"]} for i in range(5)],
            disliked=[{"id": "d", "at": NOW, "keys": ["x:@q"], "weight": 0.85}],
        )
        self.assertEqual(many.factor(["x:@q", "sub:y", "repo:a/b"]), 0.12)

    def test_design_item_keys(self):
        keys = learning.item_keys({
            "item_id": "design:2026-12-10:raycast",
            "source": "design",
            "url": "https://www.raycast.com",
            "title": "Raycast",
            "author": "Raycast",
            "kind": "macOS",
            "focus": "交互",
            "tags": ["kbd", "command-palette"],
        })
        self.assertIn("design_site:raycast", keys)
        self.assertIn("design_kind:macos", keys)
        self.assertIn("design_focus:ix", keys)
        self.assertIn("design_tag:command-palette", keys)

    def test_item_keys_x_and_repo_and_broad(self):
        keys = learning.item_keys({
            "url": "https://x.com/ufotable/status/1",
            "author": "ufotable",
            "source_type": "news",
            "source": "news",
            "topic": "二次元/ACG",
            "tags": ["topic:二次元/ACG", "src:x"],
            "item_id": "x:1",
        })
        self.assertIn("x:@ufotable", keys)
        self.assertFalse(any(k.startswith("kw:") and "二次元" in k for k in keys))
        self.assertFalse(any(k == "kw:ai" for k in keys))


class PrefsV6Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db = self.tmp.name
        self.c = prefs.connect(self.db)

    def tearDown(self):
        self.c.close()
        if os.path.exists(self.db):
            os.unlink(self.db)

    def _sig(self, **kw):
        d = {"source_type": "news", "action": "dislike", "user": "jidadiao", **kw}
        return prefs.add_signal(self.c, d)

    def test_dismiss_accepted_zero_weight(self):
        r = self._sig(action="dismiss", item_id="x:111", item_url="https://x.com/a/status/111", title="收起", author="a", topic="AI")
        self.assertIn("id", r)
        fb = prefs.feedback_from_db(self.c)
        self.assertEqual(fb.factor(["x:@a"]), 1.0)

    def test_unvote_clears_previous_penalty(self):
        self._sig(
            action="dislike", item_id="x:501", item_url="https://x.com/mistake/status/501",
            title="误踩", author="mistake", meta={"reasons": ["author_mute"]},
        )
        self.assertLess(prefs.item_factor(self.c, {"url": "https://x.com/mistake/status/502", "author": "mistake", "source": "news"})["factor"], 0.3)
        self._sig(action="unvote", item_id="x:501", item_url="https://x.com/mistake/status/501", author="mistake")
        self.assertEqual(prefs.item_factor(self.c, {"url": "https://x.com/mistake/status/502", "author": "mistake", "source": "news"})["factor"], 1.0)

    def test_dislike_anime_and_manual_overlay(self):
        prefs.remember(self.c, "不要再推动画", polarity="avoid", scope="topic", key="anime-hard")
        card = {"url": "https://x.com/someone/status/1", "author": "someone", "source_type": "news", "topic": "二次元/ACG", "title": "新作动画 PV", "item_id": "x:1"}
        info = prefs.item_factor(self.c, card)
        self.assertEqual(info["factor"], learning.PENALTY_FLOOR)
        self.assertTrue(any("anime" in n for n in info["manual"]))

        # 任意新增 manual 记忆通过 tags 自动覆盖
        prefs.remember(self.c, "屏蔽区块链营销", polarity="avoid", scope="topic", key="no-web3", tags=["web3", "空投"])
        c2 = {"url": "https://x.com/foo/status/2", "author": "foo", "source_type": "news", "title": "Web3 空投教程", "tags": ["web3"], "item_id": "x:2"}
        self.assertEqual(prefs.item_factor(self.c, c2)["factor"], learning.PENALTY_FLOOR)

    def test_clear_key_revokes_penalty(self):
        self._sig(action="dislike", item_id="x:55", item_url="https://x.com/badacct/status/55", title="踩", author="badacct")
        self.assertLess(prefs.feedback_from_db(self.c).factor(["x:@badacct"]), 1.0)
        prefs.clear_learned_key(self.c, "x:@badacct", kind="penalty")
        self.assertEqual(prefs.feedback_from_db(self.c).factor(["x:@badacct"]), 1.0)

    def test_preference_brief_and_item_states(self):
        self._sig(action="like", item_id="x:77", item_url="https://x.com/goodone/status/77", title="实测", author="goodone", meta={"date": "2026-12-09", "reasons": ["firsthand"]})
        self._sig(action="dislike", item_id="x:78", item_url="https://x.com/water/status/78", title="水文", author="water", meta={"date": "2026-12-09", "reasons": ["no_info_gap"]})
        self._sig(action="fav", item_id="x:77", item_url="https://x.com/goodone/status/77", title="实测", author="goodone", meta={"date": "2026-12-09"})
        states = prefs.get_item_states(self.c, date="2026-12-09")
        self.assertEqual(states["x:77"]["vote"], "like")
        self.assertTrue(states["x:77"]["fav"])
        self.assertEqual(states["x:78"]["vote"], "dislike")

        brief = prefs.preference_brief(self.c, days=30)
        self.assertEqual(brief["like_reason_counts"]["firsthand"], 1)
        self.assertEqual(brief["dislike_reason_counts"]["no_info_gap"], 1)
        self.assertTrue(any(x["key"] == "x:@goodone" for x in brief["top_liked_keys"]))

    def test_implicit_summary_uses_effective_window_and_distinct_items(self):
        self.assertEqual(prefs.preference_brief(self.c)["implicit_summary"], {
            "dwell_count": 0, "avg_dwell_ms": 0, "interact_count": 0, "open_count": 0,
            "quick_skip_count": 0, "top_engaged_keys": [], "top_skipped_keys": [],
        })
        self._sig(action="dwell", item_id="x:old", author="old", occurred_at="2000-01-01T00:00:00Z")
        self._sig(action="open", item_id="x:test", author="test", meta={"test": True})
        self._sig(action="interact", item_id="x:candidate", meta={"candidate": True})
        self._sig(action="like", item_id="x:explicit", author="explicit")
        self._sig(action="dwell", item_id="x:down", author="down", meta={"dwell_ms": 50000})
        self._sig(action="dislike", item_id="x:down", author="down")
        self._sig(action="quick_skip", item_id="x:back", author="skip")
        for ms in [12000, 16000]:
            self._sig(action="dwell", item_id="x:back", author="back", topic="metrics",
                      meta={"dwell_ms": ms, "checkpoint": True})
        self._sig(action="dwell", item_id="x:second", tags=["topic:metrics"], meta={"dwell_ms": 8000})
        self._sig(action="dwell", item_id="x:legacy")
        self._sig(action="open", item_id="x:back", author="back")
        self._sig(action="interact", item_id="x:back", author="back")
        for iid in ["x:s1", "x:s1", "x:s2"]:
            self._sig(action="quick_skip", item_id=iid, author="skip")
        self._sig(action="quick_skip", item_id="x:s3", author="single")
        # 高频上报不能截断整段统计窗口。
        for _ in range(501):
            prefs.add_signal(self.c, {"source_type": "news", "action": "read"}, commit=False)
        self.c.commit()
        summary = prefs.preference_brief(self.c, days=1)["implicit_summary"]
        self.assertEqual((summary["dwell_count"], summary["avg_dwell_ms"]), (3, 12000))
        self.assertEqual((summary["interact_count"], summary["open_count"], summary["quick_skip_count"]), (1, 1, 3))
        self.assertEqual(summary["top_engaged_keys"], [{"key": "kw:metrics", "count": 2}, {"key": "x:@back", "count": 1}])
        self.assertEqual(summary["top_skipped_keys"], [{"key": "x:@skip", "count": 2}])
        prefs.clear_learned_key(self.c, "x:@skip", kind="penalty")
        self.assertEqual(prefs.preference_brief(self.c)["implicit_summary"]["top_skipped_keys"], [])

    def test_implicit_top_ten_and_aggregate_cap(self):
        for n in range(11):
            self._sig(action="open", item_id=f"x:o{n}", author=f"reader{n}", meta={"external_ms": 60000})
            for i in range(2):
                self._sig(action="quick_skip", item_id=f"x:s{n}-{i}", author=f"skip{n}")
        self._sig(action="interact", item_id="x:o0", author="reader0", topic="metrics", tags=["topic:Metrics"],
                  meta={"tool": "copy_ai", "weight_factor": 2})
        self._sig(action="dwell", item_id="x:o0", author="reader0", meta={"dwell_ms": 45000})
        summary = prefs.preference_brief(self.c)["implicit_summary"]
        self.assertEqual(len(summary["top_engaged_keys"]), 10)
        self.assertEqual(len(summary["top_skipped_keys"]), 10)
        self.assertTrue(all(e["count"] == 2 for e in summary["top_skipped_keys"]))
        self.assertAlmostEqual(prefs.feedback_from_db(self.c).boost["x:@reader0"], 1.05, places=4)
        aggregate, _ = prefs.aggregate(self.c)
        self.assertAlmostEqual(aggregate[("author", "reader0")]["raw"], 1.05)
        self.assertAlmostEqual(aggregate[("topic", "metrics")]["raw"], 0.82)

    def test_preference_brief_with_rate_and_collapsed_reasons(self):
        # 1) rate 信号带 reasons 不能引发 IndexError，且能正确区分正负原因
        self._sig(
            source_type="design", action="rate", value=2,
            item_id="design:2026-12-10:badui", title="Bad UI", author="BadUI",
            meta={"date": "2026-12-10", "reasons": ["generic"]},
        )
        self._sig(
            source_type="design", action="rate", value=5,
            item_id="design:2026-12-10:goodui", title="Good UI", author="GoodUI",
            meta={"date": "2026-12-10", "reasons": ["great_ux"]},
        )
        # 2) dislike(author_mute) 后取消勾选 reasons: []，brief 中不应再计入 author_mute
        self._sig(action="dislike", item_id="x:801", item_url="https://x.com/u801/status/801", author="u801", meta={"reasons": ["author_mute"]})
        self._sig(action="dislike", item_id="x:801", item_url="https://x.com/u801/status/801", author="u801", meta={"reasons": []})
        # 3) dislike(no_info_gap) 后 unvote，brief 中不应再计入 no_info_gap
        self._sig(action="dislike", item_id="x:802", item_url="https://x.com/u802/status/802", author="u802", meta={"reasons": ["no_info_gap"]})
        self._sig(action="unvote", item_id="x:802", item_url="https://x.com/u802/status/802", author="u802")

        brief = prefs.preference_brief(self.c, days=30)
        self.assertEqual(brief["dislike_reason_counts"].get("generic"), 1)
        self.assertEqual(brief["like_reason_counts"].get("great_ux"), 1)
        self.assertNotIn("author_mute", brief["dislike_reason_counts"])
        self.assertNotIn("no_info_gap", brief["dislike_reason_counts"])

    def test_complex_vote_reason_comment_and_rate_state_machine(self):
        # 1) dislike(author_mute) -> 改票 like(无 reasons 键)：严禁把旧 author_mute 挂回
        self._sig(
            action="dislike", item_id="x:901", item_url="https://x.com/flip/status/901",
            author="flip", meta={"date": "2026-12-10", "reasons": ["author_mute"]},
        )
        self._sig(
            action="like", item_id="x:901", item_url="https://x.com/flip/status/901",
            author="flip", meta={"date": "2026-12-10"},
        )
        st = prefs.get_item_states(self.c, item_ids=["x:901"])["x:901"]
        self.assertEqual(st["vote"], "like")
        self.assertEqual(st["reasons"], [])
        self.assertGreaterEqual(prefs.item_factor(self.c, {"url": "https://x.com/flip/status/902", "author": "flip", "source": "news"})["factor"], 1.0)

        # 2) dislike(author_mute) -> 取消勾选 reasons: []：清空原因与强惩罚
        self._sig(
            action="dislike", item_id="x:902", item_url="https://x.com/clear/status/902",
            author="clear", meta={"reasons": ["author_mute"]},
        )
        self._sig(
            action="dislike", item_id="x:902", item_url="https://x.com/clear/status/902",
            author="clear", meta={"reasons": []},
        )
        st2 = prefs.get_item_states(self.c, item_ids=["x:902"])["x:902"]
        self.assertEqual(st2["reasons"], [])
        f_clear = prefs.item_factor(self.c, {"url": "https://x.com/clear/status/903", "author": "clear", "source": "news"})["factor"]
        # 仅剩普通单次 dislike 权重 0.85 -> 1 - 0.35*0.85 = 0.7025（而非 author_mute 的 0.125）
        self.assertGreater(f_clear, 0.65)

        # 3) dislike + comment(vote=dislike) -> unvote：comment 不残留踩权重
        self._sig(action="dislike", item_id="x:903", item_url="https://x.com/cmt1/status/903", author="cmt1")
        self._sig(action="comment", item_id="x:903", item_url="https://x.com/cmt1/status/903", author="cmt1", meta={"note": "不太行", "vote": "dislike"})
        self._sig(action="unvote", item_id="x:903", item_url="https://x.com/cmt1/status/903", author="cmt1")
        self.assertEqual(prefs.item_factor(self.c, {"url": "https://x.com/cmt1/status/904", "author": "cmt1", "source": "news"})["factor"], 1.0)

        # 4) like + comment(vote=like)：不产生双倍加权
        self._sig(action="like", item_id="x:904", item_url="https://x.com/cmt2/status/904", author="cmt2")
        self._sig(action="comment", item_id="x:904", item_url="https://x.com/cmt2/status/904", author="cmt2", meta={"note": "不错", "vote": "like"})
        f_single = prefs.item_factor(self.c, {"url": "https://x.com/cmt2/status/905", "author": "cmt2", "source": "news"})["factor"]
        self.assertAlmostEqual(f_single, 1.15, places=3)

        # 5) rate_reasons 与 vote_reasons 互不串扰
        self._sig(
            source_type="design", action="rate", value=2,
            item_id="design:2026-12-10:sep", author="Sep",
            meta={"reasons": ["generic"]},
        )
        self._sig(
            source_type="design", action="like",
            item_id="design:2026-12-10:sep", author="Sep",
            meta={"reasons": ["great_ux"]},
        )
        st_sep = prefs.get_item_states(self.c, item_ids=["design:2026-12-10:sep"])["design:2026-12-10:sep"]
        self.assertEqual(st_sep["vote_reasons"], ["great_ux"])
        self.assertEqual(st_sep["rate_reasons"], ["generic"])
        self.assertEqual(st_sep["reasons"], ["great_ux"])

    def test_weekly_theme_validation_and_persistence(self):
        t1 = {
            "week": "2026-W50", "name": "纸本", "stance": "米纸底色",
            "elements": ["things-soft-shadow"], "card_style": "editorial-paper",
            "motion": "blur-reveal", "bg_pattern": "paper-grain",
            "vars": {"--bg": "#f5f1e8", "--fg": "#181715"},
        }
        saved = prefs.save_weekly_theme(self.c, t1)
        self.assertEqual(saved["week"], "2026-W50")

        # 元素在 4 周内重复应被拒绝
        t_dup_elem = {
            "week": "2026-W51", "name": "冷灰", "stance": "冷灰实验",
            "elements": ["things-soft-shadow"], "vars": {"--bg": "#0b0d10", "--fg": "#fff"},
        }
        with self.assertRaises(ValueError):
            prefs.save_weekly_theme(self.c, t_dup_elem, strict=True)

        # 非 -- 键 / 危险 vars 值 / 绕过式 custom_css 全部拦截
        bad_themes = [
            {
                "week": "2026-W51", "name": "坏变量键", "stance": "bad",
                "elements": ["e1"], "vars": {"--bg": "#0b0d10", "--fg": "#fff", "color": "red"},
            },
            {
                "week": "2026-W51", "name": "坏变量值", "stance": "bad",
                "elements": ["e2"], "vars": {"--bg": "#0b0d10", "--fg": "#fff;background:red"},
            },
            {
                "week": "2026-W51", "name": "注释绕过", "stance": "bad",
                "elements": ["e3"], "vars": {"--bg": "#0b0d10", "--fg": "#fff"},
                "custom_css": "body { /* comment */ color: red; }",
            },
            {
                "week": "2026-W51", "name": "反斜杠绕过", "stance": "bad",
                "elements": ["e4"], "vars": {"--bg": "#0b0d10", "--fg": "#fff"},
                "custom_css": r"body { \75rl(https://evil); }",
            },
            {
                "week": "2026-W51", "name": "position固定", "stance": "bad",
                "elements": ["e5"], "vars": {"--bg": "#0b0d10", "--fg": "#fff"},
                "custom_css": "body { position: fixed; }",
            },
        ]
        for bt in bad_themes:
            with self.assertRaises(ValueError):
                prefs.save_weekly_theme(self.c, bt, strict=True)

        # 合规新周皮肤通过并激活
        t_ok = {
            "week": "2026-W51", "name": "夜幕实验室", "stance": "深石墨夜间阅读",
            "elements": ["linear-stagger"], "vars": {"--bg": "#0b0d10", "--fg": "#f2f4f8"},
        }
        s2 = prefs.save_weekly_theme(self.c, t_ok, strict=True)
        self.assertTrue(s2["active"])
        self.assertEqual(prefs.get_current_theme(self.c)["week"], "2026-W51")

    def test_v5_to_v6_idempotent_migration(self):
        # 模拟一个 v5 旧库（无 feed_items、CHECK 无 unvote/ai）
        v5_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
        try:
            c0 = sqlite3.connect(v5_db)
            c0.executescript("""
                CREATE TABLE signals(
                 id INTEGER PRIMARY KEY, ts TEXT NOT NULL, user TEXT NOT NULL DEFAULT 'jidadiao',
                 source_type TEXT NOT NULL CHECK(source_type IN ('news','design','github','chat','manual','hf','hn','reddit','linuxdo','dcr','blog')),
                 item_id TEXT, item_url TEXT, title TEXT, topic TEXT, tags TEXT NOT NULL DEFAULT '[]', author TEXT,
                 action TEXT NOT NULL CHECK(action IN ('like','dislike','fav','unfav','read','open','rate','skip','star','bookmark','submit','comment','follow','upvote','dismiss')),
                 value REAL, meta TEXT NOT NULL DEFAULT '{}', dedup_key TEXT UNIQUE, occurred_at TEXT);
                INSERT INTO signals(ts,source_type,item_id,title,author,action) VALUES('2026-11-01T00:00:00Z','news','x:99','旧信号','oldauth','like');
                CREATE TABLE memories(id INTEGER PRIMARY KEY, text TEXT NOT NULL, polarity TEXT NOT NULL, scope TEXT NOT NULL, key TEXT, tags TEXT NOT NULL DEFAULT '[]',
                 confidence REAL NOT NULL DEFAULT 0.5, evidence_count INTEGER NOT NULL DEFAULT 0, first_seen TEXT, last_seen TEXT, half_life_days REAL NOT NULL DEFAULT 14,
                 status TEXT NOT NULL DEFAULT 'active', source TEXT NOT NULL, score REAL, meta TEXT NOT NULL DEFAULT '{}', embedding BLOB, UNIQUE(source,scope,key));
                CREATE TABLE items(item_id TEXT PRIMARY KEY, url TEXT, title TEXT, summary TEXT, tags TEXT NOT NULL DEFAULT '[]', source TEXT, date TEXT, embedding BLOB);
                CREATE TABLE config(k TEXT PRIMARY KEY, v TEXT);
            """)
            c0.commit()
            c0.close()

            c1 = prefs.connect(v5_db)
            try:
                rows = c1.execute("SELECT * FROM signals").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["item_id"], "x:99")
                self.assertEqual(json.loads(c1.execute("SELECT v FROM config WHERE k='schema_version'").fetchone()[0]), prefs.SCHEMA_VERSION)
                # 新动作 unvote 和新来源 ai 可直接写入
                r = prefs.add_signal(c1, {"source_type": "ai", "action": "unvote", "item_id": "ai:post-1", "title": "test"})
                self.assertIn("id", r)
            finally:
                c1.close()
        finally:
            if os.path.exists(v5_db):
                os.unlink(v5_db)


class VpsDbSmoke(unittest.TestCase):
    DB = "/tmp/prefs-vps.db"

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.DB):
            raise unittest.SkipTest("no vps db copy")

    def test_export_learned(self):
        c = prefs.connect(self.DB)
        try:
            out = prefs.learned_keys(c, limit=50)
            self.assertIn("keys", out)
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
