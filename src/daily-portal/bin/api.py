#!/usr/bin/env python3
"""DiaoDaily 叼报 · 统一 HTTP API 服务（:9090）。

涵盖：
- 抖音式信息流：GET/POST /api/feed 和 /api/feed/peek, GET /api/favorites, POST /api/feed/ingest
- 每周主题皮肤：GET /api/theme/current, POST /api/theme/weekly
- 偏好与反馈闭环：POST /api/signal, GET /api/signals/state, GET /api/preference-brief
- 兼容既有端点：/api/favorite, /api/read, /api/status, /api/profile, /api/memories, /api/search, /go/*
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, FAV, SITE, STORE, WWW, find_themes_dir, load, materialize, qualifies, save, slug  # noqa: E402
import design_collab  # noqa: E402
import design_embed  # noqa: E402
import design_vault  # noqa: E402
import feed_ranker  # noqa: E402
import learning  # noqa: E402
import prefs  # noqa: E402

_MEDIA_FALLBACK_KEY = secrets.token_bytes(32)
_MEDIA_UPLOAD_MAX = 5 * 1024 * 1024
_MEDIA_UPLOAD_MIME = {
    "webp": "image/webp",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "mp4": "video/mp4",
    "webm": "video/webm",
}
_SAFE_MEDIA_FILE_RE = re.compile(r"^/api/vault/media-file/(\d{4}-\d{2}-\d{2})/([A-Za-z0-9._-]{1,120})$")
_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)", re.I | re.ASCII)


def _is_ascii_digits(s: str) -> bool:
    return bool(s) and s.isascii() and s.isdigit()


def _media_hmac_key() -> bytes:
    tok = TOKEN or os.environ.get("DAILY_API_TOKEN", "")
    if tok:
        return hashlib.sha256(("dd-media:" + tok).encode("utf-8")).digest()
    return _MEDIA_FALLBACK_KEY


def _canon_media_path(path: str) -> str:
    return unquote(urlsplit(str(path or "")).path)


def _sign_media_path(path: str, ttl: int = 7200) -> str:
    pure = urlsplit(str(path or "")).path
    if not pure:
        return ""
    canon = unquote(pure)
    exp = int(time.time()) + max(60, int(ttl))
    sig = hmac.new(_media_hmac_key(), f"{canon}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{pure}?exp={exp}&sig={sig}"


def _verify_media_sig(path: str, q: dict[str, str], part: str | None = None) -> bool:
    exp_s = (q.get("exp") or "").strip()
    sig = (q.get("sig") or "").strip()
    if not _is_ascii_digits(exp_s) or not sig:
        return False
    if int(exp_s) < int(time.time()):
        return False
    canon = _canon_media_path(path)
    target = f"{canon}#poster" if part == "poster" else canon
    want = hmac.new(_media_hmac_key(), f"{target}|{exp_s}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return hmac.compare_digest(sig, want)


def _sign_media_part(path: str, part: str, ttl: int = 7200) -> str:
    pure = urlsplit(str(path or "")).path
    canon = unquote(pure)
    exp = int(time.time()) + max(60, int(ttl))
    sig = hmac.new(_media_hmac_key(), f"{canon}#{part}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{pure}?part={quote(part, safe='')}&exp={exp}&sig={sig}"


def _magic_ok(ext: str, raw: bytes) -> bool:
    if ext == "webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    if ext == "png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return raw.startswith(b"\xff\xd8\xff")
    if ext == "gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    if ext == "mp4":
        return len(raw) >= 12 and raw[4:8] == b"ftyp"
    if ext == "webm":
        return raw.startswith(b"\x1a\x45\xdf\xa3")
    return False


def _sign_if_vault_media(val: str | None) -> str | None:
    s = str(val or "").strip()
    if not s:
        return val
    u = urlsplit(s)
    if u.path.startswith(("/api/vault/media/", "/api/vault/media-file/")):
        q = parse_qs(u.query)
        if q.get("part") == ["poster"]:
            return _sign_media_part(u.path, "poster")
        return _sign_media_path(u.path)
    return s


def _decorate_media_list(element_id: str, media_list: list | None) -> list[dict]:
    out: list[dict] = []
    enc_id = quote(str(element_id or ""), safe="")
    for idx, entry in enumerate(media_list or []):
        if not isinstance(entry, dict):
            continue
        src = str(entry.get("src") or "").strip()
        if entry.get("inline") or (not src and not entry.get("fav_file")):
            continue
        item = dict(entry)
        if src.startswith(("http://", "https://")):
            item["signed_src"] = src
        elif src.startswith("/api/vault/media-file/"):
            item["signed_src"] = _sign_media_path(src)
        else:
            item["signed_src"] = _sign_media_path(f"/api/vault/media/{enc_id}/{idx}")
        if str(item.get("signed_src") or "").startswith(("/api/vault/media/", "/api/vault/media-file/")):
            # 后端媒体流已在服务端解码 .b64，避免前端重复 base64 解码
            item["encoded"] = ""
        poster = str(entry.get("poster") or "").strip()
        if poster:
            if poster.startswith(("http://", "https://")):
                item["signed_poster"] = poster
            elif poster.startswith("/api/vault/media-file/"):
                item["signed_poster"] = _sign_media_path(poster)
            else:
                item["signed_poster"] = _sign_media_part(f"/api/vault/media/{enc_id}/{idx}", "poster")
        out.append(item)
    return out


def _decorate_feed_items(items: list[dict]) -> None:
    for it in items or []:
        if it.get("channel") != "design":
            continue
        p = it.get("payload")
        if not isinstance(p, dict):
            continue
        for k in ("video_src", "video_b64", "poster", "preview_img", "thumb"):
            if p.get(k):
                p[k] = _sign_if_vault_media(p[k])
        if isinstance(p.get("media"), list) and p["media"]:
            new_media = []
            for m in p["media"]:
                if not isinstance(m, dict):
                    new_media.append(m)
                    continue
                nm = dict(m)
                if nm.get("src"):
                    nm["src"] = _sign_if_vault_media(nm.get("src"))
                    if str(nm["src"] or "").startswith(("/api/vault/media/", "/api/vault/media-file/")):
                        nm["encoded"] = ""
                if nm.get("poster"):
                    nm["poster"] = _sign_if_vault_media(nm.get("poster"))
                new_media.append(nm)
            p["media"] = new_media

TOKEN = os.environ.get("DAILY_API_TOKEN", "")
VAULT_TOKEN = os.environ.get("DAILY_VAULT_TOKEN", "")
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


def _clean_browser_metrics(meta: dict) -> None:
    """非法可选指标按未上报处理，保留卡片上下文和原有投票字段。"""
    for key in ("dwell_ms", "external_ms", "scroll_depth"):
        maximum = 1 if key == "scroll_depth" else learning.MAX_DURATION_MS
        value = learning.bounded_metric(meta.pop(key, None), maximum)
        if value is not None:
            meta[key] = value if key == "scroll_depth" else int(value)
    tool = meta.get("tool")
    if not isinstance(tool, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tool):
        meta.pop("tool", None)
    if not isinstance(meta.get("checkpoint"), bool):
        meta.pop("checkpoint", None)


def pdb():
    return prefs.connect()


EMBED_QUEUE = design_embed.AsyncEmbedQueue(pdb)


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
        b = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        if self.command != "HEAD":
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
        allow_cors = (
            path in ("/api/signal", "/api/signals/state", "/api/feed", "/api/feed/peek", "/api/favorites", "/api/theme/current", "/api/vault/summary", "/api/vault/items")
            or path.startswith(("/api/vault/items/", "/api/vault/media/", "/api/vault/media-file/"))
        )
        self._cors = self.cors() if allow_cors else None
        if not self._cors:
            return self.j(403, {"error": "origin"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Accept-Ranges, Content-Length")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        u = urlsplit(self.path)
        path = u.path
        if path.startswith(("/api/vault/media/", "/api/vault/media-file/")):
            self._cors = self.cors()
            return self.vault_get(u)
        if path.startswith("/api/design/media/"):
            return self.design_get(u)
        if path == "/api/health":
            return self.j(200, {"ok": True})
        self.send_response(405)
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
        if path in ("/api/feed", "/api/feed/peek"):
            return self._serve_feed_query(path, u.query)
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
        if path.startswith("/api/design/"):
            return self.design_get(u)
        if path.startswith("/api/vault/"):
            self._cors = self.cors()
            return self.vault_get(u)
        if path.startswith("/api/collab/"):
            return self.collab_get(u)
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
        if path in ("/api/feed", "/api/feed/peek"):
            return self._serve_feed_query(path)
        if path == "/api/feed/ingest":
            return self.feed_ingest()
        if path == "/api/theme/weekly":
            return self.theme_weekly_post()
        if path == "/api/memory/invalidate":
            return self.mem_invalidate()
        if path.startswith("/api/design/"):
            return self.design_post(path)
        if path.startswith("/api/collab/"):
            return self.collab_post(path)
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
        return int(v) if _is_ascii_digits(v) else None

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

    def authed_vault_read(self):
        if self.authed():
            return True
        vt = VAULT_TOKEN or os.environ.get("DAILY_VAULT_TOKEN", "")
        auth = self.headers.get("Authorization", "")
        return bool(vt) and hmac.compare_digest(auth, "Bearer " + vt)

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

    def _serve_feed_query(self, path, query=None):
        self._cors = self.cors()
        peek = path == "/api/feed/peek"
        if not self._browser_guard(60 if peek else 90, "peek:" if peek else "feed:"):
            return
        if query is None:
            code, q = self.body(128 * 1024)
            if code != 200:
                return self.j(code, {"error": q})
            excl = q.get("exclude", [])
        else:
            q = {k: v[0] for k, v in parse_qs(query).items()}
            excl = [x for x in q.get("exclude", "").split(",") if x]
        if (not isinstance(excl, list) or len(excl) > 2000
                or any(not isinstance(x, str) or not 1 <= len(x) <= 200 for x in excl)):
            return self.j(400, {"error": "exclude"})
        ch = q.get("channel", "all")
        cat = q.get("category")
        if not isinstance(ch, str) or (cat is not None and not isinstance(cat, str)):
            return self.j(400, {"error": "channel/category"})
        params = dict(channel=ch, category=cat, exclude_ids=excl)
        if peek:
            since = q.get("since")
            if since is not None and (not isinstance(since, str) or not feed_ranker._parse_iso(since)):
                return self.j(400, {"error": "since"})
            params["since"] = since
        else:
            limit = q.get("limit", 8)
            if isinstance(limit, bool) or not isinstance(limit, (int, str)):
                return self.j(400, {"error": "limit"})
            try:
                params["limit"] = max(1, min(30, int(limit)))
            except ValueError:
                return self.j(400, {"error": "limit"})
            inc = q.get("include_seen", False)
            if inc not in (True, False, "1", "0", "true", "false", "yes", "no"):
                return self.j(400, {"error": "include_seen"})
            params["include_seen"] = inc in (True, "1", "true", "yes")
        c = pdb()
        try:
            res = (feed_ranker.peek_feed if peek else feed_ranker.rank_feed)(c, **params)
        finally:
            c.close()
        if not peek:
            _decorate_feed_items(res.get("items") or [])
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
        _decorate_feed_items(items)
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
        default_strict = (os.environ.get("DAILY_REJECT_DESIGN_SKETCH") or "0").strip().lower() in ("1", "true", "yes")
        strict_design = bool(d["strict_design"]) if "strict_design" in d else default_strict
        c = pdb()
        try:
            res = prefs.ingest_feed_items(c, items, strict_design=strict_design)
        except ValueError as e:
            return self.j(400, {"error": str(e)})
        finally:
            c.close()
        design_ids = res.pop("design_ids", None)
        if design_ids:
            EMBED_QUEUE.enqueue(design_ids)
        self.j(200, {"ok": True, **res})

    def signal(self):
        tok = self.authed()
        if not tok:
            if not self._browser_guard(120, "sig:"):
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
            _clean_browser_metrics(meta)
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
        if d.get("source_type") == "design" and d.get("item_id") and d.get("action") == "comment":
            EMBED_QUEUE.enqueue([d["item_id"]])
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

    def _parse_bool_opt(self, val):
        if val is None or val == "":
            return None
        if isinstance(val, bool):
            return val
        s = str(val).strip().lower()
        if s in ("1", "true", "yes"):
            return True
        if s in ("0", "false", "no"):
            return False
        return None

    def _safe_under(self, root_dir: str, rel: str) -> str | None:
        if not root_dir or not rel or ".." in rel or "\x00" in rel:
            return None
        real_root = os.path.realpath(root_dir)
        real_cand = os.path.realpath(os.path.join(real_root, rel.lstrip("/")))
        if real_cand != real_root and real_cand.startswith(real_root + os.sep) and os.path.isfile(real_cand):
            return real_cand
        return None

    def _resolve_media_path(self, src: str, fav_file: str | None = None) -> str | None:
        fp = self._safe_under(FAV, str(fav_file)) if fav_file else None
        s = urlsplit(str(src or "").strip()).path
        if not fp and s.startswith("/favorites/"):
            fp = self._safe_under(FAV, s[len("/favorites/"):])
        if not fp and s.startswith("/api/vault/media-file/"):
            fp = self._safe_under(os.path.join(DATA, "design-media"), s[len("/api/vault/media-file/"):])
        if not fp and s.startswith("/design/"):
            rel = s[len("/design/"):]
            fp = self._safe_under(os.path.join(SITE, "design"), rel)
            if not fp and STATIC_ENABLED:
                fp = self._safe_under(STATIC_DESIGN_DIR, rel)
        return fp

    def _parse_range(self, total: int) -> tuple[str, int, int]:
        """解析单段 HTTP Range 头：返回 ('full'|'partial'|'invalid', start, end)。"""
        rng = (self.headers.get("Range") or "").strip()
        if not rng or not rng.lower().startswith("bytes="):
            return "full", 0, max(0, total - 1)
        m = _RANGE_RE.fullmatch(rng)
        if not m:
            return "invalid", 0, 0
        s_part, e_part = m.group(1), m.group(2)
        if not s_part and not e_part:
            return "invalid", 0, 0
        if s_part == "":
            suf = int(e_part)
            if suf <= 0 or total == 0:
                return "invalid", 0, 0
            return "partial", max(0, total - suf), total - 1
        start = int(s_part)
        end = int(e_part) if e_part else (total - 1)
        if start < 0 or end < start or start >= total:
            return "invalid", 0, 0
        return "partial", start, min(end, total - 1)

    def _send_media_headers(self, mode: str, start: int, end: int, total: int, ctype: str) -> int:
        if mode == "invalid":
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{total}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return -1
        length = (end - start + 1) if (mode == "partial" and total > 0) else total
        self.send_response(206 if mode == "partial" else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        if mode == "partial":
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Accept-Ranges, Content-Length")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=3600")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        return length

    def _send_media_bytes(self, raw: bytes, ctype: str):
        total = len(raw)
        mode, start, end = self._parse_range(total)
        length = self._send_media_headers(mode, start, end, total, ctype)
        if length <= 0 or self.command == "HEAD":
            return
        self.wfile.write(raw[start : end + 1] if mode == "partial" else raw)

    def _serve_media_file(self, fp: str | None, encoded: str | None = None):
        if not fp or not fp.lower().endswith((".mp4", ".webm", ".mov", ".webp", ".png", ".jpg", ".jpeg", ".gif", ".mp4.b64", ".webm.b64")):
            return self.j(404, {"error": "media file unavailable"})
        is_b64 = fp.lower().endswith(".b64") or encoded == "b64"
        try:
            mf = open(fp, "rb")
        except OSError:
            return self.j(404, {"error": "media file unavailable"})
        with mf:
            fsize = os.fstat(mf.fileno()).st_size
            if fsize > 25 * 1024 * 1024:
                return self.j(413, {"error": "media too large"})
            if is_b64:
                raw = mf.read()
                stripped = raw.strip()
                if stripped.startswith(b"data:") and b"," in stripped[:120]:
                    stripped = stripped.split(b",", 1)[1]
                try:
                    raw = base64.b64decode(stripped)
                except Exception:
                    return self.j(500, {"error": "corrupt b64 media"})
                name_for_mime = fp[:-4] if fp.lower().endswith(".b64") else fp + ".mp4"
                ctype, _ = mimetypes.guess_type(name_for_mime)
                self._send_media_bytes(raw, ctype or "video/mp4")
                return
            ctype, _ = mimetypes.guess_type(fp)
            mode, start, end = self._parse_range(fsize)
            length = self._send_media_headers(mode, start, end, fsize, ctype or "application/octet-stream")
            if length <= 0 or self.command == "HEAD":
                return
            if start > 0:
                mf.seek(start)
            rem = length
            while rem > 0:
                buf = mf.read(min(65536, rem))
                if not buf:
                    break
                self.wfile.write(buf)
                rem -= len(buf)

    def _design_media_get(self, raw_id: str, raw_idx: str, part: str | None = None):
        if not _is_ascii_digits(raw_idx):
            return self.j(400, {"error": "index"})
        idx = int(raw_idx)
        c = pdb()
        try:
            el = design_vault.get_element(c, raw_id, include_demo=False)
        finally:
            c.close()
        if not el:
            return self.j(404, {"error": "not found"})
        media = el.get("media") or ((el.get("parent") or {}).get("media") or [])
        if idx < 0 or idx >= len(media):
            return self.j(404, {"error": "media not found"})
        entry = media[idx]
        if part == "poster":
            fp = self._resolve_media_path(str(entry.get("poster") or ""))
            return self._serve_media_file(fp)
        fp = self._resolve_media_path(str(entry.get("src") or ""), fav_file=entry.get("fav_file"))
        return self._serve_media_file(fp, encoded=entry.get("encoded"))

    def _design_media_upload(self):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(30, "dmu:"):
            return self.j(429, {"error": "rate"})
        n = self.clen()
        if n is None or n <= 0:
            return self.j(400, {"error": "content-length"})
        if n > _MEDIA_UPLOAD_MAX:
            return self.j(413, {"error": "media exceeds 5MB limit"})
        u = urlsplit(self.path)
        q = {k: v[0][:120] for k, v in parse_qs(u.query).items()}
        dt = (q.get("date") or sh_today().isoformat()).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dt):
            return self.j(400, {"error": "invalid date"})
        try:
            datetime.date.fromisoformat(dt)
        except ValueError:
            return self.j(400, {"error": "invalid date"})
        key_raw = (q.get("key") or "asset").strip()
        key_slug = re.sub(r"[^a-z0-9_-]+", "-", key_raw.lower()).strip("-")[:48] or "asset"
        ext = (q.get("ext") or "").strip().lower().lstrip(".")
        if ext not in _MEDIA_UPLOAD_MIME:
            return self.j(400, {"error": "unsupported ext"})
        chunks: list[bytes] = []
        rem = n
        while rem > 0:
            part_b = self.rfile.read(rem)
            if not part_b:
                break
            chunks.append(part_b)
            rem -= len(part_b)
        raw = b"".join(chunks)
        if len(raw) != n:
            return self.j(400, {"error": "truncated body"})
        if not _magic_ok(ext, raw):
            return self.j(400, {"error": f"file signature mismatch for .{ext}"})
        digest = hashlib.sha256(raw).hexdigest()[:8]
        fname = f"{key_slug}-{digest}.{ext}"
        dest_dir = os.path.join(DATA, "design-media", dt)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, fname)
        tmp = f"{dest}.tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            with open(tmp, "wb") as mf:
                mf.write(raw)
            os.replace(tmp, dest)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
            raise
        rel_url = f"/api/vault/media-file/{dt}/{fname}"
        return self.j(200, {"ok": True, "url": rel_url, "bytes": len(raw), "content_type": _MEDIA_UPLOAD_MIME[ext]})

    def vault_get(self, u):
        """浏览器设计收藏馆只读接口（沿用 _browser_guard；媒体流亦支持短期 HMAC 签名）。"""
        path = u.path
        q = {k: v[0][:400] for k, v in parse_qs(u.query).items()}
        mm = re.fullmatch(r"/api/vault/media/([^/]+)/([0-9]{1,3})", path)
        if mm:
            part = "poster" if q.get("part") == "poster" else None
            if _verify_media_sig(path, q, part=part):
                if self.limited(240, "vms:"):
                    return self.j(429, {"error": "rate"})
            elif not self._browser_guard(120, "vmb:"):
                return
            return self._design_media_get(unquote(mm.group(1)), mm.group(2), part=part)

        mf = _SAFE_MEDIA_FILE_RE.fullmatch(path)
        if mf:
            if _verify_media_sig(path, q):
                if self.limited(240, "vms:"):
                    return self.j(429, {"error": "rate"})
            elif not self._browser_guard(120, "vmb:"):
                return
            fp = self._safe_under(os.path.join(DATA, "design-media"), f"{mf.group(1)}/{mf.group(2)}")
            return self._serve_media_file(fp)

        if not self._browser_guard(90, "vault:"):
            return
        if path == "/api/vault/summary":
            c = pdb()
            try:
                cat = design_vault.catalog(c, platform=q.get("platform"))
                sc = design_collab.model_scorecard(c, days=30)
            finally:
                c.close()
            return self.j(200, {
                "platform_filter": cat["platform_filter"],
                "counts_by_status": cat["counts_by_status"],
                "favorites": cat["favorites"],
                "manual_rules": (cat.get("avoid_guardrails") or {}).get("manual_rules") or [],
                "collab_summary": {
                    "grok_state": sc["grok"]["state"],
                    "grok_reason": sc["grok"]["reason"],
                    "grok_cooldown_until": sc["grok"]["cooldown_until"],
                    "daily_calls": sc["grok"]["daily_calls"],
                    "daily_budget": sc["grok"]["daily_budget"],
                    "total_jobs": sc["total_jobs"],
                    "dual_ratio": sc["dual_ratio"],
                    "by_winner": sc["by_winner"],
                    "avg_score_by_winner": sc["avg_score_by_winner"],
                    "poor_repro_by_winner": sc["poor_repro_by_winner"],
                    "pending_backfill": sc["pending_backfill"],
                },
            })

        if path == "/api/vault/items":
            try:
                lim = max(1, min(60, int(q.get("limit", "24"))))
                off = max(0, int(q.get("offset", "0")))
            except ValueError:
                return self.j(400, {"error": "invalid numeric param"})
            c = pdb()
            try:
                res = design_vault.list_vault_elements(
                    c,
                    status=q.get("status", "favorite"),
                    granularity=q.get("granularity", "entry"),
                    platform=q.get("platform"),
                    category=q.get("category"),
                    atom_role=q.get("atom_role"),
                    surface_tone=q.get("surface_tone"),
                    motion_level=q.get("motion_level"),
                    has_code=self._parse_bool_opt(q.get("has_code")),
                    has_media=self._parse_bool_opt(q.get("has_media")),
                    query=q.get("q", ""),
                    sort=q.get("sort", "recent"),
                    limit=lim,
                    offset=off,
                )
            finally:
                c.close()
            for it in res["items"]:
                it["media"] = _decorate_media_list(it["element_id"], it.get("media"))
                if it.get("parent_id") and it.get("parent_media"):
                    it["parent_media"] = _decorate_media_list(it["parent_id"], it.get("parent_media"))
            return self.j(200, res)

        if path.startswith("/api/vault/items/"):
            raw_id = unquote(path[len("/api/vault/items/"):]).strip("/")
            if not raw_id or "/" in raw_id:
                return self.j(400, {"error": "element_id"})
            c = pdb()
            try:
                el = design_vault.get_element(c, raw_id, include_demo=True)
            finally:
                c.close()
            if not el:
                return self.j(404, {"error": "not found"})
            el["media"] = _decorate_media_list(el["element_id"], el.get("media"))
            if isinstance(el.get("parent"), dict) and el["parent"].get("media"):
                el["parent"]["media"] = _decorate_media_list(el["parent"]["element_id"], el["parent"].get("media"))
            return self.j(200, el)

        return self.j(404, {"error": "not found"})

    def collab_get(self, u):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(120, "colg:"):
            return self.j(429, {"error": "rate"})
        path = u.path
        q = {k: v[0][:200] for k, v in parse_qs(u.query).items()}
        if path == "/api/collab/status":
            try:
                days = max(1, min(365, int(q.get("days", "30"))))
            except ValueError:
                return self.j(400, {"error": "days"})
            c = pdb()
            try:
                return self.j(200, design_collab.model_scorecard(c, days=days))
            finally:
                c.close()
        if path == "/api/collab/jobs":
            try:
                lim = max(1, min(100, int(q.get("limit", "30"))))
            except ValueError:
                return self.j(400, {"error": "limit"})
            c = pdb()
            try:
                items = design_collab.list_jobs(
                    c,
                    date=q.get("date"),
                    task_type=q.get("task_type"),
                    stage=q.get("stage"),
                    assignee=q.get("assignee"),
                    needs_grok_backfill=self._parse_bool_opt(q.get("needs_grok_backfill")),
                    blind_for=q.get("blind_for"),
                    limit=lim,
                )
            finally:
                c.close()
            return self.j(200, {"count": len(items), "items": items})
        if path.startswith("/api/collab/jobs/"):
            jid = unquote(path[len("/api/collab/jobs/"):]).strip("/")
            if not jid or "/" in jid:
                return self.j(400, {"error": "job_id"})
            c = pdb()
            try:
                job = design_collab.get_job(c, jid, blind_for=q.get("blind_for"))
            finally:
                c.close()
            if not job:
                return self.j(404, {"error": "not found"})
            return self.j(200, job)
        return self.j(404, {"error": "not found"})

    def collab_post(self, path: str):
        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(90, "colp:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(512 * 1024)
        if code != 200:
            return self.j(code, {"error": d})
        pm = re.fullmatch(r"/api/collab/provider/([a-z]+)/report", path)
        if pm:
            c = pdb()
            try:
                res = design_collab.report_provider_outcome(
                    c,
                    provider=pm.group(1),
                    ok=bool(d.get("ok", True)),
                    http_status=d.get("http_status"),
                    message=str(d.get("message") or d.get("error") or ""),
                    error_code=d.get("error_code"),
                    status_hint=d.get("status"),
                    retry_after=d.get("retry_after"),
                    action=d.get("action"),
                    daily_budget=d.get("daily_budget"),
                    count_call=bool(d.get("count_call", True)),
                    commit=True,
                )
            except (ValueError, TypeError) as e:
                return self.j(400, {"error": str(e)})
            finally:
                c.close()
            return self.j(200, {"ok": True, "provider": res})
        if path == "/api/collab/jobs":
            c = pdb()
            try:
                job = design_collab.create_or_update_job(c, d, commit=True)
            except (ValueError, TypeError) as e:
                return self.j(400, {"error": str(e)})
            finally:
                c.close()
            return self.j(200, {"ok": True, "job": job})
        sm = re.fullmatch(r"/api/collab/jobs/([^/]+)/submit", path)
        if sm:
            jid = unquote(sm.group(1)).strip()
            c = pdb()
            try:
                job = design_collab.submit_stage(
                    c,
                    job_id=jid,
                    stage=str(d.get("stage") or ""),
                    actor=str(d.get("actor") or "system"),
                    payload=d.get("payload") if isinstance(d.get("payload"), dict) else {},
                    degrade=bool(d.get("degrade")),
                    error_info=d.get("error_info") if isinstance(d.get("error_info"), dict) else None,
                    commit=True,
                )
            except (ValueError, TypeError) as e:
                msg = str(e)
                return self.j(404 if msg.startswith("job not found") else 400, {"error": msg})
            finally:
                c.close()
            return self.j(200, {"ok": True, "job": job})
        return self.j(404, {"error": "not found"})

    def design_get(self, u):
        path = u.path
        if path == "/api/design/elements/unenriched":
            if not self.authed():
                return self.j(401, {"error": "auth"})
            q = {k: v[0][:100] for k, v in parse_qs(u.query).items()}
            try:
                lim = max(1, min(100, int(q.get("limit", "20"))))
            except ValueError:
                return self.j(400, {"error": "limit"})
            inc_rec = self._parse_bool_opt(q.get("include_recommended")) is True
            c = pdb()
            try:
                items = design_vault.list_unenriched(c, limit=lim, include_recommended=inc_rec)
            finally:
                c.close()
            return self.j(200, {"count": len(items), "items": items})

        if not self.authed_vault_read():
            return self.j(401, {"error": "auth"})
        if self.limited(90, "dv:"):
            return self.j(429, {"error": "rate"})
        q = {k: v[0][:400] for k, v in parse_qs(u.query).items()}

        if path == "/api/design/catalog":
            c = pdb()
            try:
                res = design_vault.catalog(c, platform=q.get("platform"))
            finally:
                c.close()
            return self.j(200, res)

        if path == "/api/design/search":
            try:
                lim = max(1, min(25, int(q.get("limit", "6"))))
                div = float(q.get("diversity", "0.28"))
                mpp = int(q.get("max_per_parent", "2"))
            except ValueError:
                return self.j(400, {"error": "invalid numeric param"})
            c = pdb()
            try:
                res = design_vault.search_elements(
                    c,
                    query=q.get("q", ""),
                    intent_query=q.get("intent_q", q.get("intent_query", "")),
                    mechanism_query=q.get("mechanism_q", q.get("mechanism_query", "")),
                    vibe_query=q.get("vibe_q", q.get("vibe_query", "")),
                    weight_preset=q.get("weight_preset", "auto"),
                    diversity=div,
                    platform=q.get("platform"),
                    category=q.get("category"),
                    atom_role=q.get("atom_role"),
                    pattern=q.get("pattern"),
                    focus=q.get("focus"),
                    motion_level=q.get("motion_level"),
                    surface_tone=q.get("surface_tone"),
                    granularity=q.get("granularity", "all"),
                    status=q.get("status", "favorite"),
                    include_recommended=self._parse_bool_opt(q.get("include_recommended")) is True,
                    has_code=self._parse_bool_opt(q.get("has_code")),
                    max_per_parent=mpp,
                    limit=lim,
                )
            finally:
                c.close()
            return self.j(200, res)

        if path == "/api/design/export":
            inc_demo = self._parse_bool_opt(q.get("include_demo")) is True
            c = pdb()
            try:
                res = design_vault.export_snapshot(c, since=q.get("since"), include_demo=inc_demo)
            finally:
                c.close()
            return self.j(200, res)

        mm = re.fullmatch(r"/api/design/media/([^/]+)/([0-9]{1,3})", path)
        if mm:
            return self._design_media_get(unquote(mm.group(1)), mm.group(2), part=("poster" if q.get("part") == "poster" else None))

        if path.startswith("/api/design/elements/"):
            raw_id = unquote(path[len("/api/design/elements/"):]).strip("/")
            if not raw_id or "/" in raw_id:
                return self.j(400, {"error": "element_id"})
            inc_demo = self._parse_bool_opt(q.get("include_demo")) is True
            c = pdb()
            try:
                el = design_vault.get_element(c, raw_id, include_demo=inc_demo)
            finally:
                c.close()
            if not el:
                return self.j(404, {"error": "not found"})
            return self.j(200, el)

        return self.j(404, {"error": "not found"})

    def design_post(self, path: str):
        if path == "/api/design/media":
            return self._design_media_upload()
        if path in ("/api/design/search", "/api/design/match", "/api/design/usage"):
            if not self.authed_vault_read():
                return self.j(401, {"error": "auth"})
            if self.limited(90, "dvp:"):
                return self.j(429, {"error": "rate"})
            code, d = self.body(65536)
            if code != 200:
                return self.j(code, {"error": d})
            if path == "/api/design/usage":
                if (os.environ.get("DAILY_VAULT_ALLOW_USAGE") or "1").strip().lower() in ("0", "false", "no"):
                    return self.j(403, {"error": "usage logging disabled"})
                c = pdb()
                try:
                    res = design_vault.record_usage(c, str(d.get("element_id") or ""), str(d.get("project") or ""), str(d.get("feature") or ""), d.get("note"))
                except ValueError as e:
                    return self.j(400, {"error": str(e)})
                finally:
                    c.close()
                return self.j(200, res)
            c = pdb()
            try:
                if path == "/api/design/search":
                    res = design_vault.search_elements(
                        c,
                        query=str(d.get("query") or d.get("q") or ""),
                        intent_query=str(d.get("intent_query") or ""),
                        mechanism_query=str(d.get("mechanism_query") or ""),
                        vibe_query=str(d.get("vibe_query") or ""),
                        weight_preset=str(d.get("weight_preset") or "auto"),
                        diversity=float(d.get("diversity", 0.28)),
                        platform=d.get("platform"),
                        category=d.get("category"),
                        atom_role=d.get("atom_role"),
                        pattern=d.get("pattern"),
                        focus=d.get("focus"),
                        motion_level=d.get("motion_level"),
                        surface_tone=d.get("surface_tone"),
                        granularity=str(d.get("granularity") or "all"),
                        status=str(d.get("status") or "favorite"),
                        include_recommended=bool(d.get("include_recommended")),
                        has_code=self._parse_bool_opt(d.get("has_code")),
                        max_per_parent=int(d.get("max_per_parent", 2)),
                        limit=int(d.get("limit", 6)),
                    )
                else:
                    res = design_vault.match_slots(
                        c,
                        goal=str(d.get("goal") or ""),
                        platform=str(d.get("platform") or "web"),
                        slots=d.get("slots") or [],
                        surface_tone=d.get("surface_tone"),
                        motion_level=d.get("motion_level"),
                        diversity=float(d.get("diversity", 0.28)),
                        include_recommended=bool(d.get("include_recommended")),
                        limit_per_slot=int(d.get("limit_per_slot", 3)),
                    )
            except (ValueError, TypeError) as e:
                return self.j(400, {"error": str(e)})
            finally:
                c.close()
            return self.j(200, res)

        if not self.authed():
            return self.j(401, {"error": "auth"})
        if self.limited(20, "dvw:"):
            return self.j(429, {"error": "rate"})
        code, d = self.body(512 * 1024)
        if code != 200:
            return self.j(code, {"error": d})

        if path == "/api/design/elements":
            c = pdb()
            try:
                res = design_vault.upsert_manual_element(c, d, commit=True)
            except ValueError as e:
                c.rollback()
                return self.j(400, {"error": str(e)})
            finally:
                c.close()
            EMBED_QUEUE.enqueue(res.get("touched_ids") or [])
            return self.j(200, {"ok": True, **res})

        if path == "/api/design/elements/enrich":
            updates = d.get("updates") if isinstance(d.get("updates"), list) else ([d] if d.get("element_id") else None)
            if not updates or len(updates) > 50:
                return self.j(400, {"error": "updates must contain 1-50 items"})
            by = str(d.get("source") or "muse")
            c = pdb()
            try:
                res = design_vault.apply_enrichment(c, updates, default_by=by, commit=True)
            except ValueError as e:
                c.rollback()
                return self.j(400, {"error": str(e)})
            finally:
                c.close()
            EMBED_QUEUE.enqueue(res.get("touched_ids") or [])
            return self.j(200, {"ok": True, **res})

        if path == "/api/design/reindex-embed":
            ids = d.get("element_ids")
            if ids is not None and not isinstance(ids, list):
                return self.j(400, {"error": "element_ids must be list"})
            if d.get("sync") is True:
                bs = None
                if d.get("batch_size") is not None:
                    try:
                        bs = max(1, min(64, int(d.get("batch_size"))))
                    except (ValueError, TypeError):
                        return self.j(400, {"error": "batch_size must be integer"})
                c = pdb()
                try:
                    stats = design_embed.sync_embeddings(c, element_ids=ids, batch_size=bs)
                finally:
                    c.close()
                return self.j(200, {"ok": True, **stats})
            queued = EMBED_QUEUE.enqueue(ids)
            return self.j(200, {"ok": True, "queued": queued, "enabled": design_embed.embed_config()["enabled"]})

        return self.j(404, {"error": "not found"})

    def serve_static(self, path: str):
        if path in ("/", "/index.html"):
            rels = ["feed.html", "index.html"]
        elif path in ("/vault", "/vault/"):
            rels = ["vault.html"]
        else:
            rels = [path.lstrip("/")]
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
