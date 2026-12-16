#!/usr/bin/env python3
"""Muse × Grok Bot 双模型协同状态机、Grok 额度熔断器与客观/盲评裁判（纯标准库）。

职责边界：
- 零 LLM API Key：仅维护协作任务状态、盲评映射、熔断冷却、配额优先级与确定性加权评分；
- 传输层解耦：无论外部 Muse / Grok Bot 通过 Botbridge 还是 VPS API 异步轮询交接，状态真相统一落在 prefs.db。
"""
from __future__ import annotations

import datetime
import json
import math
import os
import re
import secrets
import sqlite3
import sys

try:
    import learning
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import learning

SH = datetime.timezone(datetime.timedelta(hours=8))
DEFAULT_DAILY_BUDGET = max(1, int(os.environ.get("DAILY_GROK_BUDGET", "40") or 40))
P0_RESERVED_CALLS = 8
SHORT_COOLDOWN_SECONDS = 2 * 3600
PROBE_LEASE_SECONDS = 600

TASK_TYPES = ("design_craft", "design_enrich", "news_review", "weekly_theme")
STRATEGIES = ("dual_bakeoff", "dual_critic", "dual_review", "muse_only")
STAGES = ("evidence_ready", "spec_done", "draft_done", "reviewed", "finalized", "degraded_finalized", "failed")
TERMINAL_STAGES = ("finalized", "degraded_finalized", "failed")
PROVIDERS = ("grok", "muse")
# 由调用方执行超时，服务端只返回预算，不持有任何模型凭据。
GROK_TIMEOUTS = {"blueprint": 180, "batch_review": 180, "visual_critic": 180, "generation": 210}
MUSE_VERIFIED = 75.0
DUAL_VERIFIED = 78.0

RUBRIC_WEIGHTS: dict[str, float] = {
    "color_tone": 0.20,
    "typography_spacing": 0.20,
    "surface_detail": 0.15,
    "framing_cleanliness": 0.15,
    "interaction_motion": 0.20,
    "code_knobs": 0.10,
}

_QUOTA_RE = re.compile(
    r"insufficient[_ ]quota|quota[_ ]exceeded|out of credits|credit balance|credits? exhausted|"
    r"usage limit|daily limit|limit reached for today|token(?:s)? exhausted|billing hard limit|"
    r"exceeded your current quota|余额不足|额度已用完|额度不足|配额(?:已)?耗尽|没(?:有)?\s*token",
    re.I,
)
_RATE_RE = re.compile(r"rate[_ ]limit|too many requests|rpm limit|tpm limit|requests per minute|限流|请求过于频繁", re.I)
_OFFLINE_RE = re.compile(r"\boffline\b|\bunreachable\b|not connected|connection refused|peer unavailable|不在线|离线", re.I)
_TIMEOUT_RE = re.compile(r"timed?\s*out|deadline exceeded|gateway timeout|超时", re.I)
_INVALID_RE = re.compile(r"invalid json|json decode|schema[_ ]error|malformed output|格式错误", re.I)

COLLAB_SCHEMA = """
CREATE TABLE IF NOT EXISTS collab_provider_state (
  provider             TEXT PRIMARY KEY,
  state                TEXT NOT NULL DEFAULT 'closed' CHECK(state IN ('closed','open','half_open')),
  reason               TEXT,
  opened_at            TEXT,
  cooldown_until       TEXT,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  probe_in_flight      INTEGER NOT NULL DEFAULT 0,
  probe_started_at     TEXT,
  budget_date          TEXT,
  daily_calls          INTEGER NOT NULL DEFAULT 0,
  daily_budget         INTEGER NOT NULL DEFAULT 40,
  last_ok_at           TEXT,
  last_error           TEXT,
  updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS design_collab_jobs (
  job_id               TEXT PRIMARY KEY,
  task_type            TEXT NOT NULL CHECK(task_type IN ('design_craft','design_enrich','news_review','weekly_theme')),
  target_id            TEXT NOT NULL,
  date                 TEXT NOT NULL,
  priority             INTEGER NOT NULL DEFAULT 0,
  presentation_hint    TEXT,
  strategy             TEXT NOT NULL CHECK(strategy IN ('dual_bakeoff','dual_critic','dual_review','muse_only')),
  stage                TEXT NOT NULL CHECK(stage IN ('evidence_ready','spec_done','draft_done','reviewed','finalized','degraded_finalized','failed')),
  assignee             TEXT,
  evidence_json        TEXT NOT NULL DEFAULT '{}',
  spec_json            TEXT,
  muse_artifact_json   TEXT,
  grok_artifact_json   TEXT,
  merged_artifact_json TEXT,
  metrics_json         TEXT NOT NULL DEFAULT '{}',
  rubric_json          TEXT NOT NULL DEFAULT '{}',
  winner               TEXT,
  final_score          REAL,
  fidelity             TEXT,
  default_view         TEXT,
  degraded_reason      TEXT,
  needs_grok_backfill  INTEGER NOT NULL DEFAULT 0,
  created_at           TEXT NOT NULL,
  updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS dcj_queue ON design_collab_jobs(date, task_type, stage, assignee);
CREATE INDEX IF NOT EXISTS dcj_backfill ON design_collab_jobs(needs_grok_backfill, updated_at);
CREATE INDEX IF NOT EXISTS dcj_target ON design_collab_jobs(target_id);
"""


def _utc(now_utc: datetime.datetime | None = None) -> datetime.datetime:
    if now_utc is None:
        return datetime.datetime.now(datetime.timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=datetime.timezone.utc)
    return now_utc.astimezone(datetime.timezone.utc)


