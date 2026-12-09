#!/usr/bin/env python3
"""DiaoDaily 叼报 · 统一 HTTP API 服务（:9090）。

涵盖：
- 抖音式信息流：GET /api/feed, GET /api/favorites, POST /api/feed/ingest
- 每周主题皮肤：GET /api/theme/current, POST /api/theme/weekly
- 偏好与反馈闭环：POST /api/signal, GET /api/signals/state, GET /api/preference-brief
- 兼容既有端点：/api/favorite, /api/read, /api/status, /api/profile, /api/memories, /api/search, /go/*
"""
from __future__ import annotations

import datetime
import hmac
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, FAV, SITE, STORE, WWW, find_themes_dir, load, materialize, qualifies, save, slug  # noqa: E402
import feed_ranker  # noqa: E402
import learning  # noqa: E402
import prefs  # noqa: E402

TOKEN = os.environ.get("DAILY_API_TOKEN", "")
LOCK = threading.Lock()
READ = DATA + "/read.json"
HITS: dict[str, list[float]] = {}
ALLOWED = "https://daily.jidadiao.fun"
SIG_ORIGINS = (ALLOWED, "https://jidadiao.github.io")
LOCAL_ORIGIN_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost)(?::\d+)?$")
BROWSER_ACTIONS = (
    "like", "dislike", "unvote", "fav", "unfav", "rate",
    "read", "open", "skip", "comment", "dismiss",
    "dwell", "interact", "quick_skip",
)
BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|preview|facebookexternalhit|whatsapp|telegram|discord|slack|"
    r"curl|wget|python|httpx|go-http|java/|okhttp|libwww|scrapy|headless",
    re.I,
)
SH = datetime.timezone(datetime.timedelta(hours=8))
def _default_static_web_dir() -> str:
    env = os.environ.get("DAILY_STATIC_WEB_DIR")
    if env:
        return os.path.abspath(env)
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (
        os.path.abspath(os.path.join(here, "..", "web")),
        os.path.abspath(os.path.join(here, "..", "www")),
        os.path.abspath(WWW),
    ):
        if os.path.isdir(cand):
            return cand
    return os.path.abspath(os.path.join(here, "..", "web"))


STATIC_ENABLED = os.environ.get("DAILY_SERVE_STATIC", "0") == "1"
STATIC_WEB_DIR = _default_static_web_dir()
STATIC_DESIGN_DIR = os.environ.get(
    "DAILY_STATIC_DESIGN_DIR",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "design")),
)
STATIC_EXTS = {
    ".html", ".js", ".css", ".json", ".png", ".jpg", ".jpeg",
    ".webp", ".svg", ".mp4", ".webm", ".ico", ".webmanifest",
}

VALID_REASONS = set(learning.DISLIKE_REASONS) | set(learning.LIKE_REASONS)


def pdb():
    return prefs.connect()


def plog(fn, *a):
    try:
        c = pdb()
        try:
            return fn(c, *a)
        finally:
            c.close()
    except Exception as e:
        sys.stderr.write("prefs: %r\n" % (e,))


def sh_today():
    return datetime.datetime.now(SH).date()


def sync_info():
    a = load(DATA + "/sync-alert.json", None)
    s = load(DATA + "/sync-state.json", {})
    return bool(a), {"stale": bool(a), "fails": s.get("fails", 0), "last_ok": s.get("last_ok"), "last_fail": s.get("last_fail")}


def known_dates():
    ds = {"x": set(), "design": set()}
    if os.path.isdir(SITE):
        for f in os.listdir(SITE):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.html", f):
                ds["x"].add(f[:10])
    if os.path.isdir(SITE + "/design"):
        for f in os.listdir(SITE + "/design"):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.html", f):
                ds["design"].add(f[:10])
    return ds


def status():
    rd = load(READ, {})
    fb = load(STORE, {})
    gh = load(DATA + "/gh-ratings.json", {})
    ds = known_dates()
    rated = (
        {r["date"] for r in fb.values() if r.get("site") != "test" and not r.get("test") and (r.get("rating") or r.get("fav"))}
        | {d for d, v in gh.items() if v}
    )
    out = {}
    for d in sorted(ds["x"] | ds["design"]):
        legacy = d < "2026-10-22" and d in rated
        out[d] = {
            "has_x": d in ds["x"],
            "has_design": d in ds["design"],
            "x_read": bool(rd.get(d, {}).get("x")) or legacy,
            "design_read": bool(rd.get(d, {}).get("design")) or legacy,
            "rated": d in rated,
        }
    return out


