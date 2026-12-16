#!/usr/bin/env python3
"""Muse × Grok 双模型协同状态机、熔断器、盲评裁判与 /api/collab/* 鉴权测试。"""
from __future__ import annotations

import datetime
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = ROOT / "src" / "daily-portal" / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import api  # noqa: E402
import design_collab as dc  # noqa: E402
import prefs  # noqa: E402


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


def _call_api(method: str, path: str, body=None, token: str | None = None):
    hdrs = {"Host": "127.0.0.1:9090", "User-Agent": "Mozilla/5.0 Test"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    raw_body = b""
    if body is not None:
        raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        hdrs["Content-Length"] = str(len(raw_body))
    req = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
    sock = _MemSock(req.encode("utf-8") + raw_body)
    api.H(sock, ("127.0.0.1", 50001), _DummyServer())
    h_bytes, _, b_bytes = sock._w.getvalue().partition(b"\r\n\r\n")
    code = int(h_bytes.decode("latin1").splitlines()[0].split(" ", 2)[1])
    return code, json.loads(b_bytes.decode("utf-8"))


def _scores(val: float) -> dict[str, float]:
    return {k: val for k in dc.RUBRIC_WEIGHTS}


class DesignCollabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dd-collab-test-"))
        self.db_path = self.tmp / "prefs.db"
        self.c = prefs.connect(str(self.db_path))
        self.t0 = datetime.datetime(2026, 12, 12, 2, 0, tzinfo=datetime.timezone.utc)  # 10:00 CST

    def tearDown(self):
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_failure_classification_and_circuit_lifecycle(self):
        # invalid_output 不触发熔断
        st = dc.report_provider_outcome(self.c, "grok", ok=False, message="invalid json format", now_utc=self.t0)
        self.assertEqual(st["classified_failure"], "grok_invalid_output")
        self.assertEqual(st["state"], "closed")
        self.assertEqual(st["consecutive_failures"], 0)

        # timeout 第 3 次才打开 2 小时熔断
        for i in (1, 2):
            st = dc.report_provider_outcome(self.c, "grok", ok=False, message="request timed out", now_utc=self.t0)
            self.assertEqual(st["state"], "closed")
            self.assertEqual(st["consecutive_failures"], i)
        st = dc.report_provider_outcome(self.c, "grok", ok=False, message="request timed out", now_utc=self.t0)
        self.assertEqual(st["state"], "open")
        self.assertEqual(st["cooldown_until"], "2026-12-12T04:00:00Z")

        # 冷却到期转 half_open，失败重开，再次到期成功复位 closed
        t_after = self.t0 + datetime.timedelta(hours=2, minutes=1)
        st_half = dc.provider_status(self.c, "grok", now_utc=t_after)
        self.assertEqual(st_half["state"], "half_open")
        st_reopen = dc.report_provider_outcome(self.c, "grok", ok=False, error_code="offline", now_utc=t_after)
        self.assertEqual(st_reopen["state"], "open")

        t_ok = t_after + datetime.timedelta(hours=2, minutes=1)
        st_ok = dc.report_provider_outcome(self.c, "grok", ok=True, now_utc=t_ok)
        self.assertEqual(st_ok["state"], "closed")
        self.assertEqual(st_ok["consecutive_failures"], 0)

        # 429 瞬时限流连续 2 次熔断
        st_r1 = dc.report_provider_outcome(self.c, "grok", ok=False, http_status=429, message="too many requests", now_utc=t_ok)
        self.assertEqual(st_r1["classified_failure"], "grok_rate_limited")
        self.assertEqual(st_r1["state"], "closed")
        st_r2 = dc.report_provider_outcome(self.c, "grok", ok=False, http_status=429, message="too many requests", now_utc=t_ok)
        self.assertEqual(st_r2["state"], "open")

        # quota_exhausted 立即熔断至次日 00:00 CST (2026-12-12T16:00:00Z)
        dc.report_provider_outcome(self.c, "grok", action="reset", now_utc=self.t0)
        st_q = dc.report_provider_outcome(self.c, "grok", ok=False, http_status=402, message="quota exceeded", now_utc=self.t0)
        self.assertEqual(st_q["classified_failure"], "grok_quota_exhausted")
        self.assertEqual(st_q["state"], "open")
        self.assertEqual(st_q["cooldown_until"], "2026-12-12T16:00:00Z")

    def test_budget_upgrade_and_batch_job_identity(self):
        self.assertEqual(dc.P0_RESERVED_CALLS, 8)
        self.assertEqual(dc.DEFAULT_DAILY_BUDGET, int(os.getenv("DAILY_GROK_BUDGET") or 40))
        dc.report_provider_outcome(self.c, "grok", action="configure", daily_budget=25, now_utc=self.t0)
        with mock.patch.dict(os.environ, DAILY_GROK_BUDGET="25"):
            self.assertEqual(dc.provider_status(self.c, now_utc=self.t0)["daily_budget"], 25)
        with mock.patch.dict(os.environ, DAILY_GROK_BUDGET="40"), mock.patch.object(dc, "DEFAULT_DAILY_BUDGET", 40):
            self.assertEqual(dc.provider_status(self.c, now_utc=self.t0)["daily_budget"], 40)
            self.assertEqual(self.c.execute("SELECT daily_budget FROM collab_provider_state").fetchone()[0], 25)
            dc.report_provider_outcome(self.c, "grok", ok=True, now_utc=self.t0)
            self.assertEqual(self.c.execute("SELECT daily_budget FROM collab_provider_state").fetchone()[0], 40)
        for target in ["2026-12-16-am", "2026-12-16-pm", "2026-12-16T12", "2026-12-16T12"]:
            job = dc.create_or_update_job(self.c, {"task_type": "news_review", "target_id": target}, now_utc=self.t0)
            self.assertEqual(job["job_id"], "news_review:" + target)
        self.assertEqual(self.c.execute("SELECT count(*) FROM design_collab_jobs").fetchone()[0], 3)

    def test_p0_budget_reservation_and_degrade_routing(self):
        dc.report_provider_outcome(self.c, "grok", action="configure", daily_budget=9, now_utc=self.t0)
        dc.report_provider_outcome(self.c, "grok", ok=True, now_utc=self.t0)  # 剩 8 次（恰好 P0 保留线）

        j_p3 = dc.create_or_update_job(self.c, {"task_type": "news_review", "target_id": "2026-12-12"}, now_utc=self.t0)
        self.assertEqual(j_p3["strategy"], "muse_only")
        self.assertEqual(j_p3["degraded_reason"], "grok_budget_reserved")
        self.assertFalse(j_p3["needs_grok_backfill"])

        j_p2 = dc.create_or_update_job(self.c, {"task_type": "design_enrich", "target_id": "batch-1"}, now_utc=self.t0)
        self.assertEqual(j_p2["strategy"], "muse_only")
        self.assertTrue(j_p2["needs_grok_backfill"])

        j_p0 = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:dub", "requested_strategy": "dual_bakeoff"}, now_utc=self.t0)
        self.assertEqual(j_p0["strategy"], "dual_bakeoff")
        self.assertEqual(j_p0["assignee"], "grok")

    def test_dual_bakeoff_blinding_weighting_and_hard_gate(self):
        job = dc.create_or_update_job(
            self.c,
            {
                "task_type": "design_craft",
                "target_id": "design:2026-12-12:raycast",
                "requested_strategy": "dual_bakeoff",
                "evidence": {"crop": "/api/vault/media-file/2026-12-12/rc.png", "category": "interaction"},
            },
            now_utc=self.t0,
        )
        jid = job["job_id"]
        dc.submit_stage(self.c, jid, "spec", "grok", {"reproducible": True}, now_utc=self.t0)
        dc.submit_stage(self.c, jid, "muse_draft", "muse", {"demo_html": "<style></style>m"}, now_utc=self.t0)
        dc.submit_stage(self.c, jid, "grok_draft", "grok", {"demo_html": "<style></style>g"}, now_utc=self.t0)

        # 盲评视图与非终态读取均隐藏真实署名
        self.assertNotIn("blind_map", job["rubric"])
        blind = dc.get_job(self.c, jid, blind_for="muse")
        self.assertIn("blind_candidates", blind)
        self.assertNotIn("muse_artifact", blind)
        self.assertNotIn("blind_map", blind.get("rubric") or {})
        self.assertEqual(set(blind["blind_candidates"].keys()), {"A", "B"})

        # 非盲评键（直接提交 grok/muse）在 dual_bakeoff 下必须被拒绝
        with self.assertRaises(ValueError):
            dc.submit_stage(self.c, jid, "muse_critic", "muse", {"candidate": "grok", "scores": _scores(9.0)}, now_utc=self.t0)

        # 从数据库读取内部 blind_map 提交互评（grok=9.0 对方 / 8.0 自评 → llm=87，obj=80 → 0.35*80 + 0.65*87 = 84.6）
        raw_rubric = json.loads(self.c.execute("SELECT rubric_json FROM design_collab_jobs WHERE job_id=?", (jid,)).fetchone()[0])
        bmap = raw_rubric["blind_map"]
        slot_of = {owner: slot for slot, owner in bmap.items()}
        dc.submit_stage(self.c, jid, "metrics", "system", {"candidate": slot_of["grok"], "hard_pass": True, "objective_score": 80}, now_utc=self.t0)
        dc.submit_stage(self.c, jid, "metrics", "system", {"candidate": slot_of["muse"], "hard_pass": False, "objective_score": 92}, now_utc=self.t0)
        dc.submit_stage(self.c, jid, "muse_critic", "muse", {"candidates": {slot_of["grok"]: {"scores": _scores(9.0)}, slot_of["muse"]: {"scores": _scores(10.0)}}}, now_utc=self.t0)
        # 仅单方评完时不应提前进入 reviewed
        mid = dc.get_job(self.c, jid)
        self.assertNotEqual(mid["stage"], "reviewed")
        dc.submit_stage(self.c, jid, "grok_critic", "grok", {"candidates": {slot_of["grok"]: {"scores": _scores(8.0)}, slot_of["muse"]: {"scores": _scores(9.5)}}}, now_utc=self.t0)

        fin = dc.submit_stage(self.c, jid, "finalize", "system", {"category": "interaction"}, now_utc=self.t0)
        self.assertEqual(fin["stage"], "finalized")
        self.assertEqual(fin["winner"], "grok")
        self.assertEqual(fin["final_score"], 84.6)
        self.assertEqual(fin["fidelity"], "verified")
        self.assertEqual(fin["default_view"], "demo")
        # hard_pass=False 的 muse 即使分数被吹到 10 也被压到 <=45
        self.assertLessEqual(fin["craft_meta"]["scores"]["muse"], 45.0)

    def test_dual_critic_keeps_better_draft_and_thresholds(self):
        # 修订版硬失败，保留原初稿。未达到双模型验真阈值时仍为草图。
        j = dc.create_or_update_job(
            self.c,
            {"task_type": "design_craft", "target_id": "design:2026-12-12:card1", "evidence": {"poster": "x.png", "category": "motion"}},
            now_utc=self.t0,
        )
        dc.submit_stage(self.c, j["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": 70}}, now_utc=self.t0)
        dc.submit_stage(
            self.c, j["job_id"], "grok_critic", "grok",
            {"candidate": "muse", "scores": _scores(7.0), "revised_artifact": {"demo_html": "broken"}, "revised_metrics": {"hard_pass": False, "objective_score": 30}},
            now_utc=self.t0,
        )
        fin = dc.submit_stage(self.c, j["job_id"], "finalize", "system", {"category": "motion"}, now_utc=self.t0)
        self.assertEqual(fin["winner"], "muse")
        self.assertEqual(fin["default_view"], "media")
        self.assertEqual(fin["fidelity"], "sketch")

        # < 60 有实拍退 pure media
        j2 = dc.create_or_update_job(
            self.c,
            {"task_type": "design_craft", "target_id": "design:2026-12-12:card2", "evidence": {"poster": "x.png", "category": "motion"}},
            now_utc=self.t0,
        )
        dc.submit_stage(self.c, j2["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": 50}}, now_utc=self.t0)
        dc.submit_stage(self.c, j2["job_id"], "grok_critic", "grok", {"candidate": "muse", "scores": _scores(5.0)}, now_utc=self.t0)
        fin2 = dc.submit_stage(self.c, j2["job_id"], "finalize", "system", {"category": "motion"}, now_utc=self.t0)
        self.assertEqual(fin2["winner"], "media_fallback")
        self.assertEqual(fin2["fidelity"], "reference_only")

        # spec 诚实判定 reproducible=False 直接退纯 media
        j3 = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:webgl", "evidence": {"poster": "x.png"}}, now_utc=self.t0)
        fin3 = dc.submit_stage(self.c, j3["job_id"], "spec", "grok", {"reproducible": False, "unreproducible_reason": "WebGL fluid"}, now_utc=self.t0)
        self.assertEqual(fin3["stage"], "finalized")
        self.assertEqual(fin3["winner"], "media_fallback")

    def test_midflight_degrade_muse_only_gates_and_scorecard(self):
        # 降级保留补审标记，已验真候选优先展示复刻。
        j1 = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:d1", "evidence": {"crop": "a.png"}}, now_utc=self.t0)
        deg = dc.submit_stage(self.c, j1["job_id"], "spec", "system", degrade=True, error_info={"http_status": 402, "message": "额度已用完"}, now_utc=self.t0)
        self.assertEqual(deg["strategy"], "muse_only")
        self.assertEqual(deg["degraded_reason"], "grok_quota_exhausted")
        dc.submit_stage(self.c, j1["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": 90}}, now_utc=self.t0)
        fin1 = dc.submit_stage(self.c, j1["job_id"], "finalize", "system", {"category": "interaction"}, now_utc=self.t0)
        self.assertEqual(fin1["stage"], "degraded_finalized")
        self.assertEqual(fin1["default_view"], "demo")
        self.assertTrue(fin1["rubric"]["craft_meta"]["hard_pass"])
        self.assertTrue(fin1["needs_grok_backfill"])

        # 无实拍也按同一单模型阈值判断，低分没有可回退的素材。
        j_low = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:d2"}, now_utc=self.t0)
        dc.submit_stage(self.c, j_low["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": 74}}, now_utc=self.t0)
        self.assertEqual(dc.submit_stage(self.c, j_low["job_id"], "finalize", "system", {}, now_utc=self.t0)["stage"], "failed")

        j_ok = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:d3"}, now_utc=self.t0)
        dc.submit_stage(self.c, j_ok["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": 75}}, now_utc=self.t0)
        self.assertEqual(dc.submit_stage(self.c, j_ok["job_id"], "finalize", "system", {}, now_utc=self.t0)["default_view"], "demo")

        # 关联 poor_repro 统计进 model_scorecard
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:d1", "meta": {"reasons": ["poor_repro"]}})
        sc = dc.model_scorecard(self.c, days=30, now_utc=self.t0)
        self.assertEqual(sc["grok"]["state"], "open")
        self.assertEqual(sc["poor_repro_by_winner"].get("muse"), 1)
        self.assertGreaterEqual(sc["pending_backfill"], 2)

    def test_craft_default_view_and_timeout_contract(self):
        cases = [
            ({"kind": "Web", "category": "card"}, 75, "verified", "demo"),
            ({"kind": "Web", "category": "layout"}, 74.9, "sketch", "media"),
            ({"platform": "iOS"}, 96, "verified", "media"),
            ({"kind": "App"}, 98, "verified", "media"),
            ({"category": "color_surface", "palette": ["#123", "#456", "#789"]}, None, "verified", "token"),
            ({"category": "typography", "type_scale": [{"size": "16px"}, {"size": "24px"}]}, None, "verified", "token"),
        ]
        for n, (evidence, score, fidelity, view) in enumerate(cases):
            with self.subTest(n=n):
                j = dc.create_or_update_job(self.c, {
                    "target_id": f"design:view-{n}", "strategy": "muse_only", "evidence": {**evidence, "crop": "ref.png"},
                }, now_utc=self.t0)
                self.assertEqual(j["grok_timeouts_seconds"], {
                    "blueprint": 180, "batch_review": 180, "visual_critic": 180, "generation": 210,
                })
                if score:
                    dc.submit_stage(self.c, j["job_id"], "muse_draft", "muse", {
                        "demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": score},
                    }, now_utc=self.t0)
                result = dc.submit_stage(self.c, j["job_id"], "finalize", "system", {}, now_utc=self.t0)
                self.assertEqual((result["fidelity"], result["default_view"]), (fidelity, view))

    def test_collab_http_requires_full_token(self):
        with mock.patch.object(api, "TOKEN", "admin-tok"), mock.patch.object(api, "VAULT_TOKEN", "ro-tok"), mock.patch.object(api, "pdb", lambda: prefs.connect(str(self.db_path))):
            for tok in (None, "ro-tok"):
                self.assertEqual(_call_api("GET", "/api/collab/status", token=tok)[0], 401)
                self.assertEqual(_call_api("POST", "/api/collab/jobs", body={"target_id": "x"}, token=tok)[0], 401)
            code, st = _call_api("GET", "/api/collab/status", token="admin-tok")
            self.assertEqual(code, 200)
            self.assertEqual(st["grok"]["state"], "closed")
            code, cr = _call_api("POST", "/api/collab/jobs", body={"task_type": "design_craft", "target_id": "design:2026-12-12:http1"}, token="admin-tok")
            self.assertEqual(code, 200)
            self.assertEqual(cr["job"]["strategy"], "dual_critic")

            # 未显式传 ok:false 但带 status:"quota_exhausted" 时必须触发熔断而非复位
            code_q, pq = _call_api("POST", "/api/collab/provider/grok/report", body={"status": "quota_exhausted", "error_code": "quota_exhausted"}, token="admin-tok")
            self.assertEqual(code_q, 200)
            self.assertEqual(pq["provider"]["state"], "open")

    def test_half_open_single_probe_budget_and_invalid_output_reopen(self):
        # P1 在剩余 == 8 时也应被 P0 保留线降级
        dc.report_provider_outcome(self.c, "grok", action="configure", daily_budget=9, now_utc=self.t0)
        dc.report_provider_outcome(self.c, "grok", ok=True, now_utc=self.t0)
        j_p1 = dc.create_or_update_job(self.c, {"task_type": "weekly_theme", "target_id": "2026-W52", "priority": 1}, now_utc=self.t0)
        self.assertEqual(j_p1["strategy"], "muse_only")
        self.assertEqual(j_p1["degraded_reason"], "grok_budget_reserved")

        # 触发 2h 熔断，冷却到期后仅允许 1 个 half_open 探针，第 2 个并发任务降级
        dc.report_provider_outcome(self.c, "grok", action="configure", daily_budget=25, now_utc=self.t0)
        for _ in range(3):
            dc.report_provider_outcome(self.c, "grok", ok=False, message="request timed out", now_utc=self.t0)
        t_half = self.t0 + datetime.timedelta(hours=2, minutes=1)
        p_probe = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:probe1"}, now_utc=t_half)
        p_second = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:probe2"}, now_utc=t_half)
        self.assertEqual(p_probe["strategy"], "dual_critic")
        self.assertEqual(p_second["strategy"], "muse_only")

        # half_open 期间出现 grok_invalid_output 应重新打开 2h 熔断并释放租约
        reopen = dc.report_provider_outcome(self.c, "grok", ok=False, message="invalid json format", now_utc=t_half)
        self.assertEqual(reopen["state"], "open")

        # 冷却到期但今日预算已耗尽时，half_open 不得放行
        t_half2 = t_half + datetime.timedelta(hours=2, minutes=1)
        cur_calls = dc.provider_status(self.c, "grok", now_utc=t_half2)["daily_calls"]
        dc.report_provider_outcome(self.c, "grok", action="configure", daily_budget=cur_calls, now_utc=t_half2)
        p_zero = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:probe3"}, now_utc=t_half2)
        self.assertEqual(p_zero["strategy"], "muse_only")

    def test_job_idempotency_stage_guards_and_scorecard_parity(self):
        # create_or_update_job 默认幂等，仅 force=True 才重置
        j = dc.create_or_update_job(self.c, {"job_id": "job:idem", "task_type": "design_craft", "target_id": "design:2026-12-12:idem"}, now_utc=self.t0)
        dc.submit_stage(self.c, j["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>v1", "metrics": {"hard_pass": True, "objective_score": 88}}, now_utc=self.t0)
        j_again = dc.create_or_update_job(self.c, {"job_id": "job:idem", "task_type": "design_craft", "target_id": "design:2026-12-12:idem"}, now_utc=self.t0)
        self.assertEqual(j_again["stage"], "draft_done")
        # 跨 target_id 复用同一 job_id 拒绝
        with self.assertRaises(ValueError):
            dc.create_or_update_job(self.c, {"job_id": "job:idem", "task_type": "design_craft", "target_id": "design:2026-12-12:other"}, now_utc=self.t0)
        # dual_critic 零评审 finalize 不得判胜（无实拍直接 failed / rejected）
        j_norev = dc.create_or_update_job(self.c, {"job_id": "job:norev", "task_type": "design_craft", "target_id": "design:2026-12-12:norev"}, now_utc=self.t0)
        dc.submit_stage(self.c, j_norev["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>v1", "metrics": {"hard_pass": True, "objective_score": 95}}, now_utc=self.t0)
        fin_norev = dc.submit_stage(self.c, j_norev["job_id"], "finalize", "system", {}, now_utc=self.t0)
        self.assertEqual(fin_norev["stage"], "failed")
        self.assertIsNone(fin_norev["winner"])
        self.assertEqual(fin_norev["fidelity"], "rejected")
        # 错误 actor 提交 stage 应拒绝
        with self.assertRaises(ValueError):
            dc.submit_stage(self.c, j["job_id"], "grok_critic", "muse", {"candidate": "muse", "scores": _scores(9.0)}, now_utc=self.t0)
        # 正常评完终态后锁定，禁止继续 submit
        dc.submit_stage(self.c, j["job_id"], "grok_critic", "grok", {"candidate": "muse", "scores": _scores(8.5)}, now_utc=self.t0)
        fin = dc.submit_stage(self.c, j["job_id"], "finalize", "system", {"category": "motion"}, now_utc=self.t0)
        self.assertEqual(fin["stage"], "finalized")
        with self.assertRaises(ValueError):
            dc.submit_stage(self.c, j["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>v2"}, now_utc=self.t0)
        # force=True 可重置
        j_reset = dc.create_or_update_job(self.c, {"job_id": "job:idem", "task_type": "design_craft", "target_id": "design:2026-12-12:idem", "force": True}, now_utc=self.t0)
        self.assertEqual(j_reset["stage"], "evidence_ready")

        # spec.reproducible=False 且无参考图时直接 failed
        j_nr = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:noref"}, now_utc=self.t0)
        fin_nr = dc.submit_stage(self.c, j_nr["job_id"], "spec", "grok", {"reproducible": False, "unreproducible_reason": "shader"}, now_utc=self.t0)
        self.assertEqual(fin_nr["stage"], "failed")

        # model_scorecard 归并 unvote(target="rate") 与别名信号
        import design_vault as dv
        dv.upsert_element(self.c, {"element_id": "design:2026-12-12:sc1", "title": "SC1", "date": "2026-12-12"}, aliases=["design:2026-12-12:sc1-alias"], commit=True)
        j_sc = dc.create_or_update_job(self.c, {"task_type": "design_craft", "target_id": "design:2026-12-12:sc1"}, now_utc=self.t0)
        dc.submit_stage(self.c, j_sc["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>", "metrics": {"hard_pass": True, "objective_score": 88}}, now_utc=self.t0)
        dc.submit_stage(self.c, j_sc["job_id"], "grok_critic", "grok", {"candidate": "muse", "scores": _scores(8.8)}, now_utc=self.t0)
        dc.submit_stage(self.c, j_sc["job_id"], "finalize", "system", {"category": "motion"}, now_utc=self.t0)
        prefs.add_signal(self.c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-12:sc1-alias", "meta": {"reasons": ["poor_repro"]}})
        prefs.add_signal(self.c, {"source_type": "design", "action": "rate", "item_id": "design:2026-12-12:sc1-alias", "value": 4})
        prefs.add_signal(self.c, {"source_type": "design", "action": "unvote", "item_id": "design:2026-12-12:sc1-alias", "meta": {"target": "rate"}})
        sc = dc.model_scorecard(self.c, days=30, now_utc=self.t0)
        self.assertEqual(sc["poor_repro_by_winner"].get("muse"), 1)


if __name__ == "__main__":
    unittest.main()
