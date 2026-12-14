#!/usr/bin/env python3
"""design-stage.js 语法、Node 单测以及与后端 design_collab / prefs 默认轨契约一致性测试。"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
STAGE_JS = ROOT / "src" / "daily-portal" / "web" / "design-stage.js"
STAGE_TEST_JS = ROOT / "tests" / "design_stage.test.js"
BIN_DIR = ROOT / "src" / "daily-portal" / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import design_collab as dc  # noqa: E402
import prefs  # noqa: E402

SAMPLE_DEMO = (
    '<div class="demo"><style>'
    ".demo{padding:20px;border-radius:12px;background:#141416;color:#f5f5f7;"
    "box-shadow:0 8px 24px rgba(0,0,0,.25);transition:transform 250ms ease}"
    ".demo:hover{transform:translateY(-2px)}"
    ".demo button{color:#112233;background:#edeef0;padding:8px 12px;border-radius:6px}"
    "</style><button>Expand details</button></div>"
)
SAMPLE_CODE = (
    ".demo {\n"
    "  padding: 20px;\n"
    "  border-radius: 12px;\n"
    "  transition: transform 250ms ease;\n"
    "}\n"
    ".demo:hover { transform: translateY(-2px); }"
)
VALID_PALETTE = ["#123", {"hex": "#f5f5f7", "role": "surface"}, "#fb0"]
VALID_SCALE = [
    {"label": "H1", "size": "24px", "weight": 700, "font": "Inter", "tracking": "-0.02em"},
    {"label": "Body", "size": "16px", "weight": 400, "line_height": "1.5"},
]


class DesignStageJsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if not cls.node:
            raise AssertionError("node runtime is required to test src/daily-portal/web/design-stage.js")

    def test_stage_js_syntax_check(self):
        proc = subprocess.run([self.node, "--check", str(STAGE_JS)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_node_unit_suite_passes(self):
        proc = subprocess.run([self.node, "--test", str(STAGE_TEST_JS)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_frontend_pick_default_track_matches_backend_contract(self):
        """验证 design-stage.js 与 design_collab.default_design_view / prefs.ingest_feed_items 语义完全一致。"""
        base = {
            "channel": "design",
            "date": "2026-12-14",
            "title": "Parity · 焦点",
            "kind": "Web",
            "category": "component",
            "url": "https://21st.dev/r/acme/magnetic-button",
            "params": ["padding:20px", "radius:12px"],
            "poster": "/api/vault/media-file/2026-12-14/ref.png",
            "design_principle": "用局部亮度与微位移提示交互焦点",
        }
        hybrid = {
            "demo_html": SAMPLE_DEMO,
            "code": SAMPLE_CODE,
            "fidelity": "verified",
            "presentation": "hybrid",
            "default_view": "media",
        }
        cases = [
            ("dual_critic_verified", {**hybrid, "category": "layout", "craft_meta": {"mode": "dual_critic", "winner": "grok", "hard_pass": True, "scores": {"final": 84}}}, True),
            ("muse_only_verified", {**hybrid, "category": "interaction", "craft_meta": {"mode": "muse_only", "winner": "muse", "hard_pass": True, "scores": {"final": 75}}}, True),
            ("color_surface_with_demo", {**hybrid, "category": "color_surface", "palette": VALID_PALETTE, "default_view": "token"}, True),
            ("typography_with_demo", {**hybrid, "category": "typography", "type_scale": VALID_SCALE, "default_view": "token"}, True),
            ("color_surface_token_only", {"category": "color_surface", "palette": VALID_PALETTE, "default_view": "media"}, True),
            ("typography_token_only", {"category": "typography", "type_scale": VALID_SCALE, "default_view": "token"}, True),
            ("color_surface_invalid_palette", {"category": "color_surface", "palette": ["#123", "#112233", "#fff"]}, False),
            ("typography_invalid_scale", {"category": "typography", "type_scale": [{"size": "0px"}, {"size": "16px"}]}, False),
            ("app_kind_forced_media", {**hybrid, "kind": "App", "default_view": "demo"}, True),
            ("ios_platform_forced_media", {**hybrid, "platform": "iOS", "default_view": "demo"}, True),
            ("sketch_forced_media", {**hybrid, "fidelity": "sketch", "default_view": "demo"}, False),
            ("reference_only_palette_media", {"category": "color_surface", "palette": VALID_PALETTE, "fidelity": "reference_only", "default_view": "token"}, True),
            ("fidelity_issues_forced_media", {**hybrid, "fidelity_issues": ["horizontal_overflow"], "default_view": "demo"}, False),
            ("media_only_reference", {}, True),
            # P1-2 / P2-3 / P3-1 回归场景（经 prefs 入库后的完整端到端契约对齐）
            (
                "qa0_missing_verification_no_fidelity",
                {
                    "demo_html": SAMPLE_DEMO,
                    "code": SAMPLE_CODE,
                    "presentation": "hybrid",
                    "craft_meta": {"mode": "dual_critic", "scores": {}},
                },
                False,
            ),
            (
                "qa1_media_fallback_empty_scores",
                {
                    "demo_html": SAMPLE_DEMO,
                    "code": SAMPLE_CODE,
                    "presentation": "hybrid",
                    "craft_meta": {"mode": "dual_critic", "winner": "media_fallback", "scores": {}},
                },
                False,
            ),
            (
                "qa1_media_fallback_high_score",
                {
                    **hybrid,
                    "craft_meta": {
                        "mode": "dual_critic",
                        "winner": "media_fallback",
                        "hard_pass": True,
                        "scores": {"final": 92},
                    },
                },
                False,
            ),
            (
                "p2_3_legacy_68_score_verified",
                {
                    **hybrid,
                    "category": "interaction",
                    "default_view": "media",
                    "craft_meta": {"mode": "dual_critic", "winner": "muse", "scores": {"final": 68}},
                },
                False,
            ),
            (
                "p3_1_whitespace_demo_with_palette_token",
                {
                    "category": "color_surface",
                    "demo_html": "   ",
                    "palette": VALID_PALETTE,
                    "craft_meta": {"mode": "dual_critic", "scores": {}},
                },
                True,
            ),
            (
                "compat_scores_hard_pass_and_cm_final",
                {
                    **hybrid,
                    "category": "motion",
                    "craft_meta": {"mode": "muse_only", "winner": "muse", "final": 75, "scores": {"hard_pass": True}},
                },
                True,
            ),
        ]

        c = prefs.connect(":memory:")
        self.addCleanup(c.close)
        batch = []
        for idx, (name, extra, strict) in enumerate(cases):
            raw = {
                **base,
                "item_id": f"design:2026-12-14:parity-{idx}",
                "url": f"https://21st.dev/r/acme/magnetic-button-{idx}",
                **extra,
            }
            res = prefs.ingest_feed_items(c, [raw], strict_design=strict)
            self.assertEqual(res["inserted"], 1, f"{name}: {res}")
            row = c.execute(
                "SELECT item_id, kind, payload FROM feed_items WHERE item_id=?",
                (raw["item_id"],),
            ).fetchone()
            payload = json.loads(row["payload"])
            expected_view = payload["default_view"]
            self.assertEqual(
                expected_view,
                dc.default_design_view({**payload, "kind": row["kind"]}, payload.get("fidelity")),
                name,
            )
            tracks = [{"id": "media", "label": "原站"}]
            if str(payload.get("demo_html") or "").strip():
                tracks.append({"id": "demo", "label": "复刻"})
            if isinstance(payload.get("palette"), list) and payload["palette"]:
                tracks.append({"id": "token", "label": "色板", "kind": "palette"})
            elif isinstance(payload.get("type_scale"), list) and payload["type_scale"]:
                tracks.append({"id": "token", "label": "字阶", "kind": "type"})
            # Feed 嵌套结构与 Vault 顶层结构各校验一次
            feed_item = {"item_id": row["item_id"], "kind": row["kind"], "category": payload["category"], "payload": payload}
            vault_item = {**payload, "element_id": row["item_id"], "platform": payload.get("platform") or row["kind"]}
            batch.append({
                "name": name,
                "expected": expected_view,
                "expected_token_stage": dc.has_token_stage(payload),
                "tracks": tracks,
                "feed_item": feed_item,
                "vault_item": vault_item,
            })

        runner = (
            "const ds = require(process.argv[1]);\n"
            "const cases = JSON.parse(process.argv[2]);\n"
            "const out = cases.map(c => ({\n"
            "  name: c.name,\n"
            "  feed: ds.pickDefaultTrack(c.feed_item, c.tracks),\n"
            "  vault: ds.pickDefaultTrack(c.vault_item, c.tracks),\n"
            "  token_feed: ds.hasValidTokenStage(c.feed_item),\n"
            "  token_vault: ds.hasValidTokenStage(c.vault_item),\n"
            "}));\n"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        proc = subprocess.run(
            [self.node, "-e", runner, str(STAGE_JS), json.dumps(batch, ensure_ascii=False)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        results = json.loads(proc.stdout)
        for case, actual in zip(batch, results):
            with self.subTest(case=case["name"]):
                self.assertEqual(actual["feed"], case["expected"])
                self.assertEqual(actual["vault"], case["expected"])
                self.assertEqual(actual["token_feed"], case["expected_token_stage"])
                self.assertEqual(actual["token_vault"], case["expected_token_stage"])

    def test_raw_and_legacy_payload_parity_with_default_design_view(self):
        """校验未预填 fidelity 或历史已落盘 fidelity=verified 且无 fidelity_issues 时，前后端选轨仍 100% 一致。"""
        media_demo = [{"id": "media", "label": "原站"}, {"id": "demo", "label": "复刻"}]
        all_palette = [*media_demo, {"id": "token", "label": "色板", "kind": "palette"}]
        raw_cases = [
            (
                "qa0_raw_without_fidelity",
                {
                    "kind": "Web",
                    "category": "component",
                    "poster": "/api/vault/media-file/2026-12-14/ref.png",
                    "demo_html": SAMPLE_DEMO,
                    "craft_meta": {"mode": "dual_critic", "scores": {}},
                },
                "verified",
                media_demo,
                "media",
            ),
            (
                "qa1_raw_media_fallback_high_score",
                {
                    "kind": "Web",
                    "category": "interaction",
                    "poster": "/api/vault/media-file/2026-12-14/ref.png",
                    "demo_html": SAMPLE_DEMO,
                    "craft_meta": {
                        "mode": "dual_critic",
                        "winner": "media_fallback",
                        "hard_pass": True,
                        "scores": {"final": 92},
                    },
                },
                "verified",
                media_demo,
                "media",
            ),
            (
                "p2_3_legacy_persisted_verified_score_68",
                {
                    "kind": "Web",
                    "category": "interaction",
                    "poster": "/api/vault/media-file/2026-12-12/ref.png",
                    "demo_html": SAMPLE_DEMO,
                    "fidelity": "verified",
                    "default_view": "media",
                    "craft_meta": {"mode": "dual_critic", "winner": "muse", "scores": {"final": 68}},
                },
                "verified",
                media_demo,
                "media",
            ),
            (
                "p2_3_legacy_persisted_verified_score_68_with_hard_pass",
                {
                    "kind": "Web",
                    "category": "interaction",
                    "poster": "/api/vault/media-file/2026-12-12/ref.png",
                    "demo_html": SAMPLE_DEMO,
                    "fidelity": "verified",
                    "default_view": "media",
                    "craft_meta": {"mode": "dual_critic", "winner": "muse", "hard_pass": True, "scores": {"final": 68}},
                },
                "verified",
                media_demo,
                "media",
            ),
            (
                "p3_1_whitespace_demo_color_surface",
                {
                    "kind": "Web",
                    "category": "color_surface",
                    "poster": "/api/vault/media-file/2026-12-14/ref.png",
                    "demo_html": "   ",
                    "palette": VALID_PALETTE,
                    "fidelity": "verified",
                    "craft_meta": {"mode": "dual_critic", "scores": {}},
                },
                "verified",
                all_palette,
                "token",
            ),
            (
                "verified_muse_only_75_not_regressed",
                {
                    "kind": "Web",
                    "category": "interaction",
                    "poster": "/api/vault/media-file/2026-12-14/ref.png",
                    "demo_html": SAMPLE_DEMO,
                    "fidelity": "verified",
                    "default_view": "media",
                    "craft_meta": {"mode": "muse_only", "winner": "muse", "hard_pass": True, "scores": {"final": 75}},
                },
                "verified",
                media_demo,
                "demo",
            ),
            (
                "verified_without_craft_meta_not_regressed",
                {
                    "kind": "Web",
                    "category": "component",
                    "poster": "/api/vault/media-file/2026-12-14/ref.png",
                    "demo_html": SAMPLE_DEMO,
                    "fidelity": "verified",
                    "default_view": "media",
                },
                "verified",
                media_demo,
                "demo",
            ),
        ]

        batch = []
        for name, item, backend_fid, tracks, expected in raw_cases:
            backend_view = dc.default_design_view(item, backend_fid)
            self.assertEqual(backend_view, expected, name)
            feed_item = {"kind": item["kind"], "category": item["category"], "payload": dict(item)}
            vault_item = {**item, "platform": item["kind"]}
            batch.append({
                "name": name,
                "expected": backend_view,
                "tracks": tracks,
                "feed_item": feed_item,
                "vault_item": vault_item,
            })

        runner = (
            "const ds = require(process.argv[1]);\n"
            "const cases = JSON.parse(process.argv[2]);\n"
            "const out = cases.map(c => ({\n"
            "  name: c.name,\n"
            "  feed: ds.pickDefaultTrack(c.feed_item, c.tracks),\n"
            "  vault: ds.pickDefaultTrack(c.vault_item, c.tracks),\n"
            "}));\n"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        proc = subprocess.run(
            [self.node, "-e", runner, str(STAGE_JS), json.dumps(batch, ensure_ascii=False)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for case, actual in zip(batch, json.loads(proc.stdout)):
            with self.subTest(case=case["name"]):
                self.assertEqual(actual["feed"], case["expected"])
                self.assertEqual(actual["vault"], case["expected"])


if __name__ == "__main__":
    unittest.main()
