#!/usr/bin/env python3
"""DiaoDaily 叼报 · 偏好库与持久内容池 (Schema v7).

SQLite at /srv/daily/data/prefs.db (可通过 PREFS_DB 环境变量覆盖).
Stdlib only.
- signals: append-only 用户显式/隐式反馈流水（带 sig_noupd 防改触发器）
- feed_items: 持久内容池（资讯 / 精选博客 / 早晚两批设计灵感），支持随时打开刷屏
- user_impressions: 每条内容的曝光、停留时长、划走/互动状态（取代按天打卡）
- weekly_themes: 每周设计主题皮肤包（稳定主骨架 + 收藏元素换装）
- memories / key_overrides / items: 偏好记忆、人工规则与全文索引
"""
from __future__ import annotations

import argparse
import colorsys
import datetime
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import sqlite3
import sys
import threading
import urllib.parse

try:
    import design_collab
    import design_embed
    import design_synonyms
    import design_vault
    import learning
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import design_collab
    import design_embed
    import design_synonyms
    import design_vault
    import learning

DB = os.environ.get("PREFS_DB", "/srv/daily/data/prefs.db")
DATA = os.environ.get("DAILY_DATA_DIR", "/srv/daily/data")
FAV = os.environ.get("DAILY_FAV_DIR", "/srv/daily/favorites")
SH = datetime.timezone(datetime.timedelta(hours=8))

SOURCE_TYPES = ("news", "design", "github", "chat", "manual", "hf", "hn", "reddit", "linuxdo", "dcr", "blog", "ai")
ACTIONS = (
    "like", "dislike", "unvote", "fav", "unfav", "read", "open", "rate", "skip",
    "star", "bookmark", "submit", "comment", "follow", "upvote", "dismiss",
    "dwell", "interact", "quick_skip",
)
POLARITY = ("like", "avoid", "neutral")
W = {
    "like": 1.0, "dislike": -1.0, "unvote": 0.0, "fav": 1.5, "unfav": -1.5,
    "read": 0.2, "skip": -0.3, "star": 1.0, "bookmark": 1.5,
    "submit": 0.8, "comment": 0.5, "follow": 1.0, "upvote": 0.7, "dismiss": 0.0,
    **{action: learning.ACTION_SIDE[action][1] for action in learning.IMPLICIT_POSITIVE},
    "quick_skip": -learning.ACTION_SIDE["quick_skip"][1],
}
DEDUP = re.compile(r"^[a-z0-9_-]{1,20}:[a-z_-]{1,20}:[^\s]{1,200}$")
SCHEMA_VERSION = 7
SOURCES_YAML = os.environ.get("DAILY_SOURCES_YAML", "/srv/daily/etc/sources.yaml")
MERGE_SIM = 0.75
DEFAULT_CFG = {
    "half_life_by_source": {"github": 90},
    "half_life_days": 14,
    "explore_ratio": 0.15,
    "avoid_after_dislikes": 3,
    "min_abs_score": 0.5,
    "user": "jidadiao",
}
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@#+\-]{0,199}$")

TRACKING_KEYS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "ref", "fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "si",
}
ANIME_HARD_RE = re.compile(
    r"二次元|acg|动画|anime|声优|漫画|周边|剧场版|pv公开|定档|库洛米|mappa|シャンフロ|柊家|药屋",
    re.I,
)
ANDROID_HARD_RE = re.compile(r"安卓去广告|android\s*ad|去广告", re.I)
GENEALOGY_HARD_RE = re.compile(r"族谱|家谱|genealogy", re.I)
RUST_HARD_RE = re.compile(r"\brust\b|用\s*rust\s*", re.I)

SIGCOLS = """
 id INTEGER PRIMARY KEY, ts TEXT NOT NULL, user TEXT NOT NULL DEFAULT 'jidadiao',
 source_type TEXT NOT NULL CHECK(source_type IN (%s)),
 item_id TEXT, item_url TEXT, title TEXT, topic TEXT, tags TEXT NOT NULL DEFAULT '[]', author TEXT,
 action TEXT NOT NULL CHECK(action IN (%s)),
 value REAL, meta TEXT NOT NULL DEFAULT '{}', dedup_key TEXT UNIQUE, occurred_at TEXT""" % (
    ",".join(f"'{x}'" for x in SOURCE_TYPES),
    ",".join(f"'{x}'" for x in ACTIONS),
)

# 分类在写入时提取并建索引。探测按索引读取，避免加载包含视频和 demo 的 payload。
DESIGN_CATEGORY_SQL = "CASE WHEN json_valid(payload) THEN json_extract(payload,'$.category') END"
FEED_INDEXES = f"""
CREATE INDEX IF NOT EXISTS fi_chan_stat_ing ON feed_items(channel, status, ingested_at DESC);
CREATE INDEX IF NOT EXISTS fi_design_category ON feed_items(status, ingested_at DESC, item_id, {DESIGN_CATEGORY_SQL})
 WHERE channel='design';
"""

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS signals(%SIGCOLS%);
CREATE TABLE IF NOT EXISTS memories(
 id INTEGER PRIMARY KEY, text TEXT NOT NULL,
 polarity TEXT NOT NULL CHECK(polarity IN ('like','avoid','neutral')),
 scope TEXT NOT NULL, key TEXT, tags TEXT NOT NULL DEFAULT '[]',
 confidence REAL NOT NULL DEFAULT 0.5, evidence_count INTEGER NOT NULL DEFAULT 0,
 first_seen TEXT, last_seen TEXT, half_life_days REAL NOT NULL DEFAULT 14,
 status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),
 source TEXT NOT NULL CHECK(source IN ('derived','manual')), score REAL, meta TEXT NOT NULL DEFAULT '{}',
 embedding BLOB, UNIQUE(source, scope, key));
CREATE TABLE IF NOT EXISTS items(
 item_id TEXT PRIMARY KEY, url TEXT, title TEXT, summary TEXT, tags TEXT NOT NULL DEFAULT '[]',
 source TEXT, date TEXT, embedding BLOB);
CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS memory_evidence(memory_id INTEGER NOT NULL, signal_id INTEGER NOT NULL, weight REAL, PRIMARY KEY(memory_id, signal_id));
CREATE INDEX IF NOT EXISTS mev_sig ON memory_evidence(signal_id);
CREATE TABLE IF NOT EXISTS sources(name TEXT PRIMARY KEY, kind TEXT, account TEXT, cursor TEXT, last_sync TEXT, last_ok TEXT,
 health TEXT NOT NULL DEFAULT 'unknown' CHECK(health IN ('ok','error','not_configured','disabled','unknown')), error TEXT, meta TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS entities(id INTEGER PRIMARY KEY, name TEXT NOT NULL, aliases TEXT NOT NULL DEFAULT '[]', type TEXT NOT NULL DEFAULT 'topic',
 canonical_id TEXT, meta TEXT NOT NULL DEFAULT '{}', UNIQUE(type, name));
CREATE TABLE IF NOT EXISTS key_overrides(
 key TEXT PRIMARY KEY,
 cleared_at TEXT NOT NULL,
 kind TEXT NOT NULL DEFAULT 'both' CHECK(kind IN ('penalty','boost','both')),
 meta TEXT NOT NULL DEFAULT '{}');

CREATE TABLE IF NOT EXISTS feed_items(
 item_id TEXT PRIMARY KEY,
 channel TEXT NOT NULL CHECK(channel IN ('news','design','blog')),
 source TEXT NOT NULL,
 kind TEXT,
 focus TEXT,
 title TEXT NOT NULL,
 summary TEXT,
 url TEXT,
 url_norm TEXT,
 author TEXT,
 topic TEXT,
 tags TEXT NOT NULL DEFAULT '[]',
 entities TEXT NOT NULL DEFAULT '[]',
 event_cluster TEXT,
 base_score REAL NOT NULL DEFAULT 50.0,
 muse_scores TEXT NOT NULL DEFAULT '{}',
 payload TEXT NOT NULL DEFAULT '{}',
 published_at TEXT,
 ingested_at TEXT NOT NULL,
 date TEXT,
 status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','filtered','archived')));
CREATE INDEX IF NOT EXISTS fi_chan_stat ON feed_items(channel, status, date);
%FEED_INDEXES%
CREATE INDEX IF NOT EXISTS fi_url ON feed_items(url_norm);
CREATE INDEX IF NOT EXISTS fi_cluster ON feed_items(event_cluster);

CREATE TABLE IF NOT EXISTS user_impressions(
 item_id TEXT PRIMARY KEY,
 seen_count INTEGER NOT NULL DEFAULT 0,
 first_seen_at TEXT,
 last_seen_at TEXT,
 max_dwell_ms INTEGER NOT NULL DEFAULT 0,
 opened INTEGER NOT NULL DEFAULT 0,
 interacted INTEGER NOT NULL DEFAULT 0,
 quick_skipped INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS weekly_themes(
 week TEXT PRIMARY KEY,
 name TEXT NOT NULL,
 stance TEXT NOT NULL,
 elements TEXT NOT NULL DEFAULT '[]',
 vars TEXT NOT NULL DEFAULT '{}',
 card_style TEXT NOT NULL DEFAULT 'swiss-clean',
 motion TEXT NOT NULL DEFAULT 'blur-reveal',
 bg_pattern TEXT NOT NULL DEFAULT 'none',
 custom_css TEXT NOT NULL DEFAULT '',
 active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL,
 meta TEXT NOT NULL DEFAULT '{}');

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(text, tags, content='memories', content_rowid='id', tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(title, summary, tags, content='items', content_rowid='rowid', tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS m_ai AFTER INSERT ON memories BEGIN INSERT INTO memories_fts(rowid,text,tags) VALUES(new.id,new.text,new.tags); END;
CREATE TRIGGER IF NOT EXISTS m_ad AFTER DELETE ON memories BEGIN INSERT INTO memories_fts(memories_fts,rowid,text,tags) VALUES('delete',old.id,old.text,old.tags); END;
CREATE TRIGGER IF NOT EXISTS m_au AFTER UPDATE ON memories BEGIN INSERT INTO memories_fts(memories_fts,rowid,text,tags) VALUES('delete',old.id,old.text,old.tags); INSERT INTO memories_fts(rowid,text,tags) VALUES(new.id,new.text,new.tags); END;
CREATE TRIGGER IF NOT EXISTS i_ai AFTER INSERT ON items BEGIN INSERT INTO items_fts(rowid,title,summary,tags) VALUES(new.rowid,new.title,new.summary,new.tags); END;
CREATE TRIGGER IF NOT EXISTS i_ad AFTER DELETE ON items BEGIN INSERT INTO items_fts(items_fts,rowid,title,summary,tags) VALUES('delete',old.rowid,old.title,old.summary,old.tags); END;
CREATE TRIGGER IF NOT EXISTS i_au AFTER UPDATE ON items BEGIN INSERT INTO items_fts(items_fts,rowid,title,summary,tags) VALUES('delete',old.rowid,old.title,old.summary,old.tags); INSERT INTO items_fts(rowid,title,summary,tags) VALUES(new.rowid,new.title,new.summary,new.tags); END;
CREATE TRIGGER IF NOT EXISTS sig_noupd BEFORE UPDATE ON signals BEGIN SELECT RAISE(ABORT,'signals is append-only'); END;
""".replace("%SIGCOLS%", SIGCOLS).replace("%FEED_INDEXES%", FEED_INDEXES)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_INITIALIZED_DBS: set[str] = set()
_INIT_LOCK = threading.Lock()


def connect(path=None, force_init: bool = False):
    target = path or DB
    is_mem = target == ":memory:"
    db_key = ":memory:" if is_mem else os.path.abspath(target)
    file_existed = (not is_mem) and os.path.isfile(db_key) and os.path.getsize(db_key) > 0
    c = sqlite3.connect(target, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=10000")
    if is_mem or force_init or (not file_existed) or (db_key not in _INITIALIZED_DBS):
        with _INIT_LOCK:
            if is_mem or force_init or (not file_existed) or (db_key not in _INITIALIZED_DBS):
                c.executescript(SCHEMA)
                migrate(c)
                for k, v in DEFAULT_CFG.items():
                    c.execute("INSERT OR IGNORE INTO config VALUES(?,?)", (k, json.dumps(v)))
                c.commit()
                if not is_mem:
                    _INITIALIZED_DBS.add(db_key)
    return c


def _cols(c, t):
    return [r[1] for r in c.execute(f"PRAGMA table_info({t})")]


def migrate(c):
    """Idempotent v1..v6 -> v7 migration (preserves signals ids and append-only trigger)."""
    sql = c.execute("SELECT sql FROM sqlite_master WHERE name='signals'").fetchone()[0]
    need_rebuild = (
        "occurred_at" not in sql
        or "'linuxdo'" not in sql
        or "'upvote'" not in sql
        or "'dcr'" not in sql
        or "'blog'" not in sql
        or "'ai'" not in sql
        or "'unvote'" not in sql
        or "'quick_skip'" not in sql
    )
    if need_rebuild:
        n0 = c.execute("SELECT count(*) FROM signals").fetchone()[0]
        has_occ = "occurred_at" in _cols(c, "signals")
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("DROP TRIGGER IF EXISTS sig_noupd")
            c.execute(f"CREATE TABLE signals_v2({SIGCOLS})")
            cols = "id,ts,user,source_type,item_id,item_url,title,topic,tags,author,action,value,meta,dedup_key"
            c.execute(
                f"INSERT INTO signals_v2({cols},occurred_at) SELECT {cols},"
                f"{'coalesce(occurred_at,ts)' if has_occ else 'ts'} FROM signals"
            )
            c.execute("DROP TABLE signals")
            c.execute("ALTER TABLE signals_v2 RENAME TO signals")
            if c.execute("SELECT count(*) FROM signals").fetchone()[0] != n0:
                raise RuntimeError("migration row count mismatch")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    mc = _cols(c, "memories")
    for col in ("valid_from TEXT", "invalid_at TEXT", "supersedes_id INTEGER"):
        if col.split()[0] not in mc:
            c.execute(f"ALTER TABLE memories ADD COLUMN {col}")
    c.execute("UPDATE memories SET valid_from=coalesce(first_seen,last_seen) WHERE valid_from IS NULL")
    c.executescript(
        FEED_INDEXES + """CREATE INDEX IF NOT EXISTS sig_ts ON signals(ts);
        CREATE INDEX IF NOT EXISTS sig_item ON signals(item_id);
        CREATE INDEX IF NOT EXISTS sig_learning_occ ON signals(coalesce(occurred_at,ts),id) WHERE action<>'read';
        CREATE INDEX IF NOT EXISTS sig_occ ON signals(occurred_at);
        CREATE INDEX IF NOT EXISTS sig_src ON signals(source_type, action);
        CREATE TRIGGER IF NOT EXISTS sig_noupd BEFORE UPDATE ON signals BEGIN SELECT RAISE(ABORT,'signals is append-only'); END;"""
    )
    design_vault.ensure_schema(c, commit=False)
    design_collab.ensure_schema(c, commit=False)
    c.execute("INSERT OR REPLACE INTO config VALUES('schema_version',?)", (json.dumps(SCHEMA_VERSION),))
    c.commit()


def load_sources_yaml(path=None):
    try:
        import yaml
        with open(path or SOURCES_YAML, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except (OSError, ImportError):
        return {}
    except Exception as e:
        sys.stderr.write("sources.yaml: %r\n" % (e,))
        return {}


def cfg(c):
    o = {r["k"]: json.loads(r["v"]) for r in c.execute("SELECT k,v FROM config")}
    y = load_sources_yaml()
    for k, v in (y.get("prefs") or {}).items():
        if k in DEFAULT_CFG:
            o[k] = v
    hb = dict(o.get("half_life_by_source") or {})
    for src, sc in (y.get("signals") or {}).items():
        if isinstance(sc, dict) and sc.get("half_life_days"):
            hb[src] = float(sc["half_life_days"])
    o["half_life_by_source"] = hb
    return o


def hl_for(cf, src):
    return float((cf.get("half_life_by_source") or {}).get(src) or cf["half_life_days"])


def _s(v, n):
    return None if v is None else str(v).strip()[:n] or None


def _tags(t):
    if t is None:
        return []
    if isinstance(t, str):
        t = [x for x in re.split(r"[,，\s]+", t) if x]
    if not isinstance(t, list):
        raise ValueError("tags must be list")
    return [str(x).strip()[:40] for x in t if str(x).strip()][:20]


def _ts(v):
    if not v:
        return now()
    v = str(v)[:40]
    try:
        datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
        return v
    except ValueError:
        raise ValueError("ts must be ISO-8601")


def _parse_ts(v):
    d = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def normalize_url(url: str) -> str:
    parts = urllib.parse.urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https"):
        return (url or "").strip()
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", parts.path or "") or "/"
    if host.endswith("reddit.com"):
        m = re.match(r"(/r/[^/]+/comments/[^/]+)", path, re.I)
        if m:
            path = m.group(1).lower()
        host = "reddit.com"
    if host in ("x.com", "twitter.com"):
        host = "x.com"
        path = path.lower()
    if host == "news.ycombinator.com":
        q = urllib.parse.parse_qs(parts.query)
        if "id" in q:
            return f"https://news.ycombinator.com/item?id={q['id'][0]}"
    kept = []
    for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=False):
        if k.lower() in TRACKING_KEYS or k.lower().startswith("utm_"):
            continue
        kept.append((k, v))
    kept.sort()
    return urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(kept), ""))


def add_signal(c, d, dedup_key=None, commit=True):
    """Validate + append one signal. Returns {'id':..} or {'duplicate':True}. Raises ValueError."""
    if not isinstance(d, dict):
        raise ValueError("body must be object")
    st, act = d.get("source_type"), d.get("action")
    if st not in SOURCE_TYPES:
        raise ValueError("source_type")
    if act not in ACTIONS:
        raise ValueError("action")
    iid = _s(d.get("item_id"), 200)
    if iid and not SLUG.match(iid):
        raise ValueError("item_id must be slug-like [A-Za-z0-9._:/@#+-]")
    url = _s(d.get("item_url"), 500)
    if url and not re.match(r"^https?://", url):
        raise ValueError("item_url must be http(s)")
    val = d.get("value")
    if val is not None:
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not -100 <= val <= 100:
            raise ValueError("value")
    if act == "rate" and (val is None or not 1 <= val <= 5):
        raise ValueError("rate needs value 1-5")
    meta = d.get("meta") or {}
    if not isinstance(meta, dict) or len(json.dumps(meta)) > 4096:
        raise ValueError("meta must be object <=4KB")
    if act == "comment":
        note = meta.get("note") if isinstance(meta.get("note"), str) else None
        if not note and isinstance(d.get("note"), str):
            note = d["note"]
        note = (note or "").strip()
        if not note:
            raise ValueError("comment needs non-empty note (meta.note or note)")
        if len(note) > 200:
            raise ValueError("note <=200 chars")
        meta = {**meta, "note": note}
        if meta.get("vote") not in (None, "like", "dislike"):
            raise ValueError("meta.vote must be like|dislike")
    wf = meta.get("weight_factor")
    if wf is not None and (isinstance(wf, bool) or not isinstance(wf, (int, float)) or not 0 <= wf <= 2):
        raise ValueError("meta.weight_factor 0-2")
    dedup_key = dedup_key or d.get("dedup_key")
    if dedup_key is not None and (not isinstance(dedup_key, str) or len(dedup_key) > 250):
        raise ValueError("dedup_key")
    ts = _ts(d.get("ts"))
    occ = _ts(d.get("occurred_at")) if d.get("occurred_at") else ts
    row = (
        ts,
        _s(d.get("user"), 40) or "jidadiao",
        st,
        iid,
        url,
        _s(d.get("title"), 300),
        _s(d.get("topic"), 80),
        json.dumps(_tags(d.get("tags")), ensure_ascii=False),
        _s(d.get("author"), 120),
        act,
        val,
        json.dumps(meta, ensure_ascii=False),
        dedup_key,
        occ,
    )
    cur = c.execute(
        "INSERT OR IGNORE INTO signals(ts,user,source_type,item_id,item_url,title,topic,tags,author,action,value,meta,dedup_key,occurred_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        row,
    )
    # 重试命中 dedup_key 时流水未写入，曝光也不能重复累加。
    if cur.rowcount and iid and not meta.get("test") and not meta.get("candidate"):
        if act in learning.IMPLICIT_ACTIONS or act in ("read", "like", "dislike", "fav", "rate", "comment"):
            record_impression(
                c, iid, dwell_ms=learning.bounded_metric(meta.get("dwell_ms"), learning.MAX_DURATION_MS) or 0,
                opened=act == "open", interacted=act == "interact", quick_skipped=act == "quick_skip",
                checkpoint=meta.get("checkpoint") is True, commit=False,
            )

    # 同步刷新 Design Vault 中对应条目的收藏/评分/短评状态
    if cur.rowcount and st == "design" and iid and not meta.get("test") and not meta.get("candidate") and act in ("fav", "unfav", "rate", "unvote", "like", "dislike", "comment"):
        design_vault.sync_signal_state(c, iid, commit=False)

    if commit:
        c.commit()
    return {"id": cur.lastrowid} if cur.rowcount else {"duplicate": True}


def record_impression(
    c,
    item_id: str,
    dwell_ms: int = 0,
    opened: bool = False,
    interacted: bool = False,
    quick_skipped: bool = False,
    seen_delta: int = 1,
    commit: bool = True,
    *,
    checkpoint: bool = False,
):
    if not item_id:
        return
    t = now()
    dwell_ms = max(0, min(learning.MAX_DURATION_MS, int(dwell_ms or 0)))
    # 首次 checkpoint 也记一次曝光。原子 UPSERT 在已有记录上仅推进最大停留时间。
    updates = "max_dwell_ms = max(user_impressions.max_dwell_ms, excluded.max_dwell_ms)"
    if not checkpoint:
        updates += """,
          seen_count = user_impressions.seen_count + excluded.seen_count,
          last_seen_at = excluded.last_seen_at,
          opened = max(user_impressions.opened, excluded.opened),
          interacted = max(user_impressions.interacted, excluded.interacted),
          quick_skipped = CASE WHEN excluded.opened=1 OR excluded.interacted=1 OR excluded.max_dwell_ms>=4000
                               THEN 0 ELSE max(user_impressions.quick_skipped, excluded.quick_skipped) END"""
    c.execute(
        """INSERT INTO user_impressions(item_id,seen_count,first_seen_at,last_seen_at,max_dwell_ms,opened,interacted,quick_skipped)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(item_id) DO UPDATE SET """ + updates,
        (
            item_id, max(0, seen_delta), t, t, dwell_ms,
            1 if opened else 0, 1 if interacted else 0, 1 if quick_skipped else 0,
        ),
    )
    if commit:
        c.commit()


def upsert_item(c, item_id, url=None, title=None, summary=None, tags=None, source=None, date=None, commit=True):
    c.execute(
        """INSERT INTO items(item_id,url,title,summary,tags,source,date) VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(item_id) DO UPDATE SET url=coalesce(excluded.url,url), title=coalesce(excluded.title,title),
        summary=coalesce(excluded.summary,summary), tags=CASE WHEN excluded.tags='[]' THEN tags ELSE excluded.tags END,
        source=coalesce(excluded.source,source), date=coalesce(excluded.date,date)""",
        (item_id, _s(url, 500), _s(title, 300), _s(summary, 2000), json.dumps(_tags(tags), ensure_ascii=False), source, date),
    )
    if commit:
        c.commit()


def _safe_float(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (ValueError, TypeError):
        return None
    return f if math.isfinite(f) else None


def _payload_has_media(p: dict) -> bool:
    if not isinstance(p, dict):
        return False
    if any(bool(str(p.get(k) or "").strip()) for k in ("video_src", "video_b64", "poster", "preview_img", "thumb")):
        return True
    mlist = p.get("media")
    if isinstance(mlist, list):
        return any(
            isinstance(m, dict) and any(bool(str(m.get(mk) or "").strip()) for mk in ("src", "fav_file", "poster", "signed_src"))
            for m in mlist
        )
    return False


# ---------- 持久内容池（feed_items）----------
def hard_block_reason(item: dict) -> str | None:
    title = str(item.get("title") or "")
    raw_tags = item.get("tags") or []
    if isinstance(raw_tags, str):
        try:
            raw_tags = json.loads(raw_tags)
        except Exception:
            raw_tags = [x for x in re.split(r"[,，\s]+", raw_tags) if x]
    tag_list = [str(t).strip() for t in raw_tags if str(t).strip()]
    tags = " ".join(tag_list)
    blob = " ".join([
        title,
        str(item.get("summary") or ""),
        str(item.get("topic") or ""),
        tags,
    ])
    topic = str(item.get("topic") or "")
    if ANIME_HARD_RE.search(blob) or topic.upper() in ("ACG", "二次元", "ANIME"):
        return "anime"
    if ANDROID_HARD_RE.search(blob):
        return "android_adblock"
    if GENEALOGY_HARD_RE.search(blob):
        return "genealogy"
    if RUST_HARD_RE.search(title) or any(re.fullmatch(r"(?:(?:topic|lang):)?rust", t, re.I) for t in tag_list):
        return "rust"
    ms = item.get("muse_scores") or {}
    if isinstance(ms, dict):
        sr = _safe_float(ms.get("slop_risk"))
        if sr is not None and sr >= 7:
            return "slop_risk"
        gs = ms.get("grok_scores") if isinstance(ms.get("grok_scores"), dict) else {}
        g_vals = [v for v in (_safe_float(ms.get("grok_slop_risk")), _safe_float(gs.get("slop_risk"))) if v is not None]
        if g_vals and max(g_vals) >= 7:
            return "grok_slop_risk"
    return None


def _default_feed_id(it: dict) -> str:
    src = str(it.get("source") or it.get("channel") or "news").lower()
    raw = str(it.get("item_id") or it.get("id") or "")
    if raw and SLUG.match(raw):
        if ":" in raw:
            return raw[:200]
        return f"{src}:{raw}"[:200]
    basis = normalize_url(it.get("url") or "") or (it.get("title") or "")
    return f"{src}:{hashlib.sha1(basis.encode()).hexdigest()[:12]}"


_KNOB_VAR_RE = re.compile(r"^--?[a-zA-Z0-9_-]+$")
_DESIGN_TOP_KEYS = (
    "demo_html", "code", "knobs", "video_src", "video_b64", "poster", "preview_img",
    "thumb", "how", "fresh", "params", "ref", "media", "category", "subtopic", "presentation",
    "default_view", "palette", "type_scale", "stage_bg", "demo_scale", "design_width",
    "craft_meta", "fidelity", "fidelity_issues", "enriched_by", "platform",
    "design_principle", "adapt_notes", "avoid_when", "atoms", "hard_pass", "hard_failures",
)
_NEWS_METRIC_KEYS = (
    "stars", "stars_today", "points", "comments", "likes", "reposts",
    "replies", "upvotes", "bookmarks", "views", "read_min", "word_count",
)
_NEWS_TOP_KEYS = (
    "metrics", "site", "also", "quote", "bullets", "discuss",
    "via", "image", "preview_img", "media",
)
_HTTP_URL_RE = re.compile(r"^https?://[^\s\x00-\x1f\x7f]+$", re.I)


def _positive_metric_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, int):
        return v if 0 < v <= 10**15 else None
    if not math.isfinite(v) or v <= 0 or v > 1e15:
        return None
    return int(v) if v.is_integer() else round(v, 1)


def _strip_nonfinite(obj):
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _strip_nonfinite(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_nonfinite(v) for v in obj]
    return obj


def _clean_http_url(val, limit: int = 500) -> str | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s or len(s) > limit or not _HTTP_URL_RE.match(s):
        return None
    return s


def _normalize_news_payload(it: dict, raw_payload: dict) -> dict:
    """统一规整资讯/博客 payload（层级、数值有限性、URL 协议与长度边界）。"""
    p = dict(raw_payload)
    raw_m = p.get("metrics")
    src_m = raw_m if isinstance(raw_m, dict) else {}
    metrics: dict = {}
    for mk in _NEWS_METRIC_KEYS:
        val = _positive_metric_num(src_m.get(mk))
        if val is None:
            top_v = p.get(mk)
            if top_v is None:
                top_v = it.get(mk)
            if mk == "reposts" and _positive_metric_num(top_v) is None:
                rt = src_m.get("retweets")
                top_v = rt if _positive_metric_num(rt) is not None else it.get("retweets")
            val = _positive_metric_num(top_v)
        if val is not None:
            metrics[mk] = val
        p.pop(mk, None)
    lang_raw = src_m.get("language") if isinstance(src_m.get("language"), str) else (
        p.get("language") if isinstance(p.get("language"), str) else it.get("language")
    )
    p.pop("language", None)
    if isinstance(lang_raw, str) and lang_raw.strip():
        metrics["language"] = lang_raw.strip()[:40]
    if metrics:
        p["metrics"] = metrics
    else:
        p.pop("metrics", None)

    for tk, lim in (("via", 60), ("site", 120), ("quote", 600)):
        raw_v = p.get(tk) if tk in p else it.get(tk)
        if isinstance(raw_v, str) and raw_v.strip():
            p[tk] = raw_v.strip()[:lim]
        else:
            p.pop(tk, None)

    raw_disc = p.get("discuss") if "discuss" in p else it.get("discuss")
    disc = _clean_http_url(raw_disc, 500)
    if disc:
        p["discuss"] = disc
    else:
        p.pop("discuss", None)

    raw_bullets = p.get("bullets") if "bullets" in p else it.get("bullets")
    if isinstance(raw_bullets, list):
        bullets = [b.strip()[:300] for b in raw_bullets if isinstance(b, str) and b.strip()][:6]
        if bullets:
            p["bullets"] = bullets
        else:
            p.pop("bullets", None)
    else:
        p.pop("bullets", None)

    raw_also = p.get("also") if "also" in p else it.get("also")
    if isinstance(raw_also, list):
        cleaned_also = []
        for a in raw_also:
            if not isinstance(a, dict):
                continue
            entry: dict[str, str] = {}
            for k in ("source", "title", "label"):
                v = a.get(k)
                if isinstance(v, str) and v.strip():
                    entry[k] = v.strip()[:240]
            u = _clean_http_url(a.get("url"), 500)
            if u:
                entry["url"] = u
            if entry.get("url") or entry.get("title") or entry.get("label"):
                cleaned_also.append(entry)
            if len(cleaned_also) >= 6:
                break
        if cleaned_also:
            p["also"] = cleaned_also
        else:
            p.pop("also", None)
    else:
        p.pop("also", None)

    raw_media = p.get("media") if "media" in p else it.get("media")
    if isinstance(raw_media, list):
        cleaned_media = []
        for m in raw_media:
            if isinstance(m, str):
                u = _clean_http_url(m, 600)
                if u:
                    cleaned_media.append(u)
            elif isinstance(m, dict):
                u = _clean_http_url(m.get("src") or m.get("url"), 600)
                if not u:
                    continue
                item_m: dict[str, str] = {"src": u}
                poster = _clean_http_url(m.get("poster"), 600)
                if poster:
                    item_m["poster"] = poster
                for k in ("alt", "kind", "type"):
                    v = m.get(k)
                    if isinstance(v, str) and v.strip():
                        item_m[k] = v.strip()[:140]
                cleaned_media.append(item_m)
            if len(cleaned_media) >= 4:
                break
        if cleaned_media:
            p["media"] = cleaned_media
        else:
            p.pop("media", None)
    else:
        p.pop("media", None)

    for ik in ("image", "preview_img"):
        raw_img = p.get(ik) if ik in p else it.get(ik)
        img_u = _clean_http_url(raw_img, 600)
        if img_u:
            p[ik] = img_u
        else:
            p.pop(ik, None)

    return _strip_nonfinite(p)


DESIGN_V5_DATE = "2026-12-12"
DESIGN_V52_DATE = "2026-12-19"


def design_quotas(config: dict, batch: str | None, count: int) -> tuple[dict, dict]:
    """选题和构建共享的 v5.2 平台与焦点约束，短批不修改原配置。"""
    scope = "batch" if batch else "daily"
    kinds = {k: dict(q) for k, q in config["kind_quota"][scope].items()}
    prefix = "batch_" if batch else ""
    focus = {k: config["focus_quota"][prefix + k] for k in ("min_ix", "min_ui", "max_both")}
    if batch and count <= 5:
        kinds["Web"]["max"] = 3
        kinds["macOS"]["target"] = 1
        focus.update(min_ix=2, min_ui=2)
    return kinds, focus


# VPS 可仅部署 bin/。未同步设计配置或未安装 PyYAML 时仍保护已知目录。
_V52_DIRECTORIES = frozenset("""
rauno.me emilkowal.ski jakub.kr craftofui.dev pttrns.com framebin.co gummble.com
before.click paywallscreens.com iosicongallery.com macosmenubar.com designops.world
macupdate.com setapp.com macstories.net lucide-animated.com lordicon.com iconoir.com
""".split())
_DIRECTORY_FALLBACK = frozenset("""
21st.dev 60fps.design animate-ui.com awwwards.com base-ui.com beautifulwebtype.com behance.net
bentogrids.com builtformars.com checklist.design codepen.io component.gallery cosmos.so coss.com
cult-ui.com curated.design darkmodedesign.com datawrapper.de designspells.com designsystems.surf
dribbble.com flowingdata.com fontpair.co fontshare.com fontsinuse.com footer.design godly.website
growth.design happyhues.co hover.dev httpster.net kibo-ui.com land-book.com lawsofux.com layers.to
lucide.dev macmenubar.com macosicons.com magicui.design maxibestof.one minimal.gallery mobbin.com
motion-primitives.com motion.dev navbar.gallery nicelydone.club observablehq.com ogimage.gallery
pageflows.com pangrampangram.com phosphoricons.com primer.style reactbits.dev recent.design
refero.design ripplix.com rive.app river.datawrapper.de saasframe.io saasinterface.com
screenlane.com screensdesign.com shopify.dev siteinspire.com skiper-ui.com smoothui.dev svgl.app
tabler.io tremor.so tympanus.net typewolf.com ui-patterns.com ui.aceternity.com uilabs.dev
uiverse.io userinterface.wiki vercel.com
""".split()) | _V52_DIRECTORIES
_V5_LIST_PARTS = frozenset("""
    community components examples case-studies browse explore screens flows collections
    collection gallery inspiration design designs templates ui-elements ui icons apps
    web ios android macos categories search popular latest featured index index.html
    home all page pages sites websites resources library docs api polaris codrops river
    geist introduction r
""".split())
_LIST_PARTS = _V5_LIST_PARTS | frozenset("""
    motion interactions cards colors navbars footers typography layouts editor showcase
    curated trending new top craft work projects articles blog spells patterns
""".split())


def design_url_parts(url: str) -> tuple[str, str]:
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".").removeprefix("www.")
    except ValueError:
        return "", ""
    path = posixpath.normpath("/" + urllib.parse.unquote(parsed.path).strip("/")).lower()
    return host, path


@lru_cache(maxsize=4)
def _directory_rules(path: Path, mtime_ns: int) -> dict[str, set[str]]:
    rules = {host: {"/"} for host in _DIRECTORY_FALLBACK}
    if mtime_ns:
        try:
            import yaml
        except ImportError:
            return rules
        try:
            cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for group in cfg["sources"].values():
                for site in group.get("sites") or group.get("apps") or [group]:
                    if site.get("source_type") == "directory":
                        host, route = design_url_parts(site.get("url"))
                        if host:
                            rules.setdefault(host, {"/"}).add(route)
        except (yaml.YAMLError, OSError, KeyError, AttributeError, TypeError, ValueError) as exc:
            print(f"[design] 使用内置目录清单 ({type(exc).__name__})", file=sys.stderr)
    return rules


def directory_host(url: str, *, v52: bool = True) -> str:
    host, route = design_url_parts(url)
    if not v52 and host in _V52_DIRECTORIES:
        return ""
    # Rive 和 Vercel 同时提供独立产品与作品目录。
    prefix = {"rive.app": "/community", "vercel.com": "/geist"}.get(host)
    if prefix and route != prefix and not route.startswith(prefix + "/"):
        return ""
    return host if host in _design_directories() else ""


def _design_directories() -> dict[str, set[str]]:
    root = os.environ.get("DESIGN_ROOT") or Path(__file__).resolve().parents[2] / "design"
    path = Path(os.environ.get("DESIGN_SOURCES_YAML") or Path(root) / "sources.yaml")
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        stamp = 0
    return _directory_rules(path, stamp)


def is_directory_homepage_url(url: str, *, v52: bool = True) -> bool:
    host = directory_host(url, v52=v52)
    if not host:
        return False
    _, path = design_url_parts(url)
    if path in _design_directories()[host]:
        return True
    parts = path.strip("/").split("/")
    if len(parts) > 1 and parts[-2] == "page" and parts[-1].isdigit():
        parts = parts[:-2]
    list_parts = _LIST_PARTS if v52 else _V5_LIST_PARTS
    return all(segment in list_parts for segment in parts)


_PLACEHOLDER = re.compile(r"(?:(?:todo|tbd|na|none|null|placeholder|待补充?|待定|待填写?|示例|参数|占位符?|暂无|无)\d*)+")


def _content_key(text: str) -> str:
    """去掉分隔符再识别重复或混用的占位词，例如 TODO / TBD、待补充…。"""
    compact = re.sub(r"[\W_]+", "", text.casefold())
    return "" if _PLACEHOLDER.fullmatch(compact) else compact


def _has_parameter_value(value) -> bool:
    if isinstance(value, dict):
        return any(_has_parameter_value(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_parameter_value(v) for v in value)
    if isinstance(value, str):
        return bool(_content_key(value))
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _valid_parameter(value) -> str:
    if isinstance(value, dict):
        label = value.get("name") or value.get("label") or value.get("key")
        raw = value.get("value")
        if not isinstance(label, str) or not label.strip() or not _has_parameter_value(raw):
            return ""
        value = f"{label}: {raw}"
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split()).casefold()
    if len(text) < 3 or not _content_key(text):
        return ""
    # 单独检查值，避免用参数名给占位符凑字数。统一对象、全角冒号和空格写法后再去重。
    parts = re.split(r"[:：=＝]", text, maxsplit=1)
    if len(parts) == 1:
        parts = text.split(" ", 1)
    if len(parts) == 2:
        label, raw = (s.strip() for s in parts)
        return f"{label}:{raw}" if label and _content_key(raw) else ""
    return text


def _valid_code(code) -> bool:
    if not isinstance(code, str):
        return False
    body = re.sub(r"/\*.*?\*/|<!--.*?-->", "", code, flags=re.S)
    lines = [line.strip() for line in body.splitlines()
             if re.search(r"\w", line) and not line.lstrip().startswith("//")]
    return (len(set(lines)) >= 4 and len("".join(lines)) >= 40
            and bool(re.search(r"(?:[\w-]+\s*:\s*\S|<[\w-]+|[=\(\{])", body)))


_INTERACTION_MARKER = re.compile(
    r"@(?:-webkit-)?keyframes\b|(?<![\w-])(?:transition|animation)(?:-[\w-]+)?\s*:(?!\s*none\b)|"
    r":(?:hover|active|focus(?:-visible|-within)?|checked)\b|"
    r"<(?:script|button|input|select|textarea|details)\b|"
    r"\bon(?:click|touchstart|pointer\w+)\s*=", re.I
)


def design_quality_issues(url: str, p: dict, *, date: str | None = None) -> list[str]:
    """v5 构建与入库共享的单条校验。截图无法抵消内容或复刻缺陷。"""
    issues = []
    v52 = (date or p.get("date") or DESIGN_V52_DATE) >= DESIGN_V52_DATE
    if is_directory_homepage_url(url, v52=v52):
        issues.append("directory_homepage_rejected")
    params = p.get("params")
    if not isinstance(params, list) or len(set(map(_valid_parameter, params)) - {""}) < 2:
        issues.append("insufficient_params")

    def substantive(key):
        value = p.get(key)
        content = _content_key(value) if isinstance(value, str) else ""
        return len(content) >= 8 and not re.fullmatch(r"(.{1,16})\1+", content)

    if not substantive("design_principle") and not (substantive("how") and substantive("fresh")):
        issues.append("missing_design_analysis")
    if p.get("category") in ("color_surface", "typography") and not design_collab.has_token_stage(p):
        issues.append("insufficient_palette" if p["category"] == "color_surface" else "insufficient_type_scale")
    demo = str(p.get("demo_html") or "").strip()
    if demo:
        if v52 and (p.get("category") in ("interaction", "motion") or p.get("focus") == "交互"):
            body = re.sub(r"/\*.*?\*/|<!--.*?-->", "", demo, flags=re.S)
            if not _INTERACTION_MARKER.search(body):
                issues.append("static_interaction_demo")
        if not _valid_code(p.get("code")):
            issues.append("insufficient_code")
        issues.extend(design_collab.demo_verification_issues(p))
    if p.get("fidelity") in ("sketch", "rejected"):
        issues.append("design_sketch_rejected")
    reported = p.get("fidelity_issues")
    if isinstance(reported, list):
        issues.extend(x[:200] for x in reported if isinstance(x, str) and x.strip())
    return list(dict.fromkeys(issues))


def _normalize_and_assess_design(it: dict, payload: dict, title: str, summary: str, tags: list[str]) -> tuple[dict, str | None, list[str]]:
    """清洗设计载荷（剔除畸形 knobs、补全 8 大类）并评定 fidelity 等级。"""
    p = dict(payload) if isinstance(payload, dict) else {}
    for pk in _DESIGN_TOP_KEYS:
        if pk not in p and it.get(pk) is not None:
            p[pk] = it[pk]

    raw_cat = p.get("category") or it.get("category")
    p["category"] = design_synonyms.normalize_category(raw_cat, f"{title} {summary} {' '.join(tags)}")

    dt = str(it.get("date") or it.get("published_at") or datetime.datetime.now(SH).date())[:10]
    url = it.get("url") or it.get("item_url") or p.get("url")
    issues = []
    if dt >= DESIGN_V5_DATE:
        fields = {**p, "focus": it.get("focus") or p.get("focus")}
        issues = design_quality_issues(url, fields, date=dt)
    elif is_directory_homepage_url(url, v52=False):
        issues.append("directory_homepage_rejected")

    # 仅保留带合法 --var 的 dict knob，过滤类似 ["淡化程度", "行间距"] 的脏数组
    if "knobs" in p:
        raw_knobs = p.get("knobs")
        clean_knobs: list[dict] = []
        had_bad = False
        if isinstance(raw_knobs, list):
            for k in raw_knobs:
                if not isinstance(k, dict):
                    had_bad = True
                    continue
                v = str(k.get("var") or k.get("name") or "").strip()
                if not v or not _KNOB_VAR_RE.fullmatch(v):
                    had_bad = True
                    continue
                if not v.startswith("--"):
                    v = "--" + v.lstrip("-")
                clean_knobs.append({**k, "var": v})
        elif raw_knobs is not None:
            had_bad = True
        p["knobs"] = clean_knobs
        if had_bad:
            issues.append("invalid_knobs_removed")

    has_media = _payload_has_media(p)
    has_token_stage = design_collab.has_token_stage(p)
    demo = str(p.get("demo_html") or "").strip()
    code_s = str(p.get("code") or "").strip()

    if demo:
        # 历史条目不追补 v5 内容字段，有协作记录的复刻仍按验真结果降级，保留原图。
        if dt < DESIGN_V5_DATE and p.get("craft_meta") is not None:
            issues.extend(design_collab.demo_verification_issues(p))
        if not re.search(r"<style\b", demo, re.I):
            issues.append("missing_style_block")
        if len(demo) < 320:
            issues.append("demo_too_short")
        unbound = [
            k["var"] for k in (p.get("knobs") or [])
            if not re.search(rf"var\s*\(\s*{re.escape(k['var'])}(?=\s*[,)])", demo, re.I)
        ]
        if unbound:
            issues.append("unbound_knob_vars:" + ",".join(unbound[:4]))
        if code_s:
            code_eff = "\n".join(
                ln.strip() for ln in code_s.splitlines()
                if ln.strip() and not ln.strip().startswith("//")
            )
            if code_eff and "\n" not in code_eff and "<" not in code_eff and "{" not in code_eff:
                issues.append("pseudocode_snippet")
    if not (demo or has_media or has_token_stage) and dt >= DESIGN_V5_DATE:
        issues.append("missing_design_stage")
    if issues:
        fidelity = "sketch"
    elif p.get("fidelity") == "reference_only":
        fidelity = "reference_only"
    elif demo or has_token_stage:
        fidelity = "verified"
    elif has_media:
        fidelity = "reference_only"
        p.setdefault("presentation", "media")
    else:
        fidelity = str(p.get("fidelity") or "") or None

    if fidelity:
        p["fidelity"] = fidelity
        p["default_view"] = design_collab.default_design_view({**p, "kind": it.get("kind") or p.get("kind")}, fidelity)
    if issues:
        p["fidelity_issues"] = issues
    return p, fidelity, issues


def ingest_feed_items(c, items: list[dict], commit: bool = True, strict_design: bool = False) -> dict:
    """幂等写入持久内容池 feed_items（自动硬规则拦截 + URL/event_cluster 去重 + 设计保真清洗）。"""
    stats = {"inserted": 0, "updated": 0, "filtered": 0, "duplicates": 0, "reasons": {}, "warnings": []}
    t = now()
    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")

    for raw in items or []:
        it = dict(raw)
        reason = hard_block_reason(it)
        if reason:
            stats["filtered"] += 1
            stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
            continue

        channel = str(it.get("channel") or "").lower().strip()
        src = str(it.get("source") or ("design" if channel == "design" else "news")).lower().strip()
        if channel not in ("news", "design", "blog"):
            if src == "design":
                channel = "design"
            elif src == "blog":
                channel = "blog"
            else:
                channel = "news"

        iid = _default_feed_id(it)
        title = (_s(it.get("title"), 300) or "").strip()
        if not title:
            continue
        url = _s(it.get("url") or it.get("item_url"), 500) or ""
        if url and not re.match(r"^https?://", url, re.I):
            url = ""
        unorm = normalize_url(url) if url else ""
        cluster_raw = _s(it.get("event_cluster") or it.get("topic_key"), 120)
        cluster = cluster_raw.lower() if cluster_raw else None

        ms = it.get("muse_scores") or {}
        if not isinstance(ms, dict):
            ms = {}

        # 检查是否同 item_id 已存在（或同 url_norm 且新条目带 Muse 语义分时原地升级）
        ex_id = c.execute("SELECT item_id, payload, kind, focus, url, url_norm, date FROM feed_items WHERE item_id=?", (iid,)).fetchone()
        if channel == "design" and ex_id and unorm and unorm != ex_id["url_norm"]:
            if c.execute("SELECT 1 FROM feed_items WHERE url_norm=? AND item_id<>?", (unorm, iid)).fetchone():
                stats["duplicates"] += 1
                continue
        if not ex_id and unorm:
            ex_url = c.execute("SELECT item_id, muse_scores, payload, kind, focus, url, url_norm, date FROM feed_items WHERE url_norm=? LIMIT 1", (unorm,)).fetchone()
            if ex_url:
                try:
                    old_ms = json.loads(ex_url["muse_scores"] or "{}")
                except Exception:
                    old_ms = {}
                if ms and not old_ms:
                    iid = ex_url["item_id"]
                    ex_id = ex_url
                else:
                    stats["duplicates"] += 1
                    continue
        if not ex_id and cluster and channel == "news":
            ex_cl = c.execute(
                "SELECT item_id FROM feed_items WHERE lower(event_cluster)=? AND ingested_at>=? LIMIT 1",
                (cluster, cutoff),
            ).fetchone()
            if ex_cl:
                stats["duplicates"] += 1
                continue

        tags = _tags(it.get("tags"))
        entities = _tags(it.get("entities"))
        raw_payload = it.get("payload")
        payload = dict(raw_payload) if isinstance(raw_payload, dict) else {}

        raw_bs = it.get("base_score") if it.get("base_score") is not None else (it.get("score", {}).get("total") if isinstance(it.get("score"), dict) else 50.0)
        bs_val = _safe_float(raw_bs)
        base_score = bs_val if bs_val is not None else 50.0
        pub_at = _s(it.get("published_at"), 40)
        dt = _s(it.get("date"), 10) or (pub_at[:10] if pub_at and len(pub_at) >= 10 else datetime.datetime.now(SH).date().isoformat())

        summary_val = _s(it.get("summary") or it.get("summary_zh") or it.get("why"), 2000)
        if channel == "design":
            # 重试时校验最终持久化的 URL、平台和日期，防止留存旧首页或误降级到历史规则。
            if ex_id:
                url = url or ex_id["url"] or ""
                unorm = unorm or ex_id["url_norm"] or ""
                dt = ex_id["date"] or dt
            try:
                datetime.date.fromisoformat(dt)
            except ValueError:
                stats["filtered"] += 1
                stats["reasons"]["invalid_design_date"] = stats["reasons"].get("invalid_design_date", 0) + 1
                continue
            it["kind"] = it.get("kind") or it.get("platform") or (ex_id["kind"] if ex_id else None)
            it["focus"] = _s(it.get("focus"), 20) or _s(payload.get("focus"), 20) or (ex_id["focus"] if ex_id else None)
            payload, dfid, dissues = _normalize_and_assess_design({**it, "date": dt, "url": url}, payload, title, summary_val or "", tags)
            payload = _strip_nonfinite(payload)
            if dissues:
                stats["warnings"].append({"item_id": iid, "fidelity": dfid, "issues": dissues})
            if strict_design and dfid == "sketch" and (dt >= DESIGN_V5_DATE or not _payload_has_media(payload)):
                stats["filtered"] += 1
                reason = "design_sketch_rejected"
                if dissues and (dissues[0] == "directory_homepage_rejected" or _payload_has_media(payload)):
                    reason = dissues[0]
                stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
                continue
        else:
            payload = _normalize_news_payload(it, payload)
            if ex_id:
                try:
                    old_payload = json.loads(ex_id["payload"] or "{}")
                except Exception:
                    old_payload = {}
                if isinstance(old_payload, dict) and old_payload:
                    old_metrics = old_payload.get("metrics") if isinstance(old_payload.get("metrics"), dict) else None
                    new_metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else None
                    merged = {**old_payload, **payload}
                    if old_metrics and new_metrics:
                        merged["metrics"] = {**old_metrics, **new_metrics}
                    elif old_metrics and "metrics" not in payload:
                        merged["metrics"] = dict(old_metrics)
                    payload = _strip_nonfinite(merged)
        ms = _strip_nonfinite(ms)
        c.execute(
            """INSERT INTO feed_items(
              item_id,channel,source,kind,focus,title,summary,url,url_norm,author,topic,
              tags,entities,event_cluster,base_score,muse_scores,payload,published_at,ingested_at,date,status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(item_id) DO UPDATE SET
              title=excluded.title,
              url=CASE WHEN excluded.channel='design' THEN excluded.url ELSE feed_items.url END,
              url_norm=CASE WHEN excluded.channel='design' THEN excluded.url_norm ELSE feed_items.url_norm END,
              summary=coalesce(excluded.summary, feed_items.summary),
              kind=coalesce(excluded.kind, feed_items.kind),
              focus=coalesce(excluded.focus, feed_items.focus),
              tags=CASE WHEN excluded.tags='[]' THEN feed_items.tags ELSE excluded.tags END,
              entities=CASE WHEN excluded.entities='[]' THEN feed_items.entities ELSE excluded.entities END,
              event_cluster=coalesce(excluded.event_cluster, feed_items.event_cluster),
              base_score=max(feed_items.base_score, excluded.base_score),
              muse_scores=CASE WHEN excluded.muse_scores='{}' THEN feed_items.muse_scores ELSE excluded.muse_scores END,
              payload=CASE WHEN excluded.payload='{}' THEN feed_items.payload ELSE excluded.payload END""",
            (
                iid, channel, src, _s(it.get("kind"), 20), _s(it.get("focus"), 20),
                title, summary_val,
                url or None, unorm or None, _s(it.get("author") or it.get("handle"), 120),
                _s(it.get("topic"), 80), json.dumps(tags, ensure_ascii=False),
                json.dumps(entities, ensure_ascii=False), cluster, base_score,
                json.dumps(ms, ensure_ascii=False, allow_nan=False),
                json.dumps(payload, ensure_ascii=False, allow_nan=False),
                pub_at, t, dt, "active",
            ),
        )
        upsert_item(c, iid, url or None, title, summary_val or "", tags, src, dt, commit=False)
        if channel == "design":
            touched_ids = design_vault.upsert_entry_from_feed(
                c,
                {**it, "item_id": iid, "title": title, "summary": summary_val or "", "url": url or None, "author": _s(it.get("author") or it.get("handle"), 120), "tags": tags, "entities": entities, "payload": payload, "date": dt},
                commit=False,
            )
            stats.setdefault("design_ids", []).extend(touched_ids)
        if ex_id:
            stats["updated"] += 1
        else:
            stats["inserted"] += 1

    if commit:
        c.commit()
    return stats


def recent_pushed(c, days: int = 14) -> dict:
    """从持久内容池读取近 N 天已入库 URL 与事件聚类，供上游采集/打分去重。"""
    current = datetime.datetime.now(SH)
    midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)

    def utc(d):
        return d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    cutoff = utc(current - datetime.timedelta(days=days))
    week = utc(current - datetime.timedelta(days=7))
    start, end = utc(midnight), utc(midnight + datetime.timedelta(days=1))
    urls, clusters, ids, sites = set(), set(), set(), set()
    today_count = 0
    for r in c.execute(
        "SELECT channel, item_id, url_norm, url, author, event_cluster, ingested_at FROM feed_items "
        "WHERE channel IN ('news','blog','design') AND status='active' AND ingested_at>=?",
        (min(cutoff, week),),
    ):
        ts = r["ingested_at"]
        if r["channel"] == "blog" and ts >= week:
            today_count += int(start <= ts < end)
            host, _ = design_url_parts(r["url_norm"] or r["url"])
            sites.update(x for x in (host, (r["author"] or "").strip().casefold()) if x)
        if ts < cutoff:
            continue
        ids.add(r["item_id"])
        if r["url_norm"]:
            urls.add(r["url_norm"])
        if r["event_cluster"]:
            clusters.add(r["event_cluster"].lower())
    return {"item_ids": ids, "urls": urls, "clusters": clusters,
            "blog_today_count": today_count, "blog_recent_sites": sites}


def get_item_states(c, item_ids: list[str] | None = None, date: str | None = None,
                    source_type: str | None = None, *, votes_only: bool = False) -> dict:
    """按时间顺序归并获取当前用户状态 {item_id: {vote, fav, rating, reasons, vote_reasons, rate_reasons, read, comment}}。"""
    sql = "SELECT item_id, action, value, meta FROM signals WHERE item_id IS NOT NULL AND coalesce(json_extract(meta,'$.test'),0)=0"
    args: list = []
    if votes_only:
        sql += " AND action IN ('like','dislike','rate','unvote')"
    if item_ids:
        sql += " AND item_id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(item_ids))
    if date:
        sql += " AND json_extract(meta,'$.date')=?"
        args.append(date)
    if source_type:
        sql += " AND source_type=?"
        args.append(source_type)
    sql += " ORDER BY coalesce(occurred_at,ts), id"

    states: dict[str, dict] = {}
    has_vote_record: set[str] = set()
    for r in c.execute(sql, args):
        iid = r["item_id"]
        st = states.setdefault(
            iid,
            {
                "vote": None, "fav": False, "rating": None,
                "reasons": [], "vote_reasons": [], "rate_reasons": [],
                "read": False, "comment": None,
            },
        )
        act = r["action"]
        meta = json.loads(r["meta"] or "{}")
        if act in ("like", "dislike"):
            has_vote_record.add(iid)
            if st["vote"] and st["vote"] != act:
                st["vote_reasons"] = []
            st["vote"] = act
            if "reasons" in meta:
                st["vote_reasons"] = [str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()]
        elif act == "unvote":
            has_vote_record.add(iid)
            t_all = meta.get("target") == "all"
            if t_all or meta.get("target") == "rate" or not st["vote"]:
                st["rating"] = None
                st["rate_reasons"] = []
            if t_all or meta.get("target") != "rate":
                st["vote"] = None
                st["vote_reasons"] = []
        elif act == "fav":
            st["fav"] = True
        elif act == "unfav":
            st["fav"] = False
        elif act == "rate":
            val = r["value"]
            new_pol = "neg" if (val is not None and val <= 2) else ("pos" if (val is not None and val >= 4) else "neu")
            old_val = st["rating"]
            old_pol = "neg" if (old_val is not None and old_val <= 2) else ("pos" if (old_val is not None and old_val >= 4) else ("neu" if old_val is not None else None))
            if old_pol and old_pol != new_pol:
                st["rate_reasons"] = []
            st["rating"] = val
            if "reasons" in meta:
                st["rate_reasons"] = [str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()]
        elif act in ("read", "open", "dwell", "interact"):
            st["read"] = True
        elif act == "comment":
            if meta.get("note"):
                st["comment"] = meta["note"]
            if iid not in has_vote_record and meta.get("reasons"):
                st["vote_reasons"] = list(dict.fromkeys(st["vote_reasons"] + [str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()]))

    for st in states.values():
        if st["vote"] is not None:
            st["reasons"] = list(st["vote_reasons"])
        elif st["rating"] is not None:
            st["reasons"] = list(st["rate_reasons"])
        else:
            st["reasons"] = list(st["vote_reasons"])
    return states


def _implicit_summary(rows, overrides) -> dict:
    """归并后每条内容的同类行为只计一次，钥匙按不同内容数排名。"""
    counts = dict.fromkeys(learning.IMPLICIT_ACTIONS, 0)
    durations = []
    engaged: dict[str, set[str]] = {}
    skipped: dict[str, set[str]] = {}
    for r in rows:
        action = r["action"]
        if action not in counts:
            continue
        meta = learning._parse_meta(r)
        if meta.get("candidate"):
            continue
        counts[action] += 1
        if action == "dwell":
            ms = learning.bounded_metric(meta.get("dwell_ms"), learning.MAX_DURATION_MS)
            if ms is not None:
                durations.append(ms)
        if not r["item_id"]:
            continue
        is_skip = action == "quick_skip"
        items = skipped if is_skip else engaged
        for key in learning.item_keys(learning.signal_to_card(r)):
            cleared = overrides.get(key if is_skip else "+" + key)
            if cleared and learning._ts_ms(r["occurred_at"] or r["ts"]) <= cleared:
                continue
            items.setdefault(key, set()).add(r["item_id"])

    def top_keys(items, minimum):
        ranked = sorted(items, key=lambda k: (-len(items[k]), k))
        return [{"key": k, "count": len(items[k])} for k in ranked[:10] if len(items[k]) >= minimum]

    return {
        "dwell_count": counts["dwell"],
        "avg_dwell_ms": round(sum(durations) / len(durations)) if durations else 0,
        "open_count": counts["open"],
        "interact_count": counts["interact"],
        "quick_skip_count": counts["quick_skip"],
        "top_engaged_keys": top_keys(engaged, 1),
        "top_skipped_keys": top_keys(skipped, 2),
    }


def preference_brief(c, days: int = 30, *, asof=None, for_pool: bool = False) -> dict:
    """为 Muse 与离线打分器生成紧凑、结构化的用户偏好上下文。"""
    asof = asof or datetime.datetime.now(datetime.timezone.utc)
    since = asof - datetime.timedelta(days=days)
    # 与实时重排共享全量归并结果，避免窗口外的有效票失效或高频上报挤掉窗口内的信号。
    rows = _collapsed_signals(c, asof)
    fb = _feedback_from_rows(c, rows, asof, include_design_hosts=for_pool)
    recent = [r for r in rows if _parse_ts(r["occurred_at"] or r["ts"]) >= since]
    manual = [
        {"id": r["id"], "polarity": r["polarity"], "scope": r["scope"], "key": r["key"], "text": r["text"]}
        for r in c.execute(
            "SELECT id,polarity,scope,key,text FROM memories WHERE source='manual' AND status='active' AND invalid_at IS NULL ORDER BY id DESC LIMIT ?",
            (-1 if for_pool else 40,),
        )
    ]
    dislike_reasons: dict[str, int] = {}
    like_reasons: dict[str, int] = {}
    comments: list[dict] = []
    poor_repro_items: list[dict] = []
    for r in reversed(recent):
        if r["action"] in learning.IMPLICIT_ACTIONS:
            continue
        meta = learning._parse_meta(r)
        occ = r["occurred_at"] or r["ts"]
        if not meta.get("_vote_superseded"):
            rs_list = meta.get("reasons") or []
            if (r["source_type"] == "design" and "poor_repro" in rs_list and len(poor_repro_items) < 20
                    and (r["action"] == "dislike" or (r["action"] == "rate" and (r["value"] or 3) <= 2))):
                poor_repro_items.append({
                    "item_id": r["item_id"],
                    "title": (r["title"] or "")[:100],
                    "url": r["item_url"] or "",
                    "date": str(occ)[:10],
                })
            for rs in rs_list:
                val = r["value"]
                if (
                    r["action"] in ("dislike", "unfav")
                    or (r["action"] == "rate" and (val if val is not None else 3) <= 2)
                    or rs in learning.DISLIKE_REASONS
                ):
                    dislike_reasons[rs] = dislike_reasons.get(rs, 0) + 1
                else:
                    like_reasons[rs] = like_reasons.get(rs, 0) + 1
        if r["action"] == "comment" and meta.get("note") and len(comments) < 12:
            comments.append({
                "source": r["source_type"],
                "vote": meta.get("vote"),
                "title": (r["title"] or "")[:80],
                "note": meta["note"],
                "date": str(occ)[:10],
            })

    if for_pool:
        # 不受全频道 Top 20 截断，也不在只读库上初始化协作表。
        def design_weights(weights):
            return [{"key": k, "strength": round(v, 3)} for k, v in weights.items() if k.startswith("design_")]

        return {
            "design_profile": {"liked": design_weights(fb.boost), "avoided": design_weights(fb.penalty)},
            "design_quality_issues": {"items": poor_repro_items},
            "manual_rules": manual,
        }

    top_liked = sorted(
        [{"key": k, "strength": round(v, 3)} for k, v in fb.boost.items()],
        key=lambda x: -x["strength"],
    )[:20]
    top_avoided = sorted(
        [{"key": k, "strength": round(v, 3)} for k, v in fb.penalty.items()],
        key=lambda x: -x["strength"],
    )[:20]
    design_liked = [x for x in top_liked if x["key"].startswith("design_")][:10]
    design_avoided = [x for x in top_avoided if x["key"].startswith("design_")][:10]

    until = asof.astimezone(datetime.timezone.utc)
    cat_since = (until - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cat_recent = {cat: 0 for cat in design_synonyms.CATEGORIES}
    kind_recent = dict.fromkeys(("Web", "macOS", "App"), 0)
    focus_recent = dict.fromkeys(("交互", "界面", "兼具"), 0)
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feed_items'").fetchone():
        for fr in c.execute(
            "SELECT title, summary, tags, kind, focus, payload FROM feed_items "
            "WHERE channel='design' AND status='active' AND ingested_at BETWEEN ? AND ?",
            (cat_since, until.strftime("%Y-%m-%dT%H:%M:%SZ")),
        ):
            fp = json.loads(fr["payload"] or "{}")
            ftags = json.loads(fr["tags"] or "[]")
            cn = design_synonyms.normalize_category(fp.get("category"), f"{fr['title']} {fr['summary'] or ''} {' '.join(ftags)}")
            cat_recent[cn] = cat_recent.get(cn, 0) + 1
            if fr["kind"] in kind_recent:
                kind_recent[fr["kind"]] += 1
            if fr["focus"] in focus_recent:
                focus_recent[fr["focus"]] += 1

    return {
        "generated_at": now(),
        "window_days": days,
        "manual_rules": manual,
        "top_liked_keys": top_liked,
        "top_avoided_keys": top_avoided,
        "implicit_summary": _implicit_summary(recent, fb.overrides),
        "dislike_reason_counts": dict(sorted(dislike_reasons.items(), key=lambda kv: -kv[1])),
        "like_reason_counts": dict(sorted(like_reasons.items(), key=lambda kv: -kv[1])),
        "recent_comments": comments,
        "design_profile": {"liked": design_liked, "avoided": design_avoided},
        "design_quality_issues": {"poor_repro_count": len(poor_repro_items), "items": poor_repro_items},
        "design_category_recent": cat_recent,
        "design_kind_recent": kind_recent,
        "design_focus_recent": focus_recent,
        "collab_scorecard": design_collab.model_scorecard(c, days=days),
    }


# ---------- 每周主题皮肤包（weekly_themes）----------
def _parse_rgb(color: str) -> tuple[float, float, float] | None:
    s = (color or "").strip()
    m6 = re.fullmatch(r"#?([0-9a-fA-F]{6})", s)
    if m6:
        h = m6.group(1)
        return tuple(int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    m3 = re.fullmatch(r"#?([0-9a-fA-F]{3})", s)
    if m3:
        h = m3.group(1)
        return tuple(int(ch * 2, 16) / 255.0 for ch in h)
    mrgb = re.fullmatch(
        r"rgb\(\s*(\d{1,3}(?:\.\d+)?)\s*(?:,\s*|\s+)(\d{1,3}(?:\.\d+)?)\s*(?:,\s*|\s+)(\d{1,3}(?:\.\d+)?)\s*\)",
        s,
        re.I,
    )
    if mrgb:
        vals = [float(mrgb.group(i)) for i in (1, 2, 3)]
        if all(0.0 <= v <= 255.0 for v in vals):
            return vals[0] / 255.0, vals[1] / 255.0, vals[2] / 255.0
    return None


def _wcag_contrast(color_a: str, color_b: str) -> float | None:
    def _lum(c_str: str) -> float | None:
        rgb = _parse_rgb(c_str)
        if rgb is None:
            return None
        ch = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    la, lb = _lum(color_a), _lum(color_b)
    if la is None or lb is None:
        return None
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _hex_hue(hexs: str) -> tuple[float, float, float] | None:
    rgb = _parse_rgb(hexs)
    if rgb is None:
        return None
    hh, l, s = colorsys.rgb_to_hls(*rgb)
    return hh * 360.0, s, l


def validate_weekly_theme(c, theme: dict, strict: bool = True) -> list[str]:
    """校验本周主题皮肤包：元素 4 周冷却 + 背景色相变化 + 禁用回避元素 + CSS 安全白名单。"""
    errs: list[str] = []
    week = str(theme.get("week") or "").strip()
    if not week:
        errs.append("week 不能为空（例如 2026-W50）")
    if not str(theme.get("name") or "").strip():
        errs.append("name 不能为空")
    if not str(theme.get("stance") or "").strip():
        errs.append("stance 设计立场不能为空")
    vars_obj = theme.get("vars") or {}
    if not isinstance(vars_obj, dict) or not vars_obj.get("--bg") or not vars_obj.get("--fg"):
        errs.append("vars 必须至少包含 --bg 和 --fg")
    elif isinstance(vars_obj, dict):
        for k, v in vars_obj.items():
            ks = str(k)
            vs = str(v)
            if not re.fullmatch(r"--[a-z0-9-]+", ks):
                errs.append(f"vars key 非法（仅允许 --[a-z0-9-]+）：{ks}")
            if re.search(r"[;{}]|url\s*\(|</style", vs, re.I):
                errs.append(f"vars value 含禁止字符或片段：{ks}")
        if strict:
            for bg_key in ("--bg", "--surface"):
                if vars_obj.get(bg_key):
                    ratio = _wcag_contrast(str(vars_obj[bg_key]), str(vars_obj["--fg"]))
                    if ratio is None:
                        errs.append(f"{bg_key} 或 --fg 颜色格式无法校验 WCAG 对比度（请使用 #rgb/#rrggbb 或 rgb()）")
                    elif ratio < 4.5:
                        errs.append(f"{bg_key} 与 --fg 对比度不足（{ratio:.2f}:1，需 ≥ 4.5:1）")
    css = str(theme.get("custom_css") or "")
    if re.search(r"/\*|\\|@|url\s*\(|</style|expression\s*\(|position", css, re.I):
        errs.append("custom_css 禁止注释 /*、反斜杠 \\、@ 规则、url(、</style、expression( 或 position")

    elements = [str(x).strip() for x in (theme.get("elements") or []) if str(x).strip()]
    # 对照最近 4 周已用元素与上周背景色相
    prev = c.execute(
        "SELECT week, elements, vars FROM weekly_themes WHERE week != ? ORDER BY week DESC LIMIT 4",
        (week,),
    ).fetchall()
    if strict and prev:
        recent_elems = set()
        for r in prev:
            recent_elems |= set(json.loads(r["elements"] or "[]"))
        rep = sorted(set(elements) & recent_elems)
        if rep:
            errs.append(f"近 4 周内元素重复：{rep}")
        last_vars = json.loads(prev[0]["vars"] or "{}")
        h1 = _hex_hue(str(vars_obj.get("--bg") or ""))
        h2 = _hex_hue(str(last_vars.get("--bg") or ""))
        if h1 and h2:
            n1, n2 = h1[1] < 0.08, h2[1] < 0.08
            d = min(abs(h1[0] - h2[0]), 360.0 - abs(h1[0] - h2[0]))
            if (n1 and n2 and abs(h1[2] - h2[2]) < 0.25) or (not n1 and not n2 and d < 30.0):
                errs.append(f"底色色相与上一周 {prev[0]['week']} 差异不足（色相差 {d:.0f}°）")

    # 检查回避元素
    if strict and elements:
        avoid_manual = {
            (r["key"] or "").lower()
            for r in c.execute(
                "SELECT key FROM memories WHERE source='manual' AND polarity='avoid' AND status='active' AND invalid_at IS NULL"
            )
        }
        fb = feedback_from_db(c)
        bad = [
            e for e in elements
            if e.lower() in avoid_manual or f"design_tag:{e.lower()}" in fb.penalty
        ]
        if bad:
            errs.append(f"禁止使用已回避设计元素：{bad}")
    return errs


def save_weekly_theme(c, theme: dict, strict: bool = True, commit: bool = True) -> dict:
    errs = validate_weekly_theme(c, theme, strict=strict)
    if errs:
        raise ValueError("; ".join(errs))
    week = str(theme["week"]).strip()
    activate = bool(theme.get("active", True))
    if activate:
        c.execute("UPDATE weekly_themes SET active=0 WHERE week!=?", (week,))
    c.execute(
        """INSERT INTO weekly_themes(week,name,stance,elements,vars,card_style,motion,bg_pattern,custom_css,active,created_at,meta)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(week) DO UPDATE SET
          name=excluded.name, stance=excluded.stance, elements=excluded.elements,
          vars=excluded.vars, card_style=excluded.card_style, motion=excluded.motion,
          bg_pattern=excluded.bg_pattern, custom_css=excluded.custom_css,
          active=excluded.active, meta=excluded.meta""",
        (
            week,
            str(theme["name"]).strip()[:100],
            str(theme["stance"]).strip()[:300],
            json.dumps(theme.get("elements") or [], ensure_ascii=False),
            json.dumps(theme.get("vars") or {}, ensure_ascii=False),
            str(theme.get("card_style") or "swiss-clean")[:40],
            str(theme.get("motion") or "blur-reveal")[:40],
            str(theme.get("bg_pattern") or "none")[:40],
            str(theme.get("custom_css") or "")[:4000],
            1 if activate else 0,
            str(theme.get("created_at") or now()),
            json.dumps(theme.get("meta") or {}, ensure_ascii=False),
        ),
    )
    if commit:
        c.commit()
    return get_current_theme(c, week=week)


def _row_to_theme(r) -> dict:
    return {
        "week": r["week"],
        "name": r["name"],
        "stance": r["stance"],
        "elements": json.loads(r["elements"] or "[]"),
        "vars": json.loads(r["vars"] or "{}"),
        "card_style": r["card_style"],
        "motion": r["motion"],
        "bg_pattern": r["bg_pattern"],
        "custom_css": r["custom_css"],
        "active": bool(r["active"]),
        "created_at": r["created_at"],
        "meta": json.loads(r["meta"] or "{}"),
    }


def get_current_theme(c, week: str | None = None) -> dict | None:
    if week:
        r = c.execute("SELECT * FROM weekly_themes WHERE week=?", (week,)).fetchone()
    else:
        r = c.execute("SELECT * FROM weekly_themes WHERE active=1 ORDER BY week DESC LIMIT 1").fetchone()
        if not r:
            r = c.execute("SELECT * FROM weekly_themes ORDER BY week DESC LIMIT 1").fetchone()
    return _row_to_theme(r) if r else None


def list_weekly_themes(c, limit: int = 16) -> list[dict]:
    return [
        _row_to_theme(r)
        for r in c.execute("SELECT * FROM weekly_themes ORDER BY active DESC, week DESC LIMIT ?", (int(limit),))
    ]


# ---------- memories & merge ----------
def remember(c, text, polarity="like", scope="topic", tags=None, confidence=0.8, key=None, half_life_days=None, meta=None):
    text = _s(text, 300)
    if not text:
        raise ValueError("text")
    if polarity not in POLARITY:
        raise ValueError("polarity")
    scope = _s(scope, 40) or "topic"
    key = _s(key, 120) or "h:" + hashlib.sha1(text.encode()).hexdigest()[:12]
    t = now()
    hl = half_life_days or 3650
    old = c.execute("SELECT id,polarity FROM memories WHERE source='manual' AND scope=? AND key=?", (scope, key)).fetchone()
    if not old:
        sim = similar_memory(c, text, scope)
        if sim and sim[1] >= MERGE_SIM:
            m = sim[0]
            if m["polarity"] == polarity:
                tg = sorted(set(json.loads(m["tags"])) | set(_tags(tags)))[:20]
                mt = json.loads(m["meta"] or "{}")
                mt["merged"] = (mt.get("merged") or [])[-9:] + [text]
                c.execute(
                    """UPDATE memories SET evidence_count=evidence_count+1, last_seen=?, confidence=max(confidence,?), tags=?, meta=?,
                      text=CASE WHEN length(?)>length(text) THEN ? ELSE text END WHERE id=?""",
                    (t, max(0, min(1, float(confidence))), json.dumps(tg, ensure_ascii=False), json.dumps(mt, ensure_ascii=False), text, text, m["id"]),
                )
                c.commit()
                r = dict(c.execute("SELECT id,text,polarity,scope,key,supersedes_id,evidence_count FROM memories WHERE id=?", (m["id"],)).fetchone())
                return {**r, "merged_into": m["id"], "similarity": round(sim[1], 3)}
            old = m
            key = m["key"]
    sup = None
    if old and old["polarity"] != polarity:
        _retire(c, old["id"], t, "superseded: polarity %s->%s" % (old["polarity"], polarity))
        sup = old["id"]
    c.execute(
        """INSERT INTO memories(text,polarity,scope,key,tags,confidence,evidence_count,first_seen,last_seen,half_life_days,status,source,meta,valid_from,supersedes_id)
          VALUES(?,?,?,?,?,?,1,?,?,?,'active','manual',?,?,?) ON CONFLICT(source,scope,key) DO UPDATE SET text=excluded.text,
          polarity=excluded.polarity, tags=excluded.tags, confidence=excluded.confidence, last_seen=excluded.last_seen, status='active', meta=excluded.meta""",
        (text, polarity, scope, key, json.dumps(_tags(tags), ensure_ascii=False), max(0, min(1, float(confidence))), t, t, hl, json.dumps(meta or {}, ensure_ascii=False), t, sup),
    )
    if sup:
        c.execute(
            "UPDATE memories SET meta=json_set(meta,'$.superseded_by',(SELECT id FROM memories WHERE source='manual' AND scope=? AND key=?)) WHERE id=?",
            (scope, key, sup),
        )
    c.commit()
    return dict(c.execute("SELECT id,text,polarity,scope,key,supersedes_id FROM memories WHERE source='manual' AND scope=? AND key=?", (scope, key)).fetchone())


add_memory = remember


def _grams(s):
    s = re.sub(r"[\W_]+", "", (s or "").lower())
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


def similarity(a, b):
    A, B = _grams(a), _grams(b)
    return len(A & B) / len(A | B) if A and B else 0.0


def similar_memory(c, text, scope, source="manual"):
    best = None
    for m in c.execute("SELECT * FROM memories WHERE source=? AND scope=? AND status='active' AND invalid_at IS NULL", (source, scope)):
        s_ = similarity(text, m["text"])
        if not best or s_ > best[1]:
            best = (m, s_)
    return best


def dedupe_memories(c, dry_run=False):
    rows = c.execute("SELECT * FROM memories WHERE source='manual' AND status='active' AND invalid_at IS NULL ORDER BY id").fetchall()
    gone, pairs, t = set(), [], now()
    for i, a in enumerate(rows):
        if a["id"] in gone:
            continue
        for b in rows[i + 1:]:
            if b["id"] in gone or b["scope"] != a["scope"] or b["polarity"] != a["polarity"]:
                continue
            s_ = similarity(a["text"], b["text"])
            if s_ >= MERGE_SIM:
                pairs.append({"keep": a["id"], "merged": b["id"], "sim": round(s_, 3)})
                gone.add(b["id"])
                if not dry_run:
                    c.execute(
                        "UPDATE memories SET evidence_count=evidence_count+?, last_seen=max(coalesce(last_seen,''),?) WHERE id=?",
                        (b["evidence_count"], b["last_seen"] or "", a["id"]),
                    )
                    _retire(c, b["id"], t, "merged into #%d (sim %.2f)" % (a["id"], s_), "dedupe")
    if not dry_run:
        c.commit()
    return {"merged": pairs}


def _retire(c, mid, t, reason, by="system"):
    c.execute(
        """UPDATE memories SET invalid_at=?, status='archived', key=coalesce(key,'')||'#inv:'||id,
          meta=json_set(json_set(meta,'$.invalid_reason',?),'$.invalidated_by',?) WHERE id=? AND invalid_at IS NULL""",
        (t, reason[:200], by, mid),
    )


def invalidate_memory(c, mid, reason="user", superseded_by=None):
    r = c.execute("SELECT id,invalid_at FROM memories WHERE id=?", (int(mid),)).fetchone()
    if not r:
        raise ValueError("memory not found")
    if r["invalid_at"]:
        return {"id": r["id"], "already_invalid": r["invalid_at"]}
    t = now()
    _retire(c, r["id"], t, _s(reason, 200) or "user", "user")
    if superseded_by:
        c.execute("UPDATE memories SET supersedes_id=? WHERE id=?", (r["id"], int(superseded_by)))
    c.commit()
    return {"id": r["id"], "invalid_at": t}


def memory_evidence(c, mid, limit=50):
    m = c.execute("SELECT * FROM memories WHERE id=?", (int(mid),)).fetchone()
    if not m:
        raise ValueError("memory not found")
    ev = [
        dict(r)
        for r in c.execute(
            """SELECT s.id,s.occurred_at,s.source_type,s.action,s.value,s.item_id,s.item_url,s.title,s.author,e.weight
            FROM memory_evidence e JOIN signals s ON s.id=e.signal_id WHERE e.memory_id=? ORDER BY s.occurred_at DESC LIMIT ?""",
            (m["id"], int(limit)),
        )
    ]
    return {
        "memory": _mem(m, True),
        "evidence_total": c.execute("SELECT count(*) FROM memory_evidence WHERE memory_id=?", (m["id"],)).fetchone()[0],
        "evidence": ev,
    }


def source_update(c, name, **kw):
    c.execute("INSERT OR IGNORE INTO sources(name) VALUES(?)", (name,))
    for k, v in kw.items():
        if k not in ("kind", "account", "cursor", "last_sync", "last_ok", "health", "error", "meta"):
            raise ValueError(k)
        c.execute(f"UPDATE sources SET {k}=? WHERE name=?", (json.dumps(v, ensure_ascii=False) if k == "meta" else v, name))
    c.commit()


def sources(c):
    return [dict(r) for r in c.execute("SELECT * FROM sources ORDER BY name")]


# ---------- aggregation ----------
def _weight(r):
    if r["action"] == "comment":
        meta = json.loads(r["meta"] or "{}") if isinstance(r["meta"], str) else (r["meta"] or {})
        if meta.get("_vote_superseded"):
            return 0
    if r["action"] == "rate":
        return (r["value"] or 3) - 3
    # 与信息流重排使用同一次归并分配的权重（含封顶后为零的信号）。
    return r.get("_implicit_weight", W.get(r["action"], 0))


def _keys(r):
    out = []
    if r["topic"] and not r["topic"].startswith("page:"):
        out.append(("topic", r["topic"]))
    if r["author"]:
        out.append(("author" if r["source_type"] != "design" else "design", r["author"]))
    for t in json.loads(r["tags"] or "[]"):
        if t.startswith("format:"):
            out.append(("format", t[7:]))
        elif t.startswith("elem:"):
            out.append(("element", t[5:]))
        elif t.startswith("lang:"):
            out.append(("lang", t[5:]))
        elif t.startswith("topic:"):
            out.append(("topic", t[6:]))
    return out


def _cut(asof):
    return (asof.astimezone(datetime.timezone.utc) + datetime.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S")


def _collapsed_signals(c, asof, *, feedback_only=False):
    # read（含公开源候选）不参与 learning.signal_event，也不会撤销快划或显式投票。
    where = "action<>'read' AND " if feedback_only else ""
    return learning.collapse_vote_signals(c.execute(
        f"SELECT * FROM signals WHERE {where}coalesce(occurred_at,ts)<? ORDER BY coalesce(occurred_at,ts), id",
        (_cut(asof),),
    ))


def aggregate(c, asof=None, half_life=None):
    cf = cfg(c)
    asof = asof or datetime.datetime.now(datetime.timezone.utc)
    rows = _collapsed_signals(c, asof)
    b, alias = {}, {}
    for r in rows:
        meta = json.loads(r["meta"] or "{}") if isinstance(r["meta"], str) else (r["meta"] or {})
        if meta.get("test"):
            continue
        # 隐式信号允许历史导入折扣，但不能靠倍率或 topic 与标签重复突破单条上限。
        implicit = r["action"] in learning.IMPLICIT_ACTIONS
        factor = float(meta.get("weight_factor", 1))
        w = _weight(r) * (min(1.0, factor) if implicit else factor)
        if not w:
            continue
        occ = r["occurred_at"] or r["ts"]
        age = max(0.0, (asof - _parse_ts(occ)).total_seconds() / 86400)
        hl = float(half_life) if half_life else hl_for(cf, r["source_type"])
        dw = w * 0.5 ** (age / hl)
        kind = (r["topic"] or "")[7:] if (r["topic"] or "").startswith("design:") else None
        seen_keys = set()
        for k in _keys(r):
            nk = (k[0], k[1].strip().lower())
            if implicit:
                if nk in seen_keys:
                    continue
                seen_keys.add(nk)
            k = alias.setdefault(nk, k)
            e = b.setdefault(k, {"score": 0.0, "raw": 0.0, "n": 0, "first": occ, "last": occ, "seq": [], "ex": [], "tags": set(), "ids": [], "kinds": {}, "src": {}})
            e["src"][r["source_type"]] = e["src"].get(r["source_type"], 0) + 1
            e["score"] += dw
            e["raw"] += w
            e["n"] += 1
            e["last"] = occ
            e["seq"].append(w)
            e["ids"].append((r["id"], round(dw, 4)))
            if kind:
                e["kinds"][kind] = e["kinds"].get(kind, 0) + 1
            if r["title"] and r["title"] not in e["ex"]:
                e["ex"].append(r["title"])
            e["tags"].update(t for t in json.loads(r["tags"] or "[]") if not t.startswith("elem:"))
    return b, cf


LABEL = {"topic": "话题", "author": "作者", "design": "设计站点/App", "format": "呈现形式", "element": "设计元素", "lang": "编程语言"}


def _text(scope, key, pol, e):
    lab = LABEL.get(scope, scope)
    ex = "；例：" + "、".join(e["ex"][-2:]) if e["ex"] else ""
    verb = {"like": "偏好", "avoid": "回避", "neutral": "中性"}[pol]
    return f"{verb}{lab}「{key}」（衰减分 {e['score']:+.2f}，{e['n']} 条证据{ex}）"[:300]


def derive_comment_notes(c, asof=None):
    asof = asof or datetime.datetime.now(datetime.timezone.utc)
    rows = c.execute("SELECT * FROM signals WHERE action='comment' AND coalesce(occurred_at,ts)<? ORDER BY id", (_cut(asof),)).fetchall()
    n_new, n_merge = 0, 0
    for r in rows:
        if c.execute("SELECT 1 FROM memory_evidence WHERE signal_id=?", (r["id"],)).fetchone():
            continue
        meta = json.loads(r["meta"] or "{}")
        if meta.get("test"):
            continue
        note = (meta.get("note") or "").strip()
        if not note:
            continue
        vote = meta.get("vote")
        if vote not in ("like", "dislike") and r["item_id"]:
            prev = c.execute(
                """SELECT action FROM signals WHERE item_id=? AND action IN ('like','dislike')
                AND coalesce(occurred_at,ts)<=? ORDER BY coalesce(occurred_at,ts) DESC, id DESC LIMIT 1""",
                (r["item_id"], r["occurred_at"] or r["ts"]),
            ).fetchone()
            vote = prev["action"] if prev else "like"
        if vote not in ("like", "dislike"):
            vote = "like"
        pol = "like" if vote == "like" else "avoid"
        title = (r["title"] or r["item_id"] or "条目").strip()[:80]
        text = ("喜欢" if pol == "like" else "不喜欢") + f"〈{title}〉：{note}"[:300]
        scope = "item" if r["item_id"] else "topic"
        key = "note:" + (r["item_id"] or ("h:" + hashlib.sha1(text.encode()).hexdigest()[:12]))
        tags = list(json.loads(r["tags"] or "[]"))
        if r["item_id"] and ("item_id:" + r["item_id"]) not in tags:
            tags.append("item_id:" + r["item_id"])
        if "comment" not in tags:
            tags.append("comment")
        out = remember(
            c, text, pol, scope, tags[:20], 0.85, key=key,
            meta={"origin": "derive:comment", "item_id": r["item_id"], "signal_id": r["id"], "vote": vote, "note": note},
        )
        mid = out.get("merged_into") or out.get("id")
        if out.get("merged_into"):
            n_merge += 1
        else:
            n_new += 1
        if mid:
            c.execute("INSERT OR REPLACE INTO memory_evidence(memory_id,signal_id,weight) VALUES(?,?,?)", (mid, r["id"], 0.5))
    c.commit()
    return {"comment_memories": n_new, "comment_merged": n_merge}


def derive(c, asof=None):
    b, cf = aggregate(c, asof)
    need = int(cf["avoid_after_dislikes"])
    mn = float(cf["min_abs_score"])
    seen, stats = set(), {"active": 0, "archived": 0, "avoid_by_streak": 0, "superseded": 0, "skipped_user_invalid": 0}
    t = now()
    for (scope, key), e in b.items():
        uinv = c.execute(
            """SELECT max(invalid_at) FROM memories WHERE source='derived' AND scope=? AND key LIKE ? ESCAPE '\\'
            AND json_extract(meta,'$.invalidated_by')='user'""",
            (scope, key.replace("%", "\\%").replace("_", "\\_") + "#inv:%"),
        ).fetchone()[0]
        if uinv and e["last"] <= uinv:
            stats["skipped_user_invalid"] += 1
            seen.add((scope, key))
            continue
        tail = e["seq"][-need:]
        streak = len(tail) == need and all(w < 0 for w in tail)
        if streak:
            pol = "avoid"
            stats["avoid_by_streak"] += 1
        elif e["score"] >= mn:
            pol = "like"
        elif e["score"] <= -mn:
            pol = "avoid"
        else:
            pol = "neutral"
        status = "active" if (pol != "neutral" or streak) else "archived"
        conf = round(min(0.95, abs(e["score"]) / (abs(e["score"]) + 1.5) + min(e["n"], 10) * 0.02), 3)
        tags = sorted(e["tags"] | {scope})[:20]
        old = c.execute("SELECT id,polarity,status FROM memories WHERE source='derived' AND scope=? AND key=?", (scope, key)).fetchone()
        sup = None
        if old and old["status"] == "active" and status == "active" and old["polarity"] != pol:
            _retire(c, old["id"], t, f"superseded: {old['polarity']}->{pol}", "derive")
            sup = old["id"]
            stats["superseded"] += 1
        c.execute(
            """INSERT INTO memories(text,polarity,scope,key,tags,confidence,evidence_count,first_seen,last_seen,half_life_days,status,source,score,meta,valid_from,supersedes_id)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,'derived',?,?,?,?) ON CONFLICT(source,scope,key) DO UPDATE SET text=excluded.text,polarity=excluded.polarity,
              tags=excluded.tags,confidence=excluded.confidence,evidence_count=excluded.evidence_count,last_seen=excluded.last_seen,
              half_life_days=excluded.half_life_days,status=excluded.status,score=excluded.score,meta=excluded.meta""",
            (
                _text(scope, key, pol, e), pol, scope, key, json.dumps(tags, ensure_ascii=False), conf, e["n"], e["first"], e["last"],
                hl_for(cf, max(e["src"], key=e["src"].get)), status, round(e["score"], 4),
                json.dumps({"raw": round(e["raw"], 2), "sources": e["src"], "streak_avoid": streak, "examples": e["ex"][-3:], **({"kinds": e["kinds"]} if e["kinds"] else {})}, ensure_ascii=False),
                t, sup,
            ),
        )
        mid = c.execute("SELECT id FROM memories WHERE source='derived' AND scope=? AND key=?", (scope, key)).fetchone()[0]
        c.execute("DELETE FROM memory_evidence WHERE memory_id=?", (mid,))
        c.executemany("INSERT OR REPLACE INTO memory_evidence(memory_id,signal_id,weight) VALUES(?,?,?)", [(mid, i, w) for i, w in e["ids"][-200:]])
        seen.add((scope, key))
        stats[status] += 1
    for r in c.execute("SELECT id,scope,key FROM memories WHERE source='derived' AND status='active' AND invalid_at IS NULL").fetchall():
        if (r["scope"], r["key"]) not in seen:
            c.execute("UPDATE memories SET status='archived' WHERE id=?", (r["id"],))
            stats["archived"] += 1
    c.execute("INSERT OR REPLACE INTO config VALUES('last_derive',?)", (json.dumps(now()),))
    c.commit()
    stats.update(derive_comment_notes(c, asof))
    return stats


def _mem(r, full=False):
    d = {
        "id": r["id"], "text": r["text"], "polarity": r["polarity"], "scope": r["scope"], "key": r["key"],
        "tags": json.loads(r["tags"]), "confidence": r["confidence"], "evidence": r["evidence_count"],
        "last_seen": r["last_seen"], "source": r["source"],
    }
    if full:
        d.update(
            status=r["status"], first_seen=r["first_seen"], half_life_days=r["half_life_days"], score=r["score"],
            valid_from=r["valid_from"], invalid_at=r["invalid_at"], supersedes_id=r["supersedes_id"],
        )
    return d


def memories(c, scope=None, polarity=None, q=None, status="active", limit=50):
    if q:
        return search(c, q, limit=limit, kinds=("memories",))["memories"]
    sql, a = "SELECT * FROM memories WHERE status=?" + (" AND invalid_at IS NULL" if status == "active" else ""), [status]
    if scope:
        sql += " AND scope=?"
        a.append(scope)
    if polarity:
        sql += " AND polarity=?"
        a.append(polarity)
    sql += " ORDER BY source='manual' DESC, abs(coalesce(score,1))*confidence DESC LIMIT ?"
    a.append(int(limit))
    return [_mem(r) for r in c.execute(sql, a)]


def _fts_q(q):
    terms = [t for t in re.split(r"\s+", q.strip()) if t][:8]
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms if len(t) >= 3)


def search(c, q, limit=20, kinds=("memories", "items"), include_invalid=False):
    q = (q or "").strip()[:200]
    out = {"query": q}
    if not q:
        raise ValueError("q")
    fq = _fts_q(q)
    short = [t for t in re.split(r"\s+", q) if t and len(t) < 3][:8]

    def run(tbl, fts, cols, sel):
        ids = []
        if fq:
            ids += [r[0] for r in c.execute(f"SELECT rowid FROM {fts} WHERE {fts} MATCH ? ORDER BY rank LIMIT ?", (fq, limit))]
        for t in short:
            like = "%" + t.replace("%", r"\%").replace("_", r"\_") + "%"
            w = " OR ".join(f"{x} LIKE ? ESCAPE '\\'" for x in cols)
            ids += [r[0] for r in c.execute(f"SELECT rowid FROM {tbl} WHERE {w} LIMIT ?", (*[like] * len(cols), limit))]
        ids = list(dict.fromkeys(ids))[:limit]
        return [sel(c.execute(f"SELECT rowid AS _r,* FROM {tbl} WHERE rowid=?", (i,)).fetchone()) for i in ids]

    if "memories" in kinds:
        out["memories"] = [
            m for m in run("memories", "memories_fts", ("text", "tags"), lambda r: _mem(r, True))
            if include_invalid or (m["status"] == "active" and not m["invalid_at"])
        ]
    if "items" in kinds:
        out["items"] = run(
            "items", "items_fts", ("title", "summary", "tags"),
            lambda r: {
                "item_id": r["item_id"], "url": r["url"], "title": r["title"], "summary": (r["summary"] or "")[:200],
                "tags": json.loads(r["tags"]), "source": r["source"], "date": r["date"],
            },
        )
    return out


def _kind(e):
    k = e.get("kinds") or {}
    return max(k, key=k.get) if k else "web"


def _design_balanced(es, top, need):
    """汇总设计各品类（web/macos/app）权重，不做固定配额限制。"""
    out = {"mix": "free", "like": [], "avoid": [], "by_kind": {}}
    for kind in ("web", "macos", "app"):
        ks = [(k, e) for k, e in es if _kind(e) == kind]
        pos = sum(e["score"] for _, e in ks if e["score"] > 0) or 1.0
        like = sorted([x for x in ks if x[1]["score"] > 0], key=lambda x: -x[1]["score"])[:top]
        avoid = sorted(
            [x for x in ks if x[1]["score"] < 0 or (len(x[1]["seq"]) >= need and all(w < 0 for w in x[1]["seq"][-need:]))],
            key=lambda x: x[1]["score"],
        )[:top]
        f = lambda k, e: {"key": k, "kind": kind, "weight": round(e["score"], 3), "norm": round(e["score"] / pos, 4), "evidence": e["n"], "last": e["last"], "examples": e["ex"][-2:]}
        out["by_kind"][kind] = {"raw_positive_total": round(pos, 3), "like": [f(*x) for x in like], "avoid": [f(*x) for x in avoid]}
    out["like"] = sorted(
        out["by_kind"]["web"]["like"] + out["by_kind"]["macos"]["like"] + out["by_kind"]["app"]["like"],
        key=lambda x: -x["weight"],
    )[:top]
    out["avoid"] = sorted(
        out["by_kind"]["web"]["avoid"] + out["by_kind"]["macos"]["avoid"] + out["by_kind"]["app"]["avoid"],
        key=lambda x: x["weight"],
    )[:top]
    return out


# ---------- 钥匙级学习（learning.py v2）----------
def _load_key_overrides(c):
    out = {}
    for r in c.execute("SELECT key, cleared_at, kind FROM key_overrides"):
        ms = learning._ts_ms(r["cleared_at"])
        kind = r["kind"] or "both"
        if kind in ("penalty", "both"):
            out[r["key"]] = ms
        if kind in ("boost", "both"):
            out["+" + r["key"]] = ms
    return out


def clear_learned_key(c, key, kind="both", reason="user"):
    key = (key or "").strip().lower()
    if not key or not re.match(r"^(repo|x|sub|feed|site|kw|hf|hffam|design_site|design_kind|design_focus|design_tag):", key):
        raise ValueError("key must look like repo:… / x:@… / sub:… / feed:… / site:… / kw:… / design_site:…")
    if kind not in ("penalty", "boost", "both"):
        raise ValueError("kind")
    t = now()
    old = c.execute("SELECT meta FROM key_overrides WHERE key=?", (key,)).fetchone()
    meta = json.loads(old["meta"]) if old else {}
    meta["reason"] = (reason or "user")[:200]
    meta["cleared_by"] = "clear_learned_key"
    c.execute(
        """INSERT INTO key_overrides(key,cleared_at,kind,meta) VALUES(?,?,?,?)
        ON CONFLICT(key) DO UPDATE SET cleared_at=excluded.cleared_at, kind=excluded.kind, meta=excluded.meta""",
        (key, t, kind, json.dumps(meta, ensure_ascii=False)),
    )
    c.commit()
    return {"key": key, "kind": kind, "cleared_at": t}


def feedback_from_db(c, asof=None):
    """从 signals（先经 collapse_vote_signals 归并撤销与改票）+ key_overrides 构建 learning.Feedback。"""
    asof = asof or datetime.datetime.now(datetime.timezone.utc)
    return _feedback_from_rows(c, _collapsed_signals(c, asof, feedback_only=True), asof)


def _feedback_from_rows(c, rows, asof, *, include_design_hosts=False):
    liked, disliked, trashed = [], [], []
    for r in rows:
        ev = learning.signal_event(r)
        if not ev:
            continue
        side, event = ev
        if r.get("source_type") == "design":
            if side != "liked" and set(event["reasons"]) == {"poor_repro"}:
                continue
            # 目录作品的作者常为产品名。为源池附加站点钥匙，保留原事件的时间、强度与撤销。
            if include_design_hosts:
                host, _ = design_url_parts(r.get("item_url"))
                key = "design_site:" + host
                if host and key not in event["keys"]:
                    event["keys"].append(key)
                    weights, _ = learning._apply_reasons(side, [key], event["weight"], event["reasons"])
                    event["key_weights"].update(weights)
                    if event["require_gate_keys"]:
                        event["require_gate_keys"].append(key)
        if side == "liked":
            liked.append(event)
        elif side == "disliked":
            disliked.append(event)
        elif side == "trashed":
            trashed.append(event)
    now_ms = asof.timestamp() * 1000 if asof.tzinfo else asof.replace(tzinfo=datetime.timezone.utc).timestamp() * 1000
    return learning.Feedback.from_events(liked, disliked, trashed, _load_key_overrides(c), now_ms)


def manual_rules(c):
    return c.execute(
        """SELECT key,polarity,text,scope,tags FROM memories
        WHERE source='manual' AND status='active' AND invalid_at IS NULL"""
    ).fetchall()


def _manual_key_overlay(c, keys, card=None, rules=None):
    """manual 记忆全量覆盖：支持直接钥匙、tags 词以及规则短语匹配。"""
    notes = []
    floor = False
    boost_min = False
    keyset = set(keys or [])
    card_blob = ""
    if card is not None:
        card_blob = " ".join([
            str(card.get("title") or ""),
            str(card.get("summary") or ""),
            str(card.get("topic") or ""),
            str(card.get("author") or ""),
            " ".join(str(t) for t in (card.get("tags") or [])),
            " ".join(str(t) for t in (card.get("entities") or [])),
        ]).lower()

    if rules is None:
        rules = manual_rules(c)
    for r in rules:
        k = (r["key"] or "").lower()
        pol = r["polarity"]
        if pol == "neutral":
            continue
        mtags = [str(t).lower().strip() for t in json.loads(r["tags"] or "[]") if str(t).strip()]
        # 1) 直接钥匙匹配
        if k in keyset or ("kw:" + k) in keyset or ("design_tag:" + k) in keyset:
            if pol == "avoid":
                floor = True
                notes.append("manual:" + k)
            elif pol == "like":
                boost_min = True
                notes.append("manual+:" + k)
            continue
        # 2) 硬规则词匹配（动画 / 安卓 / 自定义 manual tags）
        if pol == "avoid" and card is not None:
            if k in ("anime-hard", "anime", "acg") or "动画" in (r["text"] or ""):
                if learning.card_markers_hit(card, learning.ANIME_MARKERS):
                    floor = True
                    notes.append("manual:anime-hard")
                    continue
            if k in ("android",) or "安卓" in (r["text"] or ""):
                if learning.card_markers_hit(card, learning.ANDROID_MARKERS):
                    floor = True
                    notes.append("manual:android")
                    continue
        if card_blob and mtags:
            for mt in mtags:
                if len(mt) >= 2 and mt not in ("topic", "manual", "design", "comment") and mt in card_blob:
                    if pol == "avoid":
                        floor = True
                        notes.append("manual-tag:" + mt)
                    elif pol == "like":
                        boost_min = True
                        notes.append("manual-tag+:" + mt)
                    break

    if floor:
        return "floor", notes
    if boost_min:
        return "boost_min", notes
    return None, notes


def item_factor(c, card, asof=None, fb=None, rules=None):
    if fb is None:
        fb = feedback_from_db(c, asof)
    if not isinstance(card, dict):
        card = learning.signal_to_card(card)
    if "url" not in card and card.get("item_url"):
        card = {**card, "url": card["item_url"]}
    if not card.get("source") and card.get("source_type"):
        card = {**card, "source": card["source_type"]}
    if card.get("handle") and not card.get("author"):
        card = {**card, "author": card["handle"]}
    keys = learning.item_keys(card)
    f = fb.factor(keys)
    overlay, notes = _manual_key_overlay(c, keys, card, rules)
    if overlay == "floor":
        f = min(f, learning.PENALTY_FLOOR)
    elif overlay == "boost_min":
        f = max(f, 1.0 + learning.BOOST_PER)
    return {
        "factor": round(f, 4),
        "keys": keys,
        "why": fb.why(keys),
        "manual": notes,
        "penalty": {k: round(fb.penalty[k], 4) for k in keys if k in fb.penalty},
        "boost": {k: round(fb.boost[k], 4) for k in keys if k in fb.boost},
    }


def learned_keys(c, asof=None, limit=50):
    fb = feedback_from_db(c, asof)
    rows = []
    for k, v in fb.penalty.items():
        rows.append({
            "key": k, "side": "penalty", "strength": round(v, 4),
            "alone_factor": round(max(learning.PENALTY_FLOOR, 1 - learning.PENALTY_PER * v), 4),
        })
    for k, v in fb.boost.items():
        rows.append({
            "key": k, "side": "boost", "strength": round(v, 4),
            "alone_factor": round(1 + min(learning.BOOST_CAP, learning.BOOST_PER * v), 4),
        })
    rows.sort(key=lambda x: -x["strength"])
    ov = [
        {"key": r["key"], "cleared_at": r["cleared_at"], "kind": r["kind"]}
        for r in c.execute("SELECT key,cleared_at,kind FROM key_overrides ORDER BY cleared_at DESC")
    ]
    return {
        "half_life_days": learning.HALF_LIFE_DAYS,
        "penalty_per": learning.PENALTY_PER,
        "boost_per": learning.BOOST_PER,
        "boost_cap": learning.BOOST_CAP,
        "penalty_floor": learning.PENALTY_FLOOR,
        "keys": rows[: int(limit)],
        "overrides": ov,
        "note": "v2: 原因分级强降权(author_mute/not_interested免门控) + 隐式停留/划走 + unvote撤销归并",
    }


def score_with_keys(base_score, factor):
    try:
        return float(base_score) * float(factor)
    except (TypeError, ValueError):
        return float(base_score or 0)


def apply_key_factors(c, items, score_key="score", asof=None):
    fb = feedback_from_db(c, asof)
    out = []
    for it in items or []:
        info = item_factor(c, it, asof=asof, fb=fb)
        base = it.get(score_key, it.get("likes", it.get("stars", 1.0)))
        if base is None:
            base = 1.0
        row = dict(it)
        row["key_factor"] = info["factor"]
        row["key_why"] = info["why"]
        row["key_keys"] = info["keys"]
        row["score_keyed"] = round(score_with_keys(base, info["factor"]), 6)
        out.append(row)
    out.sort(key=lambda x: (-x["score_keyed"], -float(x.get(score_key) or x.get("likes") or 0)))
    return out


def profile(c, date=None, top=8):
    if date:
        d = datetime.date.fromisoformat(date)
        asof = datetime.datetime.combine(d, datetime.time(23, 59, 59), SH).astimezone(datetime.timezone.utc)
    else:
        asof = datetime.datetime.now(datetime.timezone.utc)
    b, cf = aggregate(c, asof)
    need = int(cf["avoid_after_dislikes"])
    res = {
        "date": (date or asof.astimezone(SH).date().isoformat()),
        "tz": "Asia/Shanghai",
        "half_life_days": cf["half_life_days"],
        "half_life_by_source": cf["half_life_by_source"],
        "explore_ratio": cf["explore_ratio"],
        "signals": c.execute("SELECT count(*) FROM signals WHERE coalesce(occurred_at,ts)<?", (_cut(asof),)).fetchone()[0],
    }
    for scope in ("topic", "author", "design", "format", "element", "lang"):
        es = [(k, e) for (s, k), e in b.items() if s == scope]
        if not es:
            continue

        def item(k, e):
            return {"key": k, "weight": round(e["score"], 3), "evidence": e["n"], "last": e["last"], "examples": e["ex"][-2:]}

        like = sorted([x for x in es if x[1]["score"] > 0], key=lambda x: -x[1]["score"])[:top]
        avoid = sorted(
            [x for x in es if x[1]["score"] < 0 or (len(x[1]["seq"]) >= need and all(w < 0 for w in x[1]["seq"][-need:]))],
            key=lambda x: x[1]["score"],
        )[:top]
        res[scope] = {"like": [item(*x) for x in like], "avoid": [item(*x) for x in avoid]}
        if scope == "design":
            res[scope] = _design_balanced(es, top, need)
    res["recommend"] = recommend_weights(b, cf, need)
    res["manual"] = [_mem(r) for r in c.execute("SELECT * FROM memories WHERE source='manual' AND status='active' AND invalid_at IS NULL ORDER BY last_seen DESC LIMIT 30")]
    try:
        lk = learned_keys(c, asof, limit=top * 4)
        res["keys"] = {
            "half_life_days": lk["half_life_days"], "penalty_per": lk["penalty_per"],
            "boost_per": lk["boost_per"], "boost_cap": lk["boost_cap"], "penalty_floor": lk["penalty_floor"],
            "top": lk["keys"][:top * 2], "overrides_n": len(lk["overrides"]), "note": lk["note"],
        }
    except Exception as ex:
        res["keys"] = {"error": str(ex)}
    return res


def recommend_weights(b, cf, need=3, n_exploit=12, n_explore=6):
    r_ = float(cf.get("explore_ratio", 0.15))
    mn = float(cf["min_abs_score"])
    isavoid = lambda e: e["score"] < 0 or (len(e["seq"]) >= need and all(w < 0 for w in e["seq"][-need:]))
    b = {k: e for k, e in b.items() if set(e["src"]) - {"design"}}
    like = sorted([(k, e) for k, e in b.items() if e["score"] >= mn and not isavoid(e)], key=lambda x: -x[1]["score"])[:n_exploit]
    taken = {k for k, _ in like}
    pool = sorted(
        [(k, e) for k, e in b.items() if k not in taken and not isavoid(e) and (0 <= e["score"] < mn or e["n"] <= 2)],
        key=lambda x: (x[1]["n"], x[1]["last"]),
    )[:n_explore]
    tot = sum(e["score"] for _, e in like) or 1.0
    f = lambda k, e, w, why: {"scope": k[0], "key": k[1], "weight": round(w, 4), "score": round(e["score"], 3), "evidence": e["n"], "why": why}
    ex = [f(k, e, (1 - r_) * e["score"] / tot, "exploit") for k, e in like]
    xp = [f(k, e, r_ / len(pool), "explore") for k, e in pool] if pool else []
    if not xp and ex:
        for x in ex:
            x["weight"] = round(x["weight"] / (1 - r_), 4)
    return {"explore_ratio": r_ if xp else 0.0, "exploit": ex, "explore": xp, "scope_note": "新闻/项目类（不含设计）", "note": "按 weight 分配探索与利用"}


def export(c):
    t = lambda q: [dict(r) for r in c.execute(q)]
    return {
        "exported_at": now(),
        "config": cfg(c),
        "signals": t("SELECT id,ts,user,source_type,item_id,item_url,title,topic,tags,author,action,value,meta FROM signals ORDER BY id"),
        "memories": t("SELECT id,text,polarity,scope,key,tags,confidence,evidence_count,first_seen,last_seen,half_life_days,status,source,score,meta FROM memories ORDER BY id"),
        "items": t("SELECT item_id,url,title,summary,tags,source,date FROM items ORDER BY date,item_id"),
        "memory_evidence": t("SELECT memory_id,signal_id,weight FROM memory_evidence ORDER BY memory_id,signal_id"),
        "sources": t("SELECT * FROM sources ORDER BY name"),
        "entities": t("SELECT * FROM entities ORDER BY id"),
        "weekly_themes": list_weekly_themes(c, limit=50),
    }


def list_memories(c, scope=None, polarity=None, source=None, include_invalid=False, limit=100):
    sql, a = "SELECT * FROM memories WHERE 1=1", []
    if not include_invalid:
        sql += " AND status='active' AND invalid_at IS NULL"
    for col, v in (("scope", scope), ("polarity", polarity), ("source", source)):
        if v:
            sql += f" AND {col}=?"
            a.append(v)
    sql += " ORDER BY source='manual' DESC, abs(coalesce(score,1))*confidence DESC, id LIMIT ?"
    a.append(int(limit))
    return [_mem(r, True) for r in c.execute(sql, a)]


def export_md(c):
    rows = c.execute(
        """SELECT * FROM memories WHERE status='active' AND invalid_at IS NULL
        ORDER BY scope, source='manual' DESC, abs(coalesce(score,1))*confidence DESC"""
    ).fetchall()
    out = [
        "---", "title: DiaoDaily 偏好记忆", "type: preferences", f"exported_at: {now()}", f"active: {len(rows)}", "---", "",
        f"# DiaoDaily 偏好记忆（active {len(rows)} 条，导出于 {now()} UTC）", "",
    ]
    cur = None
    for r in rows:
        if r["scope"] != cur:
            cur = r["scope"]
            out += ["", f"## {LABEL.get(cur, cur)}（{cur}）"]
        tg = " ".join("#" + re.sub(r"\s+", "-", x) for x in json.loads(r["tags"])[:6])
        out.append(f"- [{r['polarity']}] {r['text']} {tg} ({r['source']}, {r['confidence']:.2f}, {r['evidence_count']}) `#{r['id']}`")
    return "\n".join(out) + "\n"


def purge_test(c):
    c.execute("DROP TRIGGER IF EXISTS sig_noupd")
    n = c.execute("DELETE FROM signals WHERE json_extract(meta,'$.test') OR title GLOB 'TEST*' OR item_id GLOB 'TEST*'").rowcount
    m = c.execute("DELETE FROM memories WHERE text GLOB 'TEST*' OR key GLOB '*TEST*'").rowcount
    c.execute("DELETE FROM memory_evidence WHERE signal_id NOT IN (SELECT id FROM signals) OR memory_id NOT IN (SELECT id FROM memories)")
    c.execute("DELETE FROM sources WHERE name GLOB 'TEST*'")
    i = c.execute("DELETE FROM items WHERE item_id GLOB 'TEST*' OR title GLOB 'TEST*'").rowcount
    c.execute("DELETE FROM feed_items WHERE item_id GLOB 'TEST*' OR title GLOB 'TEST*'")
    c.execute("DELETE FROM design_elements WHERE element_id GLOB 'TEST*' OR title GLOB 'TEST*'")
    c.execute("DELETE FROM design_element_aliases WHERE element_id NOT IN (SELECT element_id FROM design_elements)")
    c.execute("DELETE FROM design_element_embeddings WHERE element_id NOT IN (SELECT element_id FROM design_elements)")
    c.commit()
    c.executescript(SCHEMA)
    return {"signals": n, "memories": m, "items": i}


# ---------- design helpers ----------
def design_item_id(date, site):
    a = re.sub(r"[^a-z0-9]+", "-", site.lower()).strip("-")[:40] or "item"
    return f"design:{date}:{a}-{hashlib.sha1(site.encode()).hexdigest()[:6]}"


def design_brand(site):
    return site.split("·")[0].strip()[:120]


def design_signals(c, r, origin="api", commit=True):
    date, site = r["date"], r["site"]
    if site == "test" or r.get("test"):
        return []
    iid = r.get("item_id") or design_item_id(date, site)
    kind = (r.get("kind") or ("app" if "mobbin.com" in (r.get("url") or "") else "web")).lower()
    if kind not in ("web", "macos", "app"):
        kind = "web"
    tags = ["design", "format:" + kind] + ["elem:" + t["id"] for t in (r.get("tokens") or []) if isinstance(t, dict) and t.get("id")][:15]
    upsert_item(c, iid, r.get("url") or None, site, r.get("notes"), tags, "design", date, commit=False)
    base = {
        "source_type": "design", "item_id": iid, "item_url": r.get("url") or None, "title": site,
        "topic": "design:" + kind, "tags": tags, "author": design_brand(site), "ts": r.get("ts"),
        "meta": {"origin": origin, "date": date, "kind": kind, **({"focus": r["focus"]} if r.get("focus") else {}), **({"reasons": r["reasons"]} if r.get("reasons") else {})},
    }
    out = []
    if r.get("rating"):
        out.append(add_signal(c, {**base, "action": "rate", "value": r["rating"]}, f"rate|{date}|{site}|{r.get('rating')}|{r.get('ts')}", commit=False))
    if r.get("fav") is True:
        out.append(add_signal(c, {**base, "action": "fav"}, f"fav|{date}|{site}", commit=False))
    elif r.get("fav") is False:
        out.append(add_signal(c, {**base, "action": "unfav"}, f"unfav|{date}|{site}|{r.get('ts')}", commit=False))
    if commit:
        c.commit()
    return out


def read_signal(c, date, kind, ts=None, origin="api"):
    st = "design" if kind == "design" else "news"
    return add_signal(
        c,
        {
            "source_type": st, "action": "read", "item_id": f"{kind}-page:{date}",
            "title": f"{'设计灵感' if kind == 'design' else '叼报'} {date}", "topic": "page:" + kind,
            "ts": ts, "meta": {"origin": origin, "date": date},
        },
        f"read|{date}|{kind}",
    )


def import_existing(c, md_json=None):
    L = lambda p, d: json.load(open(p, encoding="utf-8")) if os.path.exists(p) else d
    before = c.execute("SELECT count(*) FROM signals").fetchone()[0]
    for r in L(DATA + "/feedback.json", {}).values():
        design_signals(c, r, "import:feedback.json", False)
    for r in L(DATA + "/library.json", []):
        design_signals(c, r, "import:library.json", False)
    if os.path.isdir(FAV):
        for s in sorted(os.listdir(FAV)):
            m = L(f"{FAV}/{s}/meta.json", None)
            if not m:
                continue
            if s.startswith("lib-") or not m.get("date"):
                upsert_item(c, "design:" + s, m.get("url"), m.get("site") or s, (m.get("notes") or "")[:2000], ["design", "library"], "design", m.get("date"), commit=False)
                add_signal(
                    c,
                    {
                        "source_type": "design", "action": "fav", "item_id": "design:" + s,
                        "item_url": m.get("url") if str(m.get("url", "")).startswith("http") else None,
                        "title": m.get("site") or s, "author": design_brand(m.get("site") or s[4:]), "topic": "design:web",
                        "tags": ["design", "format:web", "library"], "ts": m.get("ts"), "meta": {"origin": "import:favorites/" + s},
                    },
                    f"fav|lib|{s}", commit=False,
                )
            else:
                design_signals(c, m, "import:favorites/" + s, False)
    for d, v in L(DATA + "/read.json", {}).items():
        for k, ts in v.items():
            if k in ("x", "design"):
                read_signal(c, d, k, ts, "import:read.json")
    if md_json and os.path.exists(md_json):
        md = json.load(open(md_json, encoding="utf-8"))
        for r in md["rows"]:
            r["ts"] = r["date"] + "T12:00:00Z"
            if c.execute("SELECT 1 FROM signals WHERE item_id=? LIMIT 1", (design_item_id(r["date"], r["site"]),)).fetchone():
                continue
            design_signals(c, r, "import:preferences.md", False)
        for n in md["notes"]:
            remember(
                c, n,
                "avoid" if "勿用" in n else ("neutral" if "中性" in n else ("avoid" if ("回避" in n or "少用" in n) else "like")),
                "design", ["design", "preferences.md"], 0.7, meta={"origin": "import:preferences.md"},
            )
    c.commit()
    return {"new_signals": c.execute("SELECT count(*) FROM signals").fetchone()[0] - before}


def counts(c):
    return {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("signals", "memories", "items", "feed_items", "weekly_themes")}


# ---------- CLI ----------
def _out(o, md=False):
    if md and isinstance(o, dict) and "date" in o and "explore_ratio" in o:
        print(f"# 偏好画像 {o['date']}（{o['tz']}，半衰期 {o['half_life_days']} 天，探索 {int(o['explore_ratio']*100)}%，信号 {o['signals']}）")
        for s in ("topic", "author", "design", "format", "element", "lang"):
            if s not in o:
                continue
            print(f"\n## {LABEL[s]}")
            for pol in ("like", "avoid"):
                xs = o[s][pol]
                if xs:
                    print(f"- {'喜欢' if pol == 'like' else '回避'}：" + "；".join(f"{x['key']} {x['weight']:+.2f}（{x['evidence']}）" for x in xs))
        rc = o.get("recommend") or {}
        if rc.get("exploit"):
            print("\n## 推荐权重（exploit %d%% / explore %d%%）" % (round((1 - rc["explore_ratio"]) * 100), round(rc["explore_ratio"] * 100)))
        for x in rc.get("exploit", []) + rc.get("explore", []):
            print(f"- {x['why']} {x['scope']}:{x['key']} {x['weight']:.3f}")
        if o["manual"]:
            print("\n## 手动记忆\n" + "\n".join(f"- [{m['polarity']}] {m['text']}" for m in o["manual"]))
        ks = (o.get("keys") or {}).get("top") or []
        if ks:
            print("\n## 钥匙级（learning v2）")
            for x in ks[:16]:
                print(f"- {x['side']} {x['key']} strength={x['strength']} alone={x['alone_factor']}")
        return
    print(json.dumps(o, ensure_ascii=False, indent=1))


def main(argv=None):
    p = argparse.ArgumentParser(prog="prefs.py", description="DiaoDaily 叼报 偏好库 CLI v6")
    p.add_argument("--db")
    sp = p.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("add-signal")
    a.add_argument("--json", help="full JSON object (or '-' for stdin)")
    for f in ("source-type", "action", "item-id", "item-url", "title", "topic", "tags", "author", "ts", "user"):
        a.add_argument("--" + f)
    a.add_argument("--value", type=float)
    a.add_argument("--meta")
    s = sp.add_parser("search")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=20)
    pr = sp.add_parser("profile")
    pr.add_argument("--date")
    pr.add_argument("--md", action="store_true")
    pr.add_argument("--top", type=int, default=8)
    m = sp.add_parser("memories")
    m.add_argument("--scope")
    m.add_argument("--polarity")
    m.add_argument("--q")
    m.add_argument("--all", action="store_true")
    m.add_argument("--limit", type=int, default=50)
    for nm in ("remember", "add-memory"):
        r = sp.add_parser(nm)
        r.add_argument("text")
        r.add_argument("--polarity", default="like", choices=POLARITY)
        r.add_argument("--scope", default="topic")
        r.add_argument("--tags")
        r.add_argument("--confidence", type=float, default=0.8)
        r.add_argument("--key")
    lm = sp.add_parser("list-memories")
    lm.add_argument("--scope")
    lm.add_argument("--polarity")
    lm.add_argument("--source")
    lm.add_argument("--include-invalid", action="store_true")
    lm.add_argument("--limit", type=int, default=100)
    iv = sp.add_parser("invalidate-memory")
    iv.add_argument("id", type=int)
    iv.add_argument("--reason", default="user")
    iv.add_argument("--superseded-by", type=int)
    me = sp.add_parser("memory-evidence")
    me.add_argument("id", type=int)
    me.add_argument("--limit", type=int, default=50)
    sp.add_parser("sources")
    dd = sp.add_parser("dedupe-memories")
    dd.add_argument("--dry-run", action="store_true")
    sp.add_parser("derive")
    e = sp.add_parser("export")
    e.add_argument("--json", action="store_true", default=True)
    e.add_argument("--md", action="store_true")
    i = sp.add_parser("import")
    i.add_argument("--md-json")
    sp.add_parser("stats")
    sp.add_parser("purge-test")
    c_ = sp.add_parser("config")
    c_.add_argument("key", nargs="?")
    c_.add_argument("value", nargs="?")
    lk = sp.add_parser("learned")
    lk.add_argument("--limit", type=int, default=50)
    lk.add_argument("--date")
    ck = sp.add_parser("clear-key")
    ck.add_argument("key")
    ck.add_argument("--kind", default="both", choices=("penalty", "boost", "both"))
    ck.add_argument("--reason", default="user")
    fk = sp.add_parser("factor")
    fk.add_argument("--json", help="card JSON or '-' stdin")
    fk.add_argument("--url")
    fk.add_argument("--author")
    fk.add_argument("--topic")
    fk.add_argument("--tags")
    fk.add_argument("--source-type", default="news")
    fk.add_argument("--item-id")
    ig = sp.add_parser("ingest")
    ig.add_argument("json_file")
    br = sp.add_parser("brief")
    br.add_argument("--days", type=int, default=30)
    ts_p = sp.add_parser("theme-save")
    ts_p.add_argument("json_file")
    ts_p.add_argument("--no-strict", action="store_true")
    tc_p = sp.add_parser("theme-current")
    tc_p.add_argument("--week")
    vbf = sp.add_parser("vault-backfill")
    vbf.add_argument("--data-dir", default=DATA)
    vbf.add_argument("--site-dir", default=os.environ.get("DAILY_SITE_DIR", "/srv/daily/site"))
    vbf.add_argument("--fav-dir", default=FAV)
    vbf.add_argument("--git-ref")
    vbf.add_argument("--embed", action="store_true")
    vre = sp.add_parser("vault-reindex-embed")
    vre.add_argument("--batch-size", type=int, default=None)
    vre.add_argument("--status")
    vse = sp.add_parser("vault-search")
    vse.add_argument("query", nargs="?", default="")
    vse.add_argument("--platform")
    vse.add_argument("--category")
    vse.add_argument("--limit", type=int, default=6)
    vse.add_argument("--include-recommended", action="store_true")
    sp.add_parser("vault-stats")

    ar = p.parse_args(argv)
    c = connect(ar.db)
    try:
        if ar.cmd == "add-signal":
            if ar.json:
                d = json.load(sys.stdin) if ar.json == "-" else json.loads(ar.json)
            else:
                d = {k.replace("-", "_"): getattr(ar, k.replace("-", "_")) for k in ("source-type", "action", "item-id", "item-url", "title", "topic", "author", "ts", "user", "value")}
                d["tags"] = ar.tags
                d["meta"] = json.loads(ar.meta) if ar.meta else {}
                d = {k: v for k, v in d.items() if v is not None}
            _out(add_signal(c, d))
        elif ar.cmd == "search":
            _out(search(c, ar.query, ar.limit))
        elif ar.cmd == "profile":
            _out(profile(c, ar.date, ar.top), ar.md)
        elif ar.cmd == "memories":
            _out(
                memories(c, ar.scope, ar.polarity, ar.q, "archived" if ar.all else "active", ar.limit)
                if not ar.all else [_mem(x, True) for x in c.execute("SELECT * FROM memories ORDER BY id")]
            )
        elif ar.cmd == "list-memories":
            _out(list_memories(c, ar.scope, ar.polarity, ar.source, ar.include_invalid, ar.limit))
        elif ar.cmd == "invalidate-memory":
            _out(invalidate_memory(c, ar.id, ar.reason, ar.superseded_by))
        elif ar.cmd == "memory-evidence":
            _out(memory_evidence(c, ar.id, ar.limit))
        elif ar.cmd == "sources":
            _out(sources(c))
        elif ar.cmd == "dedupe-memories":
            _out(dedupe_memories(c, ar.dry_run))
        elif ar.cmd in ("remember", "add-memory"):
            _out(remember(c, ar.text, ar.polarity, ar.scope, ar.tags, ar.confidence, ar.key))
        elif ar.cmd == "derive":
            _out({"at": now(), **derive(c), **counts(c)})
        elif ar.cmd == "export":
            if ar.md:
                sys.stdout.write(export_md(c))
            else:
                _out(export(c))
        elif ar.cmd == "import":
            _out({**import_existing(c, ar.md_json), **counts(c)})
        elif ar.cmd == "stats":
            _out({
                **counts(c),
                "by_action": {r[0]: r[1] for r in c.execute("SELECT action,count(*) FROM signals GROUP BY 1")},
                "by_source": {r[0]: r[1] for r in c.execute("SELECT source_type,count(*) FROM signals GROUP BY 1")},
                "memory_evidence": c.execute("SELECT count(*) FROM memory_evidence").fetchone()[0],
                "invalid_memories": c.execute("SELECT count(*) FROM memories WHERE invalid_at IS NOT NULL").fetchone()[0],
                "config": cfg(c),
            })
        elif ar.cmd == "purge-test":
            _out(purge_test(c))
        elif ar.cmd == "config":
            if ar.key and ar.value is not None:
                c.execute("INSERT OR REPLACE INTO config VALUES(?,?)", (ar.key, json.dumps(json.loads(ar.value))))
                c.commit()
            _out(cfg(c))
        elif ar.cmd == "learned":
            asof = None
            if ar.date:
                d = datetime.date.fromisoformat(ar.date)
                asof = datetime.datetime.combine(d, datetime.time(23, 59, 59), SH).astimezone(datetime.timezone.utc)
            _out(learned_keys(c, asof, ar.limit))
        elif ar.cmd == "clear-key":
            _out(clear_learned_key(c, ar.key, ar.kind, ar.reason))
        elif ar.cmd == "factor":
            if ar.json:
                card = json.load(sys.stdin) if ar.json == "-" else json.loads(ar.json)
            else:
                card = {
                    "item_url": ar.url, "url": ar.url, "author": ar.author, "topic": ar.topic,
                    "tags": ar.tags.split(",") if ar.tags else [], "source_type": ar.source_type,
                    "item_id": ar.item_id, "source": ar.source_type,
                }
                card = {k: v for k, v in card.items() if v is not None}
            _out(item_factor(c, card))
        elif ar.cmd == "ingest":
            doc = json.load(open(ar.json_file, encoding="utf-8"))
            items = doc.get("items") if isinstance(doc, dict) else doc
            _out(ingest_feed_items(c, items))
        elif ar.cmd == "brief":
            _out(preference_brief(c, days=ar.days))
        elif ar.cmd == "theme-save":
            th = json.load(open(ar.json_file, encoding="utf-8"))
            _out(save_weekly_theme(c, th, strict=not ar.no_strict))
        elif ar.cmd == "theme-current":
            _out(get_current_theme(c, week=ar.week) or {})
        elif ar.cmd == "vault-backfill":
            _out(design_vault.backfill(c, data_dir=ar.data_dir, site_dir=ar.site_dir, fav_dir=ar.fav_dir, git_ref=ar.git_ref, with_embed=ar.embed))
        elif ar.cmd == "vault-reindex-embed":
            sts = tuple(x.strip() for x in ar.status.split(",") if x.strip()) if ar.status else None
            _out(design_embed.sync_embeddings(c, batch_size=ar.batch_size, statuses=sts))
        elif ar.cmd == "vault-search":
            _out(design_vault.search_elements(c, query=ar.query, platform=ar.platform, category=ar.category, include_recommended=ar.include_recommended, limit=ar.limit))
        elif ar.cmd == "vault-stats":
            _out(design_vault.catalog(c))
    except ValueError as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    finally:
        c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