class H(BaseHTTPRequestHandler):
    def j(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def _allowed_origin(self, o: str) -> bool:
        if not o:
            return False
        if o in SIG_ORIGINS:
            return True
        if STATIC_ENABLED and LOCAL_ORIGIN_RE.match(o):
            return True
        return False

    def _browser_origin_ok(self) -> bool:
        o = self.headers.get("Origin") or ""
        ref = self.headers.get("Referer") or ""
        sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if self._allowed_origin(o):
            return True
        if not o:
            if sfs == "same-origin":
                return True
            # 同源 GET 或无 Origin 浏览器跳转
            for base in SIG_ORIGINS:
                if ref == base or ref.startswith(base + "/"):
                    return True
            if STATIC_ENABLED:
                ref_origin = "/".join(ref.split("/", 3)[:3]) if ref else ""
                if not ref or LOCAL_ORIGIN_RE.match(ref_origin):
                    return True
        return False

    def cors(self):
        o = self.headers.get("Origin") or ""
        if o in SIG_ORIGINS or (STATIC_ENABLED and LOCAL_ORIGIN_RE.match(o)):
            return o
        return None

    def end_headers(self):
        if getattr(self, "_cors", None):
            self.send_header("Access-Control-Allow-Origin", self._cors)
            self.send_header("Vary", "Origin")
        super().end_headers()

    def do_OPTIONS(self):
        path = self.path.split("?")[0]
        self._cors = self.cors() if path in ("/api/signal", "/api/signals/state", "/api/feed", "/api/favorites", "/api/theme/current") else None
        if not self._cors:
            return self.j(403, {"error": "origin"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlsplit(self.path)
        path = u.path
        if path == "/api/health":
            return self.j(200, {"ok": True})
        if path == "/api/status":
            o = status()
            o["stale"], o["sync"] = sync_info()
            return self.j(200, o)
        if path.startswith("/go/"):
            return self.go()
        if path == "/api/feed":
            self._cors = self.cors()
            return self.feed_get(u)
        if path == "/api/favorites":
            self._cors = self.cors()
            return self.favorites_get(u)
        if path == "/api/signals/state":
            self._cors = self.cors()
            return self.signal_state_get(u)
        if path == "/api/theme/current":
            self._cors = self.cors()
            return self.theme_current_get(u)
        if path in ("/api/profile", "/api/memories", "/api/search", "/api/memory-evidence", "/api/learned", "/api/preference-brief"):
            return self.prefs_get()
        if STATIC_ENABLED:
            return self.serve_static(path)
        self.j(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path.startswith("/api/read"):
            return self.read()
        if path == "/api/memory":
            return self.mem_add()
        if path == "/api/signal":
            self._cors = self.cors()
            return self.signal()
        if path == "/api/signals/batch":
            return self.signal_batch()
        if path == "/api/feed/ingest":
            return self.feed_ingest()
        if path == "/api/theme/weekly":
            return self.theme_weekly_post()
        if path == "/api/memory/invalidate":
            return self.mem_invalidate()
        if not path.startswith("/api/favorite"):
            return self.j(404, {"error": "not found"})
        if not self.authed():
            return self.j(401, {"error": "auth"})
        code, d = self.body(65536)
        if code != 200:
            return self.j(code, {"error": d})
        date = str(d.get("date", ""))
        site = str(d.get("site", "")).strip()[:100]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or not site:
            return self.j(400, {"error": "date/site"})
        rating = d.get("rating")
        if rating is not None and not (isinstance(rating, int) and 1 <= rating <= 5):
            return self.j(400, {"error": "rating"})
        r = {
            "date": date, "site": site, "url": str(d.get("url") or "")[:300],
            "rating": rating, "fav": d.get("fav") is True,
            "ts": d.get("ts") or datetime.datetime.utcnow().isoformat() + "Z",
            "slug": slug(date, site),
        }
        for k in ("notes", "tokens", "library", "kind", "focus", "reasons"):
            if k in d:
                r[k] = d[k]
        if site == "test":
            r["test"] = True
        with LOCK:
            st = load(STORE, {})
            key = date + "|" + site
            st[key] = r
            os.makedirs(os.path.dirname(STORE), exist_ok=True)
            save(STORE, st)
            fav = qualifies(r)
            if fav and os.path.isdir(SITE):
                try:
                    materialize(r)
                except Exception as ex:
                    sys.stderr.write("materialize: %r\n" % (ex,))
            plog(prefs.design_signals, r, "api:/api/favorite")
        if os.path.isfile(os.path.join(os.path.dirname(__file__), "build.py")) and os.path.isdir(SITE):
            subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "build.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.j(200, {"ok": True, "key": key, "favorite": fav})

    def clen(self):
        v = (self.headers.get("Content-Length") or "0").strip()
        return int(v) if v.isdigit() else None

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def is_bot(self):
        ua = self.headers.get("User-Agent") or ""
        return not ua or bool(BOT_RE.search(ua))

    def limited(self, n=20, bucket=""):
        import time
        ip, now_ts = bucket + self.ip(), time.time()
        with LOCK:
            if len(HITS) > 500:
                for k in [k for k, v in HITS.items() if not v or now_ts - v[-1] >= 60]:
                    HITS.pop(k, None)
            h = [t for t in HITS.get(ip, []) if now_ts - t < 60]
            if len(h) >= n:
                HITS[ip] = h
                return True
            h.append(now_ts)
            HITS[ip] = h
            return False

    def body(self, maxn):
        n = self.clen()
        if n is None:
            return 400, "content-length"
        if n > maxn:
            return 413, "too large"
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return 400, "json"
        if not isinstance(d, dict):
            return 400, "json"
        return 200, d

    def authed(self):
        auth = self.headers.get("Authorization", "")
        return bool(TOKEN) and hmac.compare_digest(auth, "Bearer " + TOKEN)

    def _browser_guard(self, limit_n=60, bucket="b:"):
        if self.authed():
            return True
        if not self._browser_origin_ok():
            self.j(403, {"error": "origin or bearer required"})
            return False
        if not STATIC_ENABLED and self.is_bot():
            self.j(403, {"error": "ua"})
            return False
        if self.limited(limit_n, bucket):
            self.j(429, {"error": "rate"})
            return False
        return True

    def mark(self, date, kind):
        with LOCK:
            rd = load(READ, {})
            e = rd.setdefault(date, {})
            if not e.get(kind):
                e[kind] = datetime.datetime.utcnow().isoformat() + "Z"
                os.makedirs(os.path.dirname(READ), exist_ok=True)
                save(READ, rd)
            ts = e[kind]
        plog(prefs.read_signal, date, kind, ts, "api:read")

    def read(self):
        o, ref = self.headers.get("Origin") or "", self.headers.get("Referer") or ""
        if not (o == ALLOWED or (not o and (ref == ALLOWED or ref.startswith(ALLOWED + "/")))):
            return self.j(403, {"error": "origin"})
        if self.is_bot():
            return self.j(403, {"error": "ua"})
        if self.limited():
            return self.j(429, {"error": "rate"})
        code, d = self.body(200)
        if code != 200:
            return self.j(code, {"error": d})
        date, kind = str(d.get("date", "")), str(d.get("kind", ""))
        if kind not in ("x", "design") or date not in known_dates()[kind]:
            return self.j(400, {"error": "unknown date/kind"})
        self.mark(date, kind)
        self.j(200, {"ok": True})

    def feed_get(self, u):
        if not self._browser_guard(90, "feed:"):
            return
        q = {
            k: v[0][: (32768 if k == "exclude" else 1000)]
            for k, v in parse_qs(u.query).items()
        }
        ch = q.get("channel", "all")
        try:
            limit = max(1, min(30, int(q.get("limit", "8"))))
        except ValueError:
            return self.j(400, {"error": "limit"})
        excl = [x for x in (q.get("exclude") or "").split(",") if x][:1000]
        inc_seen = q.get("include_seen") in ("1", "true", "yes")
        c = pdb()
        try:
            res = feed_ranker.rank_feed(c, channel=ch, limit=limit, exclude_ids=excl, include_seen=inc_seen)
        finally:
            c.close()
        self.j(200, res)

    def favorites_get(self, u):
        if not self._browser_guard(60, "favs:"):
            return
        q = {k: v[0][:200] for k, v in parse_qs(u.query).items()}
        ch = q.get("channel", "all")
        try:
            limit = max(1, min(100, int(q.get("limit", "50"))))
        except ValueError:
            return self.j(400, {"error": "limit"})
        c = pdb()
        try:
            items = feed_ranker.list_favorites(c, channel=ch, limit=limit)
        finally:
            c.close()
        self.j(200, {"channel": ch, "items": items})

    def signal_state_get(self, u):
        if not self._browser_guard(90, "state:"):
            return
        q = {k: v[0][:2000] for k, v in parse_qs(u.query).items()}
        ids = [x.strip() for x in (q.get("ids") or "").split(",") if x.strip()][:120]
        dt = q.get("date")
        src = q.get("source")
        if dt and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dt):
            return self.j(400, {"error": "date"})
        if src and src not in prefs.SOURCE_TYPES:
            return self.j(400, {"error": "source"})
        if not ids and not dt:
            return self.j(400, {"error": "ids or date required"})
        c = pdb()
        try:
            st = prefs.get_item_states(c, item_ids=ids or None, date=dt, source_type=src)
        finally:
            c.close()
        self.j(200, {"states": st})

    def theme_current_get(self, u):
        if not self._browser_guard(90, "theme:"):
            return
        q = {k: v[0][:80] for k, v in parse_qs(u.query).items()}
        week = q.get("week")
        c = pdb()
        try:
            cur = prefs.get_current_theme(c, week=week)
            themes = prefs.list_weekly_themes(c, limit=12)
        finally:
            c.close()
        if not themes:
            themes_dir = find_themes_dir(__file__) or os.path.join(STATIC_WEB_DIR, "themes")
            if themes_dir and os.path.isdir(themes_dir):
                for fn in sorted(os.listdir(themes_dir), reverse=True):
                    if fn.endswith(".json"):
                        try:
                            with open(os.path.join(themes_dir, fn), encoding="utf-8") as tf:
                                themes.append(json.load(tf))
                        except Exception:
                            pass
            if themes:
                if week:
                    cur = next((t for t in themes if t.get("week") == week), themes[0])
                else:
                    cur = next((t for t in themes if t.get("active")), themes[0])
        self.j(200, {"current": cur, "themes": themes})

    def theme_weekly_post(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(20, "tw:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(32 * 1024)
        if code != 200:
            return self.j(code, {"error": d})
        strict = d.get("strict", True) is not False
        c = pdb()
        try:
            saved = prefs.save_weekly_theme(c, d, strict=strict)
        except ValueError as e:
            return self.j(400, {"error": str(e)})
        finally:
            c.close()
        self.j(200, {"ok": True, "theme": saved})

    def feed_ingest(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(20, "ing:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(2 * 1024 * 1024)
        if code != 200:
            return self.j(code, {"error": d})
        items = d.get("items")
        if not isinstance(items, list) or not items:
            return self.j(400, {"error": "items must be non-empty list"})
        if len(items) > 200:
            return self.j(413, {"error": "max 200 items per ingest"})
        c = pdb()
        try:
            res = prefs.ingest_feed_items(c, items)
        except ValueError as e:
            return self.j(400, {"error": str(e)})
        finally:
            c.close()
        self.j(200, {"ok": True, **res})

    def signal(self):
        tok = self.authed()
        if not tok:
            if not self._browser_guard(60, "sig:"):
                return
        elif self.limited(120, "sig:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(4096)
        if code != 200:
            return self.j(code, {"error": d})
        if not tok:
            if d.get("source_type") not in ("news", "design", "blog"):
                return self.j(400, {"error": "source_type (browser: news|design|blog)"})
            if d.get("action") not in BROWSER_ACTIONS:
                return self.j(400, {"error": "action (browser: %s)" % "|".join(BROWSER_ACTIONS)})
            d.pop("user", None)
            d.pop("ts", None)
            d.pop("dedup_key", None)
            d.pop("occurred_at", None)
            meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
            reasons = meta.get("reasons")
            if reasons is not None:
                if not isinstance(reasons, list):
                    return self.j(400, {"error": "meta.reasons must be list"})
                clean_reasons = [str(x).strip() for x in reasons if str(x).strip() in VALID_REASONS][:5]
                meta = {**meta, "reasons": clean_reasons}
            if d.get("action") == "comment":
                note = meta.get("note") if isinstance(meta.get("note"), str) else None
                if not note and isinstance(d.get("note"), str):
                    note = d["note"]
                note = (note or "").strip()
                if not note:
                    return self.j(400, {"error": "comment needs non-empty note (meta.note or note)"})
                if len(note) > 200:
                    return self.j(400, {"error": "note <=200 chars"})
                meta = {**meta, "note": note}
                vote = meta.get("vote")
                if vote not in (None, "like", "dislike"):
                    return self.j(400, {"error": "meta.vote must be like|dislike"})
                d["note"] = note
            d["meta"] = {**meta, "origin": "browser"}
        try:
            c = pdb()
            try:
                r = prefs.add_signal(c, d)
            finally:
                c.close()
        except ValueError as e:
            return self.j(400, {"error": str(e)})
        self.j(200, {"ok": True, **r})

    def prefs_get(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        u = urlsplit(self.path)
        q = {k: v[0][:200] for k, v in parse_qs(u.query).items()}
        try:
            lim = max(1, min(100, int(q.get("limit", "20"))))
            c = pdb()
            try:
                if u.path == "/api/profile":
                    dt = q.get("date")
                    if dt and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dt):
                        return self.j(400, {"error": "date"})
                    o = prefs.profile(c, dt, min(lim, 20))
                elif u.path == "/api/preference-brief":
                    days = max(1, min(90, int(q.get("days", "30"))))
                    o = prefs.preference_brief(c, days=days)
                elif u.path == "/api/learned":
                    o = prefs.learned_keys(c, limit=min(lim, 100))
                elif u.path == "/api/memory-evidence":
                    if not re.fullmatch(r"\d{1,9}", q.get("id", "")):
                        return self.j(400, {"error": "id"})
                    try:
                        o = prefs.memory_evidence(c, int(q["id"]), lim)
                    except ValueError:
                        return self.j(404, {"error": "memory not found"})
                elif u.path == "/api/memories":
                    o = {"memories": prefs.memories(c, q.get("scope"), q.get("polarity"), q.get("q"), limit=lim)}
                else:
                    if not q.get("q"):
                        return self.j(400, {"error": "q"})
                    o = prefs.search(c, q["q"], lim)
            finally:
                c.close()
        except ValueError as e:
            return self.j(400, {"error": str(e)})
        self.j(200, o)

    def signal_batch(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(6, "batch:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(512 * 1024)
        if code != 200:
            return self.j(code, {"error": d})
        sigs = d.get("signals")
        if not isinstance(sigs, list) or not sigs:
            return self.j(400, {"error": "signals must be non-empty list"})
        if len(sigs) > 200:
            return self.j(413, {"error": "max 200 signals per batch"})
        res, errs = [], []
        try:
            c = pdb()
            try:
                for i, s in enumerate(sigs):
                    try:
                        if isinstance(s, dict) and s.get("dedup_key") is not None and not prefs.DEDUP.match(str(s["dedup_key"])):
                            raise ValueError("dedup_key must be <src>:<action>:<external_id>")
                        res.append(prefs.add_signal(c, s, commit=False))
                    except ValueError as e:
                        errs.append({"index": i, "error": str(e)})
                if errs:
                    c.rollback()
                    return self.j(400, {"error": "validation", "details": errs[:20], "accepted": 0})
                c.commit()
            finally:
                c.close()
        except Exception as e:
            sys.stderr.write("batch: %r\n" % (e,))
            return self.j(500, {"error": "db"})
        self.j(200, {"ok": True, "inserted": sum(1 for r in res if "id" in r), "duplicate": sum(1 for r in res if r.get("duplicate"))})

    def mem_add(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(30, "madd:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(4096)
        if code != 200:
            return self.j(code, {"error": d})
        if not isinstance(d.get("text"), str):
            return self.j(400, {"error": "text"})
        cf = d.get("confidence", 0.8)
        if isinstance(cf, bool) or not isinstance(cf, (int, float)):
            return self.j(400, {"error": "confidence"})
        c = pdb()
        try:
            o = prefs.remember(c, d["text"], d.get("polarity") or "like", d.get("scope") or "topic", d.get("tags"), cf, d.get("key"), meta={"origin": "api:/api/memory"})
        except ValueError as e:
            return self.j(400, {"error": str(e)})
        finally:
            c.close()
        self.j(200, {"ok": True, **o})

    def mem_invalidate(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(30, "minv:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(2048)
        if code != 200:
            return self.j(code, {"error": d})
        mid = d.get("id")
        if isinstance(mid, bool) or not isinstance(mid, int):
            return self.j(400, {"error": "id"})
        sb = d.get("superseded_by")
        if sb is not None and (isinstance(sb, bool) or not isinstance(sb, int)):
            return self.j(400, {"error": "superseded_by"})
        c = pdb()
        try:
            o = prefs.invalidate_memory(c, mid, str(d.get("reason") or "user")[:200], sb)
        except ValueError as e:
            return self.j(404, {"error": str(e)})
        finally:
            c.close()
        self.j(200, {"ok": True, **o})

    def serve_static(self, path: str):
        rels = ["feed.html", "index.html"] if path in ("/", "/index.html") else [path.lstrip("/")]
        fp = None
        for rel in rels:
            if not rel or ".." in rel or "\x00" in rel:
                return self.j(403, {"error": "forbidden"})
            _, ext = os.path.splitext(rel.lower())
            if ext not in STATIC_EXTS:
                return self.j(403, {"error": "forbidden"})
            candidates: list[tuple[str, str]] = []
            if rel.startswith("design/"):
                candidates.append((STATIC_DESIGN_DIR, os.path.join(STATIC_DESIGN_DIR, rel[len("design/"):])))
            candidates.append((STATIC_WEB_DIR, os.path.join(STATIC_WEB_DIR, rel)))
            candidates.append((STATIC_DESIGN_DIR, os.path.join(STATIC_DESIGN_DIR, rel)))
            for root_dir, cand in candidates:
                real_root = os.path.realpath(root_dir)
                real_cand = os.path.realpath(cand)
                if real_cand != real_root and not real_cand.startswith(real_root + os.sep):
                    continue
                if os.path.isfile(real_cand):
                    fp = real_cand
                    break
            if fp:
                break
        if not fp:
            return self.j(404, {"error": "not found"})
        ctype, _ = mimetypes.guess_type(fp)
        with open(fp, "rb") as sf:
            data = sf.read()
        self.send_response(200)
        self.send_header("Content-Type", (ctype or "application/octet-stream") + ("; charset=utf-8" if (ctype or "").startswith("text/") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def go(self):
        m = re.fullmatch(r"/go/(x|design)/(\d{4}-\d{2}-\d{2})/?", self.path.split("?", 1)[0])
        if not m:
            return self.j(400, {"error": "bad path"})
        kind, date = m.groups()
        try:
            dd = datetime.date.fromisoformat(date)
        except ValueError:
            return self.j(400, {"error": "bad date"})
        known = date in known_dates()[kind]
        if (known or 0 <= (sh_today() - dd).days <= 1) and not self.is_bot() and not self.limited():
            self.mark(date, kind)
        rel = f"{date}.html" if kind == "x" else f"design/{date}.html"
        loc = f"/{kind}/{date}.html" if known else "https://jidadiao.github.io/x-daily-digest/" + rel
        self.send_response(302)
        self.send_header("Location", loc)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()


def run_server(host: str | None = None, port: int | None = None):
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(FAV, exist_ok=True)
    c = prefs.connect()
    c.close()
    h = host or os.environ.get("DAILY_API_HOST", "127.0.0.1")
    p = int(port or os.environ.get("DAILY_API_PORT", "9090"))
    ThreadingHTTPServer((h, p), H).serve_forever()


if __name__ == "__main__":
    run_server()