def _iso(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(val: str | None) -> datetime.datetime | None:
    if not val:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
        return dt.astimezone(datetime.timezone.utc) if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _sh_date(now_utc: datetime.datetime) -> str:
    return now_utc.astimezone(SH).date().isoformat()


def _next_sh_midnight_utc(now_utc: datetime.datetime) -> datetime.datetime:
    local = now_utc.astimezone(SH)
    nxt = datetime.datetime.combine(local.date() + datetime.timedelta(days=1), datetime.time(0, 0), tzinfo=SH)
    return nxt.astimezone(datetime.timezone.utc)


def _jload(val, default):
    if val is None:
        return default
    if isinstance(val, (dict, list)):
        return val
    try:
        return json.loads(val)
    except Exception:
        return default


def _jdumps(val) -> str:
    return json.dumps(val, ensure_ascii=False, allow_nan=False)


def _finite_float(val, name: str, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        raise ValueError(f"{name} must be finite number")
    try:
        f = float(val)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be finite number") from exc
    if not math.isfinite(f):
        raise ValueError(f"{name} must be finite number")
    if lo is not None and f < lo:
        raise ValueError(f"{name} out of range: {f}")
    if hi is not None and f > hi:
        raise ValueError(f"{name} out of range: {f}")
    return f


def ensure_schema(c: sqlite3.Connection, commit: bool = False) -> None:
    """幂等建表与增量补列；已就绪时跳过 DDL，避免隐式 COMMIT 打断外层事务。"""
    row = c.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('collab_provider_state','design_collab_jobs')"
    ).fetchone()
    if not row or int(row[0]) < 2:
        c.executescript(COLLAB_SCHEMA)
    else:
        cols = {r[1] for r in c.execute("PRAGMA table_info(collab_provider_state)").fetchall()}
        if "probe_in_flight" not in cols:
            c.execute("ALTER TABLE collab_provider_state ADD COLUMN probe_in_flight INTEGER NOT NULL DEFAULT 0")
        if "probe_started_at" not in cols:
            c.execute("ALTER TABLE collab_provider_state ADD COLUMN probe_started_at TEXT")
    if commit:
        c.commit()


def _parse_retry_after(retry_after, now_dt: datetime.datetime) -> datetime.datetime | None:
    if retry_after is None or retry_after == "" or isinstance(retry_after, bool):
        return None
    if isinstance(retry_after, (int, float)) and math.isfinite(float(retry_after)):
        secs = max(0.0, min(7 * 86400.0, float(retry_after)))
        return now_dt + datetime.timedelta(seconds=secs)
    s = str(retry_after).strip()
    if s.isascii() and re.fullmatch(r"\d+(?:\.\d+)?", s):
        secs = max(0.0, min(7 * 86400.0, float(s)))
        return now_dt + datetime.timedelta(seconds=secs)
    return _parse_iso(s)


def classify_grok_failure(
    http_status: int | None = None,
    message: str = "",
    error_code: str | None = None,
    retry_after=None,
    status_hint: str | None = None,
    now_utc: datetime.datetime | None = None,
) -> tuple[str, str | None]:
    """将 Grok Bot 异常响应归类为标准失败码及建议冷却截止 UTC 时间。"""
    now_dt = _utc(now_utc)
    code_raw = (error_code or status_hint or "").strip().lower()
    msg = (message or "").strip()
    ra_dt = _parse_retry_after(retry_after, now_dt)

    if code_raw in ("grok_quota_exhausted", "quota_exhausted") or http_status == 402 or _QUOTA_RE.search(msg):
        midnight = _next_sh_midnight_utc(now_dt)
        until = max(midnight, ra_dt) if ra_dt else midnight
        return "grok_quota_exhausted", _iso(until)
    if code_raw in ("grok_invalid_output", "invalid_output", "schema_error") or _INVALID_RE.search(msg):
        return "grok_invalid_output", None
    if code_raw in ("grok_rate_limited", "rate_limited") or http_status == 429 or _RATE_RE.search(msg):
        until = ra_dt or (now_dt + datetime.timedelta(seconds=30))
        return "grok_rate_limited", _iso(until)
    if code_raw in ("grok_offline", "offline", "unreachable") or _OFFLINE_RE.search(msg):
        return "grok_offline", None
    if code_raw in ("grok_timeout", "timeout") or http_status in (408, 504) or _TIMEOUT_RE.search(msg):
        return "grok_timeout", None
    return "grok_error", None


def _default_provider_rec(provider: str, now_dt: datetime.datetime, budget: int | None = None) -> dict:
    return {
        "provider": provider,
        "state": "closed",
        "reason": None,
        "opened_at": None,
        "cooldown_until": None,
        "consecutive_failures": 0,
        "probe_in_flight": 0,
        "probe_started_at": None,
        "budget_date": _sh_date(now_dt),
        "daily_calls": 0,
        "daily_budget": max(1, int(budget if budget is not None else DEFAULT_DAILY_BUDGET)),
        "last_ok_at": None,
        "last_error": None,
        "updated_at": _iso(now_dt),
    }


def _apply_time_rollover(rec: dict, now_dt: datetime.datetime, budget: int | None = None) -> tuple[dict, bool]:
    changed = False
    today = _sh_date(now_dt)
    if rec.get("budget_date") != today:
        rec["budget_date"] = today
        rec["daily_calls"] = 0
        changed = True
    # 旧默认值随首次写操作平滑升级，保留自定义配额和显式的 25。
    if budget is None and rec.get("daily_budget") == 25 and os.environ.get("DAILY_GROK_BUDGET") != "25":
        budget = DEFAULT_DAILY_BUDGET
    if budget is not None:
        nb = max(1, int(budget))
        if rec.get("daily_budget") != nb:
            rec["daily_budget"] = nb
            changed = True
    if rec.get("probe_in_flight"):
        ps = _parse_iso(rec.get("probe_started_at"))
        if not ps or (now_dt - ps).total_seconds() >= PROBE_LEASE_SECONDS:
            rec["probe_in_flight"] = 0
            rec["probe_started_at"] = None
            changed = True
    if rec["state"] == "open":
        cu = _parse_iso(rec.get("cooldown_until"))
        if cu and cu <= now_dt:
            rec["state"] = "half_open"
            rec["probe_in_flight"] = 0
            rec["probe_started_at"] = None
            changed = True
    return rec, changed


def _ensure_provider_row(
    c: sqlite3.Connection,
    provider: str,
    now_dt: datetime.datetime,
    budget: int | None = None,
    readonly: bool = False,
) -> dict:
    p = provider.strip().lower()
    if p not in PROVIDERS:
        raise ValueError(f"unsupported provider: {provider}")
    row = c.execute("SELECT * FROM collab_provider_state WHERE provider=?", (p,)).fetchone()
    if not row:
        rec = _default_provider_rec(p, now_dt, budget=budget)
        if readonly:
            return rec
        c.execute(
            """INSERT OR IGNORE INTO collab_provider_state(
              provider,state,reason,opened_at,cooldown_until,consecutive_failures,
              probe_in_flight,probe_started_at,budget_date,daily_calls,daily_budget,
              last_ok_at,last_error,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rec["provider"], rec["state"], rec["reason"], rec["opened_at"],
                rec["cooldown_until"], rec["consecutive_failures"], rec["probe_in_flight"],
                rec["probe_started_at"], rec["budget_date"], rec["daily_calls"],
                rec["daily_budget"], rec["last_ok_at"], rec["last_error"], rec["updated_at"],
            ),
        )
        row = c.execute("SELECT * FROM collab_provider_state WHERE provider=?", (p,)).fetchone()
    rec = dict(row)
    rec.setdefault("probe_in_flight", 0)
    rec.setdefault("probe_started_at", None)
    rec, changed = _apply_time_rollover(rec, now_dt, budget=budget)
    if changed and not readonly:
        rec["updated_at"] = _iso(now_dt)
        c.execute(
            "UPDATE collab_provider_state SET state=?, probe_in_flight=?, probe_started_at=?, budget_date=?, daily_calls=?, daily_budget=?, updated_at=? WHERE provider=?",
            (
                rec["state"], rec["probe_in_flight"], rec["probe_started_at"],
                rec["budget_date"], rec["daily_calls"], rec["daily_budget"], rec["updated_at"], p,
            ),
        )
    return rec


def _format_provider(rec: dict) -> dict:
    rem = max(0, int(rec["daily_budget"]) - int(rec["daily_calls"]))
    in_flight = bool(rec.get("probe_in_flight"))
    avail = rem > 0 and (rec["state"] == "closed" or (rec["state"] == "half_open" and not in_flight))
    return {
        "provider": rec["provider"],
        "state": rec["state"],
        "available": avail,
        "probe_in_flight": in_flight,
        "reason": rec["reason"],
        "opened_at": rec["opened_at"],
        "cooldown_until": rec["cooldown_until"],
        "consecutive_failures": int(rec["consecutive_failures"] or 0),
        "budget_date": rec["budget_date"],
        "daily_calls": int(rec["daily_calls"] or 0),
        "daily_budget": int(rec["daily_budget"] or DEFAULT_DAILY_BUDGET),
        "daily_remaining": rem,
        "p0_reserved_calls": P0_RESERVED_CALLS,
        "last_ok_at": rec["last_ok_at"],
        "last_error": rec["last_error"],
        "updated_at": rec["updated_at"],
    }


def provider_status(
    c: sqlite3.Connection,
    provider: str = "grok",
    now_utc: datetime.datetime | None = None,
    commit: bool = False,
    readonly: bool = True,
) -> dict:
    ensure_schema(c, commit=False)
    now_dt = _utc(now_utc)
    rec = _ensure_provider_row(c, provider, now_dt, readonly=readonly)
    if commit and not readonly:
        c.commit()
    return _format_provider(rec)


def _open_cooldown_iso(now_dt: datetime.datetime, suggested_until: str | None) -> str:
    base = now_dt + datetime.timedelta(seconds=SHORT_COOLDOWN_SECONDS)
    sug = _parse_iso(suggested_until)
    return _iso(max(base, sug) if sug else base)


def report_provider_outcome(
    c: sqlite3.Connection,
    provider: str = "grok",
    ok: bool = True,
    http_status: int | None = None,
    message: str = "",
    error_code: str | None = None,
    status_hint: str | None = None,
    retry_after=None,
    action: str | None = None,
    daily_budget: int | None = None,
    count_call: bool = True,
    now_utc: datetime.datetime | None = None,
    commit: bool = True,
) -> dict:
    """上报调用结果并推进熔断器（closed / open / half_open）。"""
    ensure_schema(c, commit=False)
    now_dt = _utc(now_utc)
    now_s = _iso(now_dt)
    if status_hint and str(status_hint).strip().lower() in ("quota_exhausted", "grok_quota_exhausted", "rate_limited", "offline", "timeout", "error"):
        ok = False
    rec = _ensure_provider_row(c, provider, now_dt, budget=daily_budget, readonly=False)
    failure_code = None

    if action == "reset":
        c.execute(
            """UPDATE collab_provider_state SET
              state='closed', reason=NULL, opened_at=NULL, cooldown_until=NULL,
              consecutive_failures=0, probe_in_flight=0, probe_started_at=NULL,
              last_error=NULL, updated_at=?
            WHERE provider=?""",
            (now_s, rec["provider"]),
        )
    elif action == "configure":
        c.execute("UPDATE collab_provider_state SET updated_at=? WHERE provider=?", (now_s, rec["provider"]))
    elif ok:
        inc = 1 if count_call else 0
        c.execute(
            """UPDATE collab_provider_state SET
              state='closed', reason=NULL, opened_at=NULL, cooldown_until=NULL,
              consecutive_failures=0, probe_in_flight=0, probe_started_at=NULL,
              daily_calls=daily_calls + ?, last_ok_at=?, updated_at=?
            WHERE provider=?""",
            (inc, now_s, now_s, rec["provider"]),
        )
    else:
        failure_code, suggested_until = classify_grok_failure(
            http_status=http_status, message=message, error_code=error_code,
            status_hint=status_hint, retry_after=retry_after, now_utc=now_dt,
        )
        err_txt = (message or failure_code)[:400]
        was_half = rec["state"] == "half_open"
        if failure_code == "grok_invalid_output" and not was_half:
            c.execute(
                "UPDATE collab_provider_state SET last_error=?, updated_at=? WHERE provider=?",
                (err_txt, now_s, rec["provider"]),
            )
        else:
            fails = int(rec["consecutive_failures"] or 0) + 1
            if failure_code == "grok_quota_exhausted":
                new_state = "open"
                opened_at = now_s
                cooldown_until = suggested_until or _iso(_next_sh_midnight_utc(now_dt))
            elif was_half:
                new_state = "open"
                opened_at = now_s
                cooldown_until = _open_cooldown_iso(now_dt, suggested_until)
            else:
                thresh = 2 if failure_code in ("grok_rate_limited", "grok_offline") else 3
                if fails >= thresh:
                    new_state = "open"
                    opened_at = now_s
                    cooldown_until = _open_cooldown_iso(now_dt, suggested_until)
                else:
                    new_state = rec["state"]
                    opened_at = rec["opened_at"]
                    cooldown_until = rec["cooldown_until"]
            c.execute(
                """UPDATE collab_provider_state SET
                  state=?, reason=?, opened_at=?, cooldown_until=?,
                  consecutive_failures=?, probe_in_flight=0, probe_started_at=NULL,
                  last_error=?, updated_at=?
                WHERE provider=?""",
                (new_state, failure_code, opened_at, cooldown_until, fails, err_txt, now_s, rec["provider"]),
            )

    if commit:
        c.commit()
    out = provider_status(c, rec["provider"], now_utc=now_dt, commit=False, readonly=True)
    if failure_code:
        out["classified_failure"] = failure_code
    return out


def _blind_map_for() -> dict[str, str]:
    return {"A": "muse", "B": "grok"} if secrets.randbelow(2) == 0 else {"A": "grok", "B": "muse"}


def _try_route_grok(c: sqlite3.Connection, priority: int, now_dt: datetime.datetime) -> tuple[bool, str | None]:
    """检查配额优先级（最后 5 次严格预留 P0）并在 half_open 时原子抢占唯一探针位。"""
    rec = _ensure_provider_row(c, "grok", now_dt, readonly=False)
    st = _format_provider(rec)
    if st["state"] == "open":
        return False, st.get("reason") or "grok_circuit_open"
    rem = int(st.get("daily_remaining") or 0)
    if rem <= 0:
        return False, "grok_budget_exhausted"
    if priority >= 1 and rem <= P0_RESERVED_CALLS:
        return False, "grok_budget_reserved"
    if st["state"] == "half_open":
        lease_cutoff = _iso(now_dt - datetime.timedelta(seconds=PROBE_LEASE_SECONDS))
        cur = c.execute(
            """UPDATE collab_provider_state
               SET probe_in_flight=1, probe_started_at=?, updated_at=?
               WHERE provider='grok' AND state='half_open'
                 AND (probe_in_flight=0 OR probe_started_at IS NULL OR probe_started_at<=?)""",
            (_iso(now_dt), _iso(now_dt), lease_cutoff),
        )
        if cur.rowcount != 1:
            return False, "grok_probe_in_flight"
    return True, None


def _has_ref_media(evidence: dict) -> bool:
    if not isinstance(evidence, dict):
        return False
    for k in ("crop", "shot", "poster", "preview_img", "video_src", "video_b64", "thumb"):
        if str(evidence.get(k) or "").strip():
            return True
    med = evidence.get("media")
    return isinstance(med, list) and any(
        isinstance(m, dict) and any(str(m.get(fk) or "").strip() for fk in ("src", "poster", "fav_file", "signed_src"))
        for m in med
    )


def has_token_stage(item: dict) -> bool:
    """只接受舞台实际能显示的不同颜色或字阶。"""
    if item.get("category") == "color_surface":
        palette = item.get("palette")
        if not isinstance(palette, list):
            return False
        colors = set()
        for entry in palette:
            raw = entry.get("hex") if isinstance(entry, dict) else entry
            if not isinstance(raw, str) or not re.fullmatch(r"#(?:[\da-f]{3}|[\da-f]{6})", raw.strip(), re.I):
                return False
            rgb = raw.strip()[1:].lower()
            colors.add("".join(c * 2 for c in rgb) if len(rgb) == 3 else rgb)
        return len(colors) >= 3
    if item.get("category") == "typography":
        scale = item.get("type_scale")
        if not isinstance(scale, list):
            return False
        steps = set()
        for row in scale:
            size = str(row.get("size") or "").strip().lower() if isinstance(row, dict) else ""
            match = re.fullmatch(r"(\d*\.?\d+)(px|r?em|pt|%)?", size)
            if not match or not 0 < float(match[1]) < math.inf:
                return False
            steps.add((float(match[1]), match[2] or "px", str(row.get("weight") or "")))
        return len(steps) >= 2
    return False


def demo_verification_issues(item: dict) -> list[str]:
    """有复刻且提供了协作记录时，必须同时有明确的硬检通过结果与达标分数。"""
    meta = item.get("craft_meta")
    cm = meta if isinstance(meta, dict) else {}
    scores = cm.get("scores") if isinstance(cm.get("scores"), dict) else {}
    if str(cm.get("winner") or "").strip().lower() == "media_fallback":
        return ["craft_media_fallback"]

    issues = []
    checks = (cm, scores, item)
    if any(x.get("hard_failures") or ("hard_pass" in x and x["hard_pass"] is not True) for x in checks):
        issues.append("hard_pass_failed")
    if meta is None:  # 兼容未接入协作流程的复刻，仍保留显式硬检失败。
        return issues

    has_score = "final" in scores or "final" in cm
    if has_score:
        mode = str(cm.get("mode") or "").strip().lower()
        threshold = MUSE_VERIFIED if mode == "muse_only" else DUAL_VERIFIED
        try:
            final = _finite_float(scores.get("final", cm.get("final")), "final")
        except (ValueError, OverflowError):
            issues.append("invalid_verification_score")
        else:
            if not threshold <= final <= 100:
                issues.append("verification_below_threshold")
    if not has_score or not any("hard_pass" in x for x in checks):
        issues.append("missing_verification")
    return issues


def default_design_view(item: dict, fidelity: str | None) -> str:
    if any(str(item.get(k) or "").strip().lower() in ("app", "ios") for k in ("kind", "platform")):
        return "media"
    if fidelity != "verified" or item.get("fidelity_issues"):
        return "media"
    if str(item.get("demo_html") or "").strip():
        return "media" if demo_verification_issues(item) else "demo"
    return "token" if has_token_stage(item) else "media"


def _compute_rubric_score(scores: dict) -> float:
    if not isinstance(scores, dict) or not scores:
        raise ValueError("rubric scores must be non-empty object")
    vals: dict[str, float] = {}
    for dim in RUBRIC_WEIGHTS:
        if dim not in scores or scores[dim] is None:
            raise ValueError(f"rubric missing required dimension: {dim}")
        vals[dim] = _finite_float(scores[dim], f"rubric.{dim}", 0.0, 100.0)
    # 按整份打分最大值统一判定 0-10 或 0-100 刻度，避免同表混用放大低分
    scale = 10.0 if max(vals.values()) <= 10.0 else 1.0
    total = sum(vals[dim] * scale * w for dim, w in RUBRIC_WEIGHTS.items())
    return round(total, 2)


def _format_job(row, blind_for: str | None = None, expose_blind_map: bool = False) -> dict:
    r = dict(row)
    rubric = _jload(r["rubric_json"], {})
    bmap = rubric.get("blind_map") if isinstance(rubric, dict) else None
    muse_art = _jload(r["muse_artifact_json"], None)
    grok_art = _jload(r["grok_artifact_json"], None)
    merged_art = _jload(r["merged_artifact_json"], None)
    metrics = _jload(r["metrics_json"], {})
    is_term = r["stage"] in TERMINAL_STAGES
    out = {
        "job_id": r["job_id"],
        "grok_timeouts_seconds": dict(GROK_TIMEOUTS),
        "task_type": r["task_type"],
        "target_id": r["target_id"],
        "date": r["date"],
        "priority": int(r["priority"] or 0),
        "presentation_hint": r["presentation_hint"],
        "strategy": r["strategy"],
        "stage": r["stage"],
        "assignee": r["assignee"],
        "evidence": _jload(r["evidence_json"], {}),
        "spec": _jload(r["spec_json"], None),
        "winner": r["winner"],
        "final_score": r["final_score"],
        "fidelity": r["fidelity"],
        "default_view": r["default_view"],
        "degraded_reason": r["degraded_reason"],
        "needs_grok_backfill": bool(r["needs_grok_backfill"]),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }
    if blind_for in PROVIDERS and isinstance(bmap, dict) and r["strategy"] == "dual_bakeoff" and not is_term:
        by_name = {"muse": muse_art, "grok": grok_art}
        out["blind_candidates"] = {
            slot: {"artifact": by_name.get(owner), "metrics": metrics.get(owner)}
            for slot, owner in bmap.items()
            if by_name.get(owner) is not None
        }
        return out
    safe_rubric = dict(rubric) if isinstance(rubric, dict) else {}
    if r["strategy"] == "dual_bakeoff" and not is_term and not expose_blind_map:
        safe_rubric.pop("blind_map", None)
    out["muse_artifact"] = muse_art
    out["grok_artifact"] = grok_art
    out["merged_artifact"] = merged_art
    out["metrics"] = metrics
    out["rubric"] = safe_rubric
    return out


def create_or_update_job(
    c: sqlite3.Connection,
    doc: dict,
    now_utc: datetime.datetime | None = None,
    commit: bool = True,
) -> dict:
    """幂等创建协作任务（默认不覆盖已有任务产物；传 force=True 显式重置），并按熔断与配额自动路由。"""
    ensure_schema(c, commit=False)
    now_dt = _utc(now_utc)
    now_s = _iso(now_dt)
    task_type = str(doc.get("task_type") or "design_craft").strip()
    if task_type not in TASK_TYPES:
        raise ValueError(f"invalid task_type: {task_type}")
    target_id = str(doc.get("target_id") or "").strip()[:160]
    if not target_id:
        raise ValueError("target_id is required")
    job_id = str(doc.get("job_id") or f"{task_type}:{target_id}").strip()[:200]
    date = str(doc.get("date") or _sh_date(now_dt)).strip()[:10]
    default_prio = {"design_craft": 0, "weekly_theme": 1, "design_enrich": 2, "news_review": 3}[task_type]
    if doc.get("priority") is not None:
        if isinstance(doc["priority"], bool):
            raise ValueError("priority must be 0..3")
        priority = int(doc["priority"])
    else:
        priority = default_prio
    if priority < 0 or priority > 3:
        raise ValueError("priority must be 0..3")
    pres_hint = str(doc.get("presentation_hint") or ("media" if task_type != "design_craft" else "hybrid")).strip()[:20]
    default_strat = "dual_critic" if (task_type == "design_craft" and pres_hint != "media") else "dual_review"
    req_strat = str(doc.get("requested_strategy") or doc.get("strategy") or default_strat).strip()
    if req_strat not in STRATEGIES:
        raise ValueError(f"invalid strategy: {req_strat}")
    force = bool(doc.get("force"))
    evidence = {k: doc[k] for k in ("kind", "platform", "category") if doc.get(k)}
    if isinstance(doc.get("evidence"), dict):
        evidence.update(doc["evidence"])

    existing = c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (job_id,)).fetchone()
    if existing:
        if existing["task_type"] != task_type or existing["target_id"] != target_id:
            raise ValueError(f"job_id already bound to {existing['task_type']}:{existing['target_id']}")
        if not force:
            if existing["stage"] == "evidence_ready" and evidence:
                merged_ev = {**_jload(existing["evidence_json"], {}), **evidence}
                c.execute(
                    "UPDATE design_collab_jobs SET evidence_json=?, priority=?, updated_at=? WHERE job_id=?",
                    (_jdumps(merged_ev), priority, now_s, job_id),
                )
                if commit:
                    c.commit()
                existing = c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (job_id,)).fetchone()
            return _format_job(existing)

    degraded_reason = None
    needs_backfill = 0
    if req_strat == "muse_only":
        strategy = "muse_only"
        degraded_reason = str(doc.get("degraded_reason") or "requested_muse_only")[:60]
    else:
        ok_grok, why_no = _try_route_grok(c, priority, now_dt)
        if ok_grok:
            strategy = req_strat
        else:
            strategy = "muse_only"
            degraded_reason = why_no
            needs_backfill = 1 if task_type in ("design_craft", "design_enrich") else 0

    assignee = "grok" if (task_type == "design_craft" and strategy in ("dual_bakeoff", "dual_critic")) else "muse"
    rubric = {"blind_map": _blind_map_for(), "reviews": {}} if strategy == "dual_bakeoff" else {"reviews": {}}

    c.execute(
        """INSERT INTO design_collab_jobs(
          job_id,task_type,target_id,date,priority,presentation_hint,strategy,stage,assignee,
          evidence_json,rubric_json,degraded_reason,needs_grok_backfill,created_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(job_id) DO UPDATE SET
          date=excluded.date,
          priority=excluded.priority,
          presentation_hint=excluded.presentation_hint,
          strategy=excluded.strategy,
          stage='evidence_ready',
          assignee=excluded.assignee,
          evidence_json=excluded.evidence_json,
          spec_json=NULL,
          muse_artifact_json=NULL,
          grok_artifact_json=NULL,
          merged_artifact_json=NULL,
          metrics_json='{}',
          rubric_json=excluded.rubric_json,
          winner=NULL,
          final_score=NULL,
          fidelity=NULL,
          default_view=NULL,
          degraded_reason=excluded.degraded_reason,
          needs_grok_backfill=excluded.needs_grok_backfill,
          updated_at=excluded.updated_at""",
        (
            job_id, task_type, target_id, date, priority, pres_hint, strategy,
            "evidence_ready", assignee, _jdumps(evidence), _jdumps(rubric),
            degraded_reason, needs_backfill, now_s, now_s,
        ),
    )
    if commit:
        c.commit()
    row = c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (job_id,)).fetchone()
    return _format_job(row)


def list_jobs(
    c: sqlite3.Connection,
    date: str | None = None,
    task_type: str | None = None,
    stage: str | None = None,
    assignee: str | None = None,
    needs_grok_backfill: bool | None = None,
    blind_for: str | None = None,
    limit: int = 30,
) -> list[dict]:
    ensure_schema(c, commit=False)
    lim = max(1, min(100, int(limit)))
    sql = "SELECT * FROM design_collab_jobs WHERE 1=1"
    args: list = []
    if date:
        sql += " AND date=?"
        args.append(date.strip()[:10])
    if task_type and task_type in TASK_TYPES:
        sql += " AND task_type=?"
        args.append(task_type)
    if stage and stage in STAGES:
        sql += " AND stage=?"
        args.append(stage)
    if assignee:
        a = assignee.strip().lower()
        sql += " AND (assignee=? OR assignee='both')"
        args.append(a)
    if needs_grok_backfill is not None:
        sql += " AND needs_grok_backfill=?"
        args.append(1 if needs_grok_backfill else 0)
    sql += " ORDER BY priority ASC, updated_at DESC LIMIT ?"
    args.append(lim)
    return [_format_job(r, blind_for=blind_for) for r in c.execute(sql, args).fetchall()]


def get_job(c: sqlite3.Connection, job_id: str, blind_for: str | None = None) -> dict | None:
    ensure_schema(c, commit=False)
    row = c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (job_id.strip(),)).fetchone()
    return _format_job(row, blind_for=blind_for) if row else None


def _resolve_candidate_key(raw_key: str, blind_map: dict[str, str] | None, require_blind: bool = False) -> str:
    k = str(raw_key or "").strip()
    if blind_map and k.upper() in blind_map:
        return blind_map[k.upper()]
    if require_blind and blind_map:
        raise ValueError(f"blind review requires candidate slot A or B, got {raw_key!r}")
    kl = k.lower()
    if kl in ("muse", "grok", "merged"):
        return kl
    raise ValueError(f"unknown candidate key: {raw_key!r}")


def _finalize_design_craft(rec: dict, payload: dict) -> tuple[str, str | None, float | None, str, str, int, dict]:
    evidence = _jload(rec["evidence_json"], {})
    has_media = _has_ref_media(evidence) or bool(payload.get("has_ref_media"))
    strategy = rec["strategy"]
    metrics_all = _jload(rec["metrics_json"], {})
    rubric = _jload(rec["rubric_json"], {})
    reviews = rubric.get("reviews") if isinstance(rubric.get("reviews"), dict) else {}

    artifacts = {
        "muse": _jload(rec["muse_artifact_json"], None),
        "grok": _jload(rec["grok_artifact_json"], None),
        "merged": _jload(rec["merged_artifact_json"], None),
    }
    present = [k for k, v in artifacts.items() if isinstance(v, dict) and v]
    if not present:
        stage = {**evidence, **payload}
        if has_token_stage(stage) and not stage.get("fidelity_issues"):
            meta = {"mode": strategy, "winner": "token", "scores": {}, "degraded_reason": rec.get("degraded_reason")}
            status = "degraded_finalized" if strategy == "muse_only" else "finalized"
            return status, "token", None, "verified", default_design_view(stage, "verified"), int(rec["needs_grok_backfill"] or 0), meta
        if has_media:
            meta = {
                "mode": strategy, "degraded_reason": rec.get("degraded_reason"),
                "spec_by": "grok" if (rec.get("spec_json") and strategy != "muse_only") else "muse",
                "winner": "media_fallback", "scores": {},
            }
            st_name = "degraded_finalized" if strategy == "muse_only" else "finalized"
            return st_name, "media_fallback", None, "reference_only", "media", int(rec["needs_grok_backfill"] or 0), meta
        meta = {"mode": strategy, "degraded_reason": rec.get("degraded_reason"), "winner": None, "scores": {}}
        return "failed", None, 0.0, "rejected", "media", int(rec["needs_grok_backfill"] or 0), meta

    scoreboard: dict[str, dict] = {}
    for cand in present:
        m = metrics_all.get(cand) if isinstance(metrics_all.get(cand), dict) else {}
        has_metrics = bool(m)
        hard_pass = (m.get("hard_pass") is True and not m.get("hard_failures")
                     and not artifacts[cand].get("fidelity_issues"))
        raw_obj = m.get("objective_score", 0.0) if has_metrics else 0.0
        try:
            obj_score = round(_finite_float(raw_obj, f"metrics.{cand}.objective_score", 0.0, 100.0), 2)
        except ValueError:
            hard_pass = False
            obj_score = 0.0

        owner_actor = str((artifacts[cand] or {}).get("_actor") or cand).strip().lower() if cand == "merged" else cand
        peer_vals: list[float] = []
        self_vals: list[float] = []
        for reviewer, by_cand in reviews.items():
            if not isinstance(by_cand, dict) or cand not in by_cand:
                continue
            sc = by_cand[cand].get("weighted")
            if sc is None:
                continue
            if reviewer == owner_actor:
                self_vals.append(float(sc))
            else:
                peer_vals.append(float(sc))
        peer_s = (sum(peer_vals) / len(peer_vals)) if peer_vals else None
        self_s = (sum(self_vals) / len(self_vals)) if self_vals else None

        if peer_s is not None and self_s is not None:
            llm_s = 0.70 * peer_s + 0.30 * self_s
        elif peer_s is not None:
            llm_s = peer_s
        elif self_s is not None:
            llm_s = 0.85 * self_s
        else:
            llm_s = obj_score

        if not hard_pass:
            eligible = False
            final = round(min(45.0, obj_score * 0.5), 1)
        elif strategy == "muse_only" and peer_s is None:
            eligible = True
            final = round(0.65 * obj_score + 0.35 * llm_s, 1)
        elif strategy in ("dual_bakeoff", "dual_critic") and peer_s is None:
            # 双模型模式下禁止零他评（或纯自评）直接通过高保真门禁
            if strategy == "dual_critic" and cand == "grok" and "grok" in reviews:
                eligible = True
                final = round(0.55 * obj_score + 0.45 * llm_s, 1)
            else:
                eligible = False
                final = round(min(59.0, 0.50 * obj_score), 1)
        else:
            eligible = True
            final = round(0.35 * obj_score + 0.65 * llm_s, 1)

        scoreboard[cand] = {
            "eligible": eligible,
            "hard_pass": hard_pass,
            "objective": obj_score,
            "peer": round(peer_s, 2) if peer_s is not None else None,
            "self": round(self_s, 2) if self_s is not None else None,
            "final": final,
        }

    elig = sorted(
        [(k, v) for k, v in scoreboard.items() if v["eligible"]],
        key=lambda kv: (kv[1]["final"], kv[1]["objective"]),
        reverse=True,
    )
    compact_scores = {k: v["final"] for k, v in scoreboard.items()}
    spec_obj = _jload(rec["spec_json"], None)
    spec_by = (spec_obj.get("_actor") if isinstance(spec_obj, dict) else None) or ("grok" if strategy in ("dual_bakeoff", "dual_critic") else "muse")
    rounds = int(payload.get("rounds") or (2 if ("grok" in reviews or "merged" in present) else 1))
    needs_bf = int(rec["needs_grok_backfill"] or 0)

    solo = strategy == "muse_only"
    if solo and rec.get("degraded_reason") != "requested_muse_only":
        needs_bf = 1
    status = "degraded_finalized" if solo else "finalized"
    meta = {"mode": strategy, "degraded_reason": rec.get("degraded_reason"), "spec_by": spec_by,
            "winner": None, "scores": compact_scores, "rounds": rounds}
    if elig:
        win, winfo = elig[0]
        compact_scores.update(objective=winfo["objective"], final=winfo["final"])
        final = winfo["final"]
        if final >= (MUSE_VERIFIED if solo else DUAL_VERIFIED) or (has_media and final >= 60):
            fid = "verified" if final >= (MUSE_VERIFIED if solo else DUAL_VERIFIED) else "sketch"
            item = {**evidence, **artifacts[win], **payload}
            meta.update(winner=win, hard_pass=True)
            return status, win, final, fid, default_design_view(item, fid), needs_bf, meta
    top_f = elig[0][1]["final"] if elig else max((v["final"] for v in scoreboard.values()), default=0.0)
    if has_media:
        meta["winner"] = "media_fallback"
        return status, "media_fallback", top_f, "reference_only", "media", needs_bf, meta
    return "failed", None, top_f, "rejected", "media", needs_bf, meta


def submit_stage(
    c: sqlite3.Connection,
    job_id: str,
    stage: str,
    actor: str,
    payload: dict | None = None,
    degrade: bool = False,
    error_info: dict | None = None,
    now_utc: datetime.datetime | None = None,
    commit: bool = True,
) -> dict:
    """提交协作任务某阶段产物（强制终态锁与 actor/strategy 校验），支持中途原子熔断降级至 muse_only。"""
    ensure_schema(c, commit=False)
    now_dt = _utc(now_utc)
    now_s = _iso(now_dt)
    row = c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (job_id.strip(),)).fetchone()
    if not row:
        raise ValueError(f"job not found: {job_id}")
    rec = dict(row)
    if rec["stage"] in TERMINAL_STAGES:
        raise ValueError(f"job already in terminal stage: {rec['stage']}")

    act = (actor or "system").strip().lower()
    data = payload if isinstance(payload, dict) else {}

    if degrade or stage == "degrade":
        err = error_info if isinstance(error_info, dict) else data
        pst = report_provider_outcome(
            c,
            provider="grok",
            ok=False,
            http_status=err.get("http_status"),
            message=str(err.get("message") or err.get("error") or ""),
            error_code=err.get("error_code"),
            status_hint=err.get("status"),
            retry_after=err.get("retry_after"),
            now_utc=now_dt,
            commit=False,
        )
        reason = pst.get("classified_failure") or pst.get("reason") or "grok_degraded"
        needs_bf = 1 if rec["task_type"] in ("design_craft", "design_enrich") else 0
        c.execute(
            "UPDATE design_collab_jobs SET strategy='muse_only', degraded_reason=?, needs_grok_backfill=?, assignee='muse', updated_at=? WHERE job_id=?",
            (reason, needs_bf, now_s, rec["job_id"]),
        )
        if commit:
            c.commit()
        res = _format_job(c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (rec["job_id"],)).fetchone())
        res["provider"] = pst
        return res

    metrics_all = _jload(rec["metrics_json"], {})
    rubric = _jload(rec["rubric_json"], {"reviews": {}})
    if not isinstance(rubric, dict):
        rubric = {"reviews": {}}
    rubric.setdefault("reviews", {})
    bmap = rubric.get("blind_map") if isinstance(rubric.get("blind_map"), dict) else None

    if stage == "spec":
        if rec["strategy"] == "muse_only" and act == "grok":
            raise ValueError("grok cannot submit spec for muse_only job")
        spec = {**data, "_actor": act}
        if act == "grok":
            report_provider_outcome(c, "grok", ok=True, now_utc=now_dt, commit=False)
        if spec.get("reproducible") is False:
            has_media = _has_ref_media(_jload(rec["evidence_json"], {})) or bool(data.get("has_ref_media"))
            if has_media:
                craft_meta = {"mode": rec["strategy"], "degraded_reason": rec.get("degraded_reason"), "spec_by": act, "winner": "media_fallback", "scores": {}, "reason": str(spec.get("unreproducible_reason") or "")[:200]}
                st_out, win_out, fid_out = "finalized", "media_fallback", "reference_only"
            else:
                craft_meta = {"mode": rec["strategy"], "degraded_reason": rec.get("degraded_reason"), "spec_by": act, "winner": None, "scores": {}, "reason": str(spec.get("unreproducible_reason") or "missing_ref_media")[:200]}
                st_out, win_out, fid_out = "failed", None, "rejected"
            rubric["craft_meta"] = craft_meta
            c.execute(
                """UPDATE design_collab_jobs SET
                  spec_json=?, presentation_hint='media', stage=?, assignee=NULL,
                  winner=?, fidelity=?, default_view='media', rubric_json=?, updated_at=?
                WHERE job_id=?""",
                (_jdumps(spec), st_out, win_out, fid_out, _jdumps(rubric), now_s, rec["job_id"]),
            )
        else:
            nxt_assignee = "both" if rec["strategy"] == "dual_bakeoff" else "muse"
            c.execute(
                "UPDATE design_collab_jobs SET spec_json=?, stage='spec_done', assignee=?, updated_at=? WHERE job_id=?",
                (_jdumps(spec), nxt_assignee, now_s, rec["job_id"]),
            )
    elif stage in ("muse_draft", "grok_draft", "merged_draft"):
        if stage == "muse_draft" and act == "grok":
            raise ValueError("grok cannot submit muse_draft")
        if stage == "grok_draft" and (act == "muse" or rec["strategy"] == "muse_only"):
            raise ValueError("grok_draft requires dual strategy and non-muse actor")
        col = {"muse_draft": "muse_artifact_json", "grok_draft": "grok_artifact_json", "merged_draft": "merged_artifact_json"}[stage]
        ckey = stage.split("_", 1)[0]
        stored = {**data, "_actor": act} if stage == "merged_draft" else data
        if stage == "grok_draft":
            report_provider_outcome(c, "grok", ok=True, now_utc=now_dt, commit=False)
        if isinstance(data.get("metrics"), dict):
            metrics_all[ckey] = data["metrics"]
        if rec["strategy"] == "muse_only":
            nxt = "muse"
        elif rec["strategy"] == "dual_bakeoff":
            has_m = ckey == "muse" or bool(rec.get("muse_artifact_json"))
            has_g = ckey == "grok" or bool(rec.get("grok_artifact_json"))
            nxt = "both" if (has_m and has_g) else ("grok" if has_m else "muse")
        else:
            nxt = "grok" if ckey == "muse" else "system"
        c.execute(
            f"UPDATE design_collab_jobs SET {col}=?, metrics_json=?, stage='draft_done', assignee=?, updated_at=? WHERE job_id=?",
            (_jdumps(stored), _jdumps(metrics_all), nxt, now_s, rec["job_id"]),
        )
    elif stage == "metrics":
        ckey = _resolve_candidate_key(data.get("candidate") or act, bmap, require_blind=False)
        m_doc = {k: v for k, v in data.items() if k != "candidate"}
        if "objective_score" in m_doc and m_doc["objective_score"] is not None:
            m_doc["objective_score"] = _finite_float(m_doc["objective_score"], "objective_score", 0.0, 100.0)
        metrics_all[ckey] = m_doc
        c.execute(
            "UPDATE design_collab_jobs SET metrics_json=?, updated_at=? WHERE job_id=?",
            (_jdumps(metrics_all), now_s, rec["job_id"]),
        )
    elif stage in ("grok_critic", "muse_critic"):
        reviewer = "grok" if stage == "grok_critic" else "muse"
        if reviewer == "grok" and (act == "muse" or rec["strategy"] == "muse_only"):
            raise ValueError("grok_critic requires dual strategy and non-muse actor")
        if reviewer == "muse" and act == "grok":
            raise ValueError("grok cannot submit muse_critic")
        is_bakeoff = rec["strategy"] == "dual_bakeoff" and bool(bmap)
        entries = data.get("candidates")
        if isinstance(entries, dict):
            target_map = entries
        elif data.get("candidate"):
            target_map = {data["candidate"]: data}
        elif not is_bakeoff:
            target_map = {("muse" if reviewer == "grok" else "grok"): data}
        else:
            raise ValueError("dual_bakeoff review requires candidates keyed by blind slot A/B")

        available_cands = {
            k for k, col in (("muse", "muse_artifact_json"), ("grok", "grok_artifact_json"), ("merged", "merged_artifact_json"))
            if rec.get(col)
        }
        rev_bucket = rubric["reviews"].setdefault(reviewer, {})
        for raw_c, rdoc in target_map.items():
            if not isinstance(rdoc, dict):
                raise ValueError(f"review for {raw_c!r} must be object")
            ckey = _resolve_candidate_key(raw_c, bmap, require_blind=is_bakeoff)
            if rec["task_type"] == "design_craft" and available_cands and ckey not in available_cands:
                raise ValueError(f"candidate {raw_c!r} has no draft submitted yet")
            weighted = _compute_rubric_score(rdoc.get("scores") or {})
            rev_bucket[ckey] = {
                "scores": rdoc.get("scores"),
                "weighted": weighted,
                "issues": list(rdoc.get("issues") or [])[:12],
                "summary": str(rdoc.get("summary") or "")[:400],
            }
        if reviewer == "grok":
            report_provider_outcome(c, "grok", ok=True, now_utc=now_dt, commit=False)
        grok_art_json = rec["grok_artifact_json"]
        if reviewer == "grok" and isinstance(data.get("revised_artifact"), dict) and data["revised_artifact"]:
            grok_art_json = _jdumps(data["revised_artifact"])
            if isinstance(data.get("revised_metrics"), dict):
                metrics_all["grok"] = data["revised_metrics"]
        if is_bakeoff:
            both_done = "muse" in rubric["reviews"] and "grok" in rubric["reviews"]
            new_stage = "reviewed" if both_done else "draft_done"
            new_assignee = "system" if both_done else ("grok" if reviewer == "muse" else "muse")
        else:
            new_stage = "reviewed"
            new_assignee = "system"
        c.execute(
            "UPDATE design_collab_jobs SET rubric_json=?, grok_artifact_json=?, metrics_json=?, stage=?, assignee=?, updated_at=? WHERE job_id=?",
            (_jdumps(rubric), grok_art_json, _jdumps(metrics_all), new_stage, new_assignee, now_s, rec["job_id"]),
        )
    elif stage == "finalize":
        if rec["task_type"] == "design_craft":
            st_name, winner, fscore, fid, dview, nbf, craft_meta = _finalize_design_craft(rec, data)
            rubric["craft_meta"] = craft_meta
            c.execute(
                """UPDATE design_collab_jobs SET
                  stage=?, assignee=NULL, winner=?, final_score=?, fidelity=?, default_view=?,
                  needs_grok_backfill=?, rubric_json=?, updated_at=?
                WHERE job_id=?""",
                (st_name, winner, fscore, fid, dview, nbf, _jdumps(rubric), now_s, rec["job_id"]),
            )
        else:
            fscore = _finite_float(data["final_score"], "final_score", 0.0, 100.0) if data.get("final_score") is not None else None
            is_deg = rec["strategy"] == "muse_only"
            winner = str(data.get("winner") or ("muse" if is_deg else "dual"))[:40]
            st_name = "degraded_finalized" if is_deg else "finalized"
            nbf = 1 if (is_deg and rec["task_type"] == "design_enrich" and rec.get("degraded_reason") != "requested_muse_only") else 0
            rubric["craft_meta"] = {"mode": rec["strategy"], "degraded_reason": rec.get("degraded_reason"), "winner": winner}
            c.execute(
                "UPDATE design_collab_jobs SET stage=?, assignee=NULL, winner=?, final_score=?, needs_grok_backfill=?, rubric_json=?, updated_at=? WHERE job_id=?",
                (st_name, winner, fscore, nbf, _jdumps(rubric), now_s, rec["job_id"]),
            )
    else:
        raise ValueError(f"unsupported stage: {stage}")

    if commit:
        c.commit()
    out = _format_job(c.execute("SELECT * FROM design_collab_jobs WHERE job_id=?", (rec["job_id"],)).fetchone())
    cm = (out.get("rubric") or {}).get("craft_meta") if isinstance(out.get("rubric"), dict) else None
    if cm:
        out["craft_meta"] = cm
    return out


def model_scorecard(c: sqlite3.Connection, days: int = 30, now_utc: datetime.datetime | None = None) -> dict:
    """汇总近 N 天双模型覆盖率、胜率、均分及关联用户 poor_repro 误失真率（只读，不开启写事务）。"""
    ensure_schema(c, commit=False)
    now_dt = _utc(now_utc)
    cutoff = _iso(now_dt - datetime.timedelta(days=max(1, min(365, int(days)))))
    rows = [
        dict(r)
        for r in c.execute(
            "SELECT job_id, task_type, target_id, strategy, stage, winner, final_score, degraded_reason, needs_grok_backfill "
            "FROM design_collab_jobs WHERE updated_at>=?",
            (cutoff,),
        ).fetchall()
    ]
    by_strategy: dict[str, int] = {}
    by_winner: dict[str, int] = {}
    score_sum: dict[str, float] = {}
    score_cnt: dict[str, int] = {}
    degraded = 0
    for r in rows:
        st = r["strategy"]
        by_strategy[st] = by_strategy.get(st, 0) + 1
        if r["stage"] == "degraded_finalized" or st == "muse_only":
            degraded += 1
        w = r.get("winner")
        if w:
            by_winner[w] = by_winner.get(w, 0) + 1
            if r.get("final_score") is not None:
                score_sum[w] = score_sum.get(w, 0.0) + float(r["final_score"])
                score_cnt[w] = score_cnt.get(w, 0) + 1

    # 展开别名并复用 learning.collapse_vote_signals 归并最新投票，分批查询规避 SQLite 绑定上限
    poor_targets: set[str] = set()
    craft_targets = list({r["target_id"] for r in rows if r["task_type"] == "design_craft" and r["target_id"]})
    has_sig = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signals'").fetchone()
    if craft_targets and has_sig:
        alias_to_target: dict[str, str] = {t: t for t in craft_targets}
        has_alias = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='design_element_aliases'").fetchone()
        if has_alias:
            for i in range(0, len(craft_targets), 400):
                chunk = craft_targets[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                eids = {}
                for ar in c.execute(f"SELECT alias_id, element_id FROM design_element_aliases WHERE alias_id IN ({ph}) OR element_id IN ({ph})", (*chunk, *chunk)).fetchall():
                    if ar["alias_id"] in alias_to_target:
                        eids[ar["element_id"]] = alias_to_target[ar["alias_id"]]
                        alias_to_target.setdefault(ar["element_id"], alias_to_target[ar["alias_id"]])
                    if ar["element_id"] in alias_to_target:
                        alias_to_target.setdefault(ar["alias_id"], alias_to_target[ar["element_id"]])
                if eids:
                    ph2 = ",".join("?" for _ in eids)
                    for ar2 in c.execute(f"SELECT alias_id, element_id FROM design_element_aliases WHERE element_id IN ({ph2})", tuple(eids.keys())).fetchall():
                        alias_to_target.setdefault(ar2["alias_id"], eids[ar2["element_id"]])
        all_ids = list(alias_to_target.keys())
        raw_sigs: list[dict] = []
        for i in range(0, len(all_ids), 400):
            chunk = all_ids[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            for sr in c.execute(
                f"SELECT id, item_id, action, value, meta, coalesce(occurred_at,ts) AS occ "
                f"FROM signals WHERE source_type='design' AND item_id IN ({ph}) "
                f"AND action IN ('like','dislike','unvote','rate') AND coalesce(json_extract(meta,'$.test'),0)=0 "
                f"ORDER BY occ, id",
                chunk,
            ).fetchall():
                d = dict(sr)
                d["item_id"] = alias_to_target.get(d["item_id"], d["item_id"])
                raw_sigs.append(d)
        raw_sigs.sort(key=lambda x: (str(x.get("occ") or ""), int(x.get("id") or 0)))
        for sr in learning.collapse_vote_signals(raw_sigs):
            meta = sr["meta"] if isinstance(sr["meta"], dict) else _jload(sr["meta"], {})
            if sr["action"] == "dislike" and "poor_repro" in (meta.get("reasons") or []):
                poor_targets.add(sr["item_id"])

    poor_by_winner: dict[str, int] = {}
    for r in rows:
        if r["task_type"] == "design_craft" and r["target_id"] in poor_targets:
            wk = r.get("winner") or r["strategy"]
            poor_by_winner[wk] = poor_by_winner.get(wk, 0) + 1

    pending_backfill = int(
        c.execute("SELECT count(*) FROM design_collab_jobs WHERE needs_grok_backfill=1").fetchone()[0]
    )
    total = len(rows)
    dual_n = total - degraded
    return {
        "window_days": int(days),
        "grok": provider_status(c, "grok", now_utc=now_dt, commit=False, readonly=True),
        "total_jobs": total,
        "dual_jobs": dual_n,
        "degraded_jobs": degraded,
        "dual_ratio": round(dual_n / total, 3) if total else None,
        "pending_backfill": pending_backfill,
        "by_strategy": by_strategy,
        "by_winner": by_winner,
        "avg_score_by_winner": {k: round(score_sum[k] / score_cnt[k], 1) for k in score_sum if score_cnt.get(k)},
        "poor_repro_by_winner": poor_by_winner,
    }
