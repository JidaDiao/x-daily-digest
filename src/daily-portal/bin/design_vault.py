#!/usr/bin/env python3
"""Design Vault · 收藏设计元素统一索引、6 源幂等回填与混合检索引擎（Schema v7）。

粒度收敛为两层：
- entry: 完整灵感卡 / 交互流（如 design:2026-12-10:dub、design:lib-antigravity-featured）
- atom:  按设计思路拆解出的 1–4 个可独立迁移原子件（历史 design-tokens.json 无缝映射并保留 token:* 别名）
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import html as _html
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.parse

try:
    import design_embed as demb
    import design_synonyms as dsyn
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import design_embed as demb
    import design_synonyms as dsyn

MAX_ATOMS_PER_ENTRY = 4

VAULT_SCHEMA = """
CREATE TABLE IF NOT EXISTS design_elements (
  element_id        TEXT PRIMARY KEY,
  granularity       TEXT NOT NULL CHECK(granularity IN ('entry','atom')),
  parent_id         TEXT,
  atom_role         TEXT CHECK(atom_role IS NULL OR atom_role IN (
                      'structure','affordance','state_cue','motion','surface','choreography')),
  pairs_with        TEXT NOT NULL DEFAULT '[]',
  canonical_key     TEXT NOT NULL UNIQUE,
  source_origin     TEXT NOT NULL,
  title             TEXT NOT NULL,
  subtitle          TEXT,
  brand             TEXT,
  url               TEXT,
  url_norm          TEXT,
  date              TEXT,
  platform          TEXT NOT NULL DEFAULT 'web'
                    CHECK(platform IN ('web','macos','ios','cross')),
  focus             TEXT NOT NULL DEFAULT 'interaction'
                    CHECK(focus IN ('interaction','ui','both')),
  category          TEXT NOT NULL DEFAULT 'component'
                    CHECK(category IN ('motion','interaction','layout','component','card','navigation','typography','color_surface')),
  patterns          TEXT NOT NULL DEFAULT '[]',
  use_cases         TEXT NOT NULL DEFAULT '[]',
  aesthetic         TEXT NOT NULL DEFAULT '[]',
  motion_level      TEXT NOT NULL DEFAULT 'subtle'
                    CHECK(motion_level IN ('none','subtle','expressive')),
  surface_tone      TEXT NOT NULL DEFAULT 'any'
                    CHECK(surface_tone IN ('light','dark','dual','any')),
  tags              TEXT NOT NULL DEFAULT '[]',
  summary           TEXT NOT NULL DEFAULT '',
  design_principle  TEXT,
  retrieval_queries TEXT NOT NULL DEFAULT '[]',
  how               TEXT,
  fresh             TEXT,
  params            TEXT NOT NULL DEFAULT '[]',
  adapt_notes       TEXT,
  avoid_when        TEXT,
  has_code          INTEGER NOT NULL DEFAULT 0,
  has_media         INTEGER NOT NULL DEFAULT 0,
  css               TEXT,
  js                TEXT,
  code              TEXT,
  demo_html         TEXT,
  knobs             TEXT NOT NULL DEFAULT '[]',
  media             TEXT NOT NULL DEFAULT '[]',
  status            TEXT NOT NULL DEFAULT 'recommended'
                    CHECK(status IN ('favorite','recommended','avoid','archived')),
  explicit_fav      INTEGER NOT NULL DEFAULT 0,
  rating            REAL,
  user_reasons      TEXT NOT NULL DEFAULT '[]',
  user_comment      TEXT,
  avoid_reason      TEXT,
  fav_at            TEXT,
  usage_count       INTEGER NOT NULL DEFAULT 0,
  last_used_at      TEXT,
  enriched_at       TEXT,
  enriched_by       TEXT,
  decomposed_at     TEXT,
  decomposed_by     TEXT,
  body_text         TEXT NOT NULL DEFAULT '',
  aesthetic_brand   TEXT NOT NULL DEFAULT '',
  search_cjk        TEXT NOT NULL DEFAULT '',
  search_synonyms   TEXT NOT NULL DEFAULT '',
  code_hints        TEXT NOT NULL DEFAULT '',
  updated_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS de_filter ON design_elements(status, platform, category, granularity);
CREATE INDEX IF NOT EXISTS de_parent ON design_elements(parent_id);
CREATE INDEX IF NOT EXISTS de_brand ON design_elements(brand);
CREATE INDEX IF NOT EXISTS de_url ON design_elements(url_norm);

CREATE TABLE IF NOT EXISTS design_element_aliases (
  alias_id   TEXT PRIMARY KEY,
  element_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS dea_elem ON design_element_aliases(element_id);

CREATE TABLE IF NOT EXISTS design_element_embeddings (
  element_id TEXT NOT NULL,
  slot       TEXT NOT NULL CHECK(slot IN ('intent','mechanism','vibe','visual')),
  model      TEXT NOT NULL,
  dim        INTEGER NOT NULL,
  dtype      TEXT NOT NULL DEFAULT 'float16',
  text_hash  TEXT NOT NULL,
  vec        BLOB NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (element_id, slot, model, dim)
);
CREATE INDEX IF NOT EXISTS dee_model_slot ON design_element_embeddings(model, dim, slot);

CREATE TABLE IF NOT EXISTS design_usage_log (
  id         INTEGER PRIMARY KEY,
  element_id TEXT NOT NULL,
  project    TEXT NOT NULL,
  feature    TEXT NOT NULL,
  note       TEXT,
  ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS dul_elem ON design_usage_log(element_id, ts);

CREATE VIRTUAL TABLE IF NOT EXISTS design_elements_fts USING fts5(
  title, patterns, use_cases, tags, body_text, aesthetic_brand, search_cjk, search_synonyms, code_hints,
  content='design_elements',
  content_rowid='rowid',
  tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS de_ai AFTER INSERT ON design_elements BEGIN
  INSERT INTO design_elements_fts(rowid,title,patterns,use_cases,tags,body_text,aesthetic_brand,search_cjk,search_synonyms,code_hints)
  VALUES(new.rowid,new.title,new.patterns,new.use_cases,new.tags,new.body_text,new.aesthetic_brand,new.search_cjk,new.search_synonyms,new.code_hints);
END;
CREATE TRIGGER IF NOT EXISTS de_ad AFTER DELETE ON design_elements BEGIN
  INSERT INTO design_elements_fts(design_elements_fts,rowid,title,patterns,use_cases,tags,body_text,aesthetic_brand,search_cjk,search_synonyms,code_hints)
  VALUES('delete',old.rowid,old.title,old.patterns,old.use_cases,old.tags,old.body_text,old.aesthetic_brand,old.search_cjk,old.search_synonyms,old.code_hints);
END;
CREATE TRIGGER IF NOT EXISTS de_au AFTER UPDATE ON design_elements BEGIN
  INSERT INTO design_elements_fts(design_elements_fts,rowid,title,patterns,use_cases,tags,body_text,aesthetic_brand,search_cjk,search_synonyms,code_hints)
  VALUES('delete',old.rowid,old.title,old.patterns,old.use_cases,old.tags,old.body_text,old.aesthetic_brand,old.search_cjk,old.search_synonyms,old.code_hints);
  INSERT INTO design_elements_fts(rowid,title,patterns,use_cases,tags,body_text,aesthetic_brand,search_cjk,search_synonyms,code_hints)
  VALUES(new.rowid,new.title,new.patterns,new.use_cases,new.tags,new.body_text,new.aesthetic_brand,new.search_cjk,new.search_synonyms,new.code_hints);
END;
"""

_TRACKING_KEYS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "ref", "fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "si",
}
_GENERIC_URLS = {"", "https://mobbin.com", "https://mobbin.com/", "https://mobbin.com/screens", "https://mobbin.com/flows"}
_SOURCE_RANK = {
    "feedback_json": 1,
    "favorites_meta": 2,
    "gh_pages": 3,
    "library_json": 4,
    "design_tokens": 4,
    "feed_items": 5,
    "muse_atom": 5,
    "manual": 6,
}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_schema(c: sqlite3.Connection, commit: bool = False) -> None:
    # 已初始化库直接跳过 executescript()，避免隐式 COMMIT 破坏调用方事务及热路径重复 DDL
    row = c.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN "
        "('design_elements','design_element_aliases','design_element_embeddings','design_usage_log','design_elements_fts')"
    ).fetchone()
    if row and int(row[0]) == 5:
        return
    c.executescript(VAULT_SCHEMA)
    if commit:
        c.commit()


def normalize_url(url: str | None) -> str:
    parts = urllib.parse.urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", parts.path or "") or "/"
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k.lower() not in _TRACKING_KEYS and not k.lower().startswith("utm_")]
    kept.sort()
    return urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(kept), ""))


def _slug_ascii(text: str, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:limit] or "item"


def _slug_key(text: str, limit: int = 80) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", (text or "").strip().lower()).strip("-")[:limit] or "item"


def brand_of(title: str | None) -> str:
    return (title or "").split("·")[0].strip()[:120]


def py_design_item_id(date: str, site: str) -> str:
    h = hashlib.sha1(site.encode("utf-8")).hexdigest()[:6]
    return f"design:{date}:{_slug_ascii(site, 40)}-{h}"


def js_design_item_id(date: str, site: str) -> str:
    return f"design:{date or 'live'}:{_slug_ascii(site, 40)}"


def legacy_slug(date: str, site: str) -> str:
    h = hashlib.sha1(site.encode("utf-8")).hexdigest()[:6]
    return f"{date}-{_slug_ascii(site, 40)}-{h}"


def _norm_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (title or "").lower())


def canonical_key_for_entry(date: str | None, title: str, url: str | None = None, slug_hint: str | None = None) -> str:
    if slug_hint and str(slug_hint).startswith("lib-"):
        return f"entry:{slug_hint}"
    unorm = normalize_url(url)
    dt = (date or "undated").strip()
    if unorm and unorm not in _GENERIC_URLS:
        # 避免同日同根域名站被误并，保留完整规范 URL；若同日同 URL 则精准归并
        return f"entry:{dt}:url:{unorm}"
    return f"entry:{dt}:title:{_norm_title_key(title) or _slug_ascii(title)}"


def aliases_for_entry(
    date: str | None,
    title: str,
    block_key: str | None = None,
    item_id: str | None = None,
    slug_hint: str | None = None,
) -> list[str]:
    out: list[str] = []
    if item_id:
        out.append(item_id.strip())
    if slug_hint:
        sh = slug_hint.strip()
        out.append(sh)
        if not sh.startswith("design:"):
            out.append(f"design:{sh}")
    if date and title:
        out.append(py_design_item_id(date, title))
        out.append(js_design_item_id(date, title))
        out.append(legacy_slug(date, title))
    if date and block_key:
        bk = re.sub(r"[^A-Za-z0-9_-]", "-", block_key.strip())
        if bk:
            out.append(f"design:{date}:{bk}")
    return list(dict.fromkeys(x for x in out if x))


def _jload(val, default):
    if val is None:
        return default
    if isinstance(val, (list, dict)):
        return val
    try:
        return json.loads(val)
    except Exception:
        return default


def _jlist_unique(vals, limit: int = 40) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for x in vals or []:
        s = str(x).strip()
        if not s:
            continue
        lk = s.lower()
        if lk in seen:
            continue
        seen.add(lk)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def _strip_tags(fragment: str) -> str:
    txt = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", fragment or "", flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", _html.unescape(txt)).strip()


def _build_derived_columns(rec: dict) -> tuple[str, str, str, str, str]:
    patterns = _jlist_unique(_jload(rec.get("patterns"), []))
    use_cases = _jlist_unique(_jload(rec.get("use_cases"), []))
    retrieval_qs = _jlist_unique(_jload(rec.get("retrieval_queries"), []))
    aesthetic = _jlist_unique(_jload(rec.get("aesthetic"), []))
    tags = _jlist_unique(_jload(rec.get("tags"), []))
    params = _jlist_unique(_jload(rec.get("params"), []))

    body_text = " ".join(
        str(x).strip()
        for x in (
            rec.get("subtitle"),
            rec.get("summary"),
            rec.get("design_principle"),
            " ".join(retrieval_qs),
            rec.get("how"),
            rec.get("fresh"),
            " ".join(params[:12]),
            rec.get("user_comment"),
            rec.get("adapt_notes"),
            rec.get("avoid_when"),
            rec.get("avoid_reason"),
        )
        if x and str(x).strip()
    )[:6000]
    aesthetic_brand = " ".join(x for x in (*aesthetic, rec.get("brand") or "", rec.get("atom_role") or "", rec.get("surface_tone") or "") if x)
    full_for_cjk = " ".join(
        x for x in (rec.get("title") or "", " ".join(use_cases), " ".join(tags), body_text, aesthetic_brand) if x
    )
    syns = dsyn.expand_synonyms(f"{rec.get('title') or ''} {' '.join(patterns)} {' '.join(use_cases)} {' '.join(tags)} {body_text}", max_terms=64)
    cjk = dsyn.cjk_bigrams(full_for_cjk + " " + " ".join(syns), max_tokens=200)
    hints = dsyn.extract_code_hints(rec.get("css"), rec.get("js"), rec.get("code"), rec.get("demo_html"))
    return body_text, aesthetic_brand, " ".join(cjk), " ".join(syns), " ".join(hints)


def register_aliases(c: sqlite3.Connection, element_id: str, aliases: list[str]) -> None:
    for al in aliases:
        al_s = (al or "").strip()[:240]
        if al_s:
            c.execute("INSERT OR IGNORE INTO design_element_aliases(alias_id, element_id) VALUES(?,?)", (al_s, element_id))


def resolve_element_id(c: sqlite3.Connection, raw_id: str) -> str | None:
    key = (raw_id or "").strip()
    if not key:
        return None
    r = c.execute("SELECT element_id FROM design_elements WHERE element_id=?", (key,)).fetchone()
    if r:
        return r["element_id"]
    a = c.execute("SELECT element_id FROM design_element_aliases WHERE alias_id=?", (key,)).fetchone()
    return a["element_id"] if a else None


_ENRICH_RANK = {"rule": 0, "muse": 1, "grok": 1, "dual": 2, "manual": 3}
_VALID_ENRICH_BY = ("muse", "grok", "dual", "manual")
_DEGENERATE_JS_ID_RE = re.compile(r"^design:[^:]+:item$")
_HEX_COLOR_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-fA-F])")
_HEX6_FULL_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_FEED_EXTRA_KEYS = (
    "palette", "type_scale", "presentation", "default_view",
    "fidelity", "fidelity_issues", "craft_meta", "stage_bg", "demo_scale", "design_width",
)
_KNOWN_PLATFORM_ALIASES = set(dsyn.PLATFORMS) | {
    "app", "iphone", "ipad", "mobile", "android", "mac", "osx", "macos", "desktop", "cross-platform", "multi",
}


def _extract_color_swatches(palette=None, *texts: str | None, limit: int = 5) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    def _push(raw: str):
        s = raw.strip()
        if not s.startswith("#"):
            return
        if len(s) == 4:
            s = "#" + "".join(ch * 2 for ch in s[1:])
        if not _HEX6_FULL_RE.fullmatch(s):
            return
        low = s.lower()
        if low not in seen:
            seen.add(low)
            out.append(low)
    if isinstance(palette, list):
        for entry in palette:
            if isinstance(entry, dict) and entry.get("hex"):
                _push(str(entry["hex"]))
            elif isinstance(entry, str):
                _push(entry)
            if len(out) >= limit:
                return out
    for txt in texts:
        if not txt:
            continue
        for m in _HEX_COLOR_RE.findall(str(txt)[:4000]):
            _push(m)
            if len(out) >= limit:
                return out
    return out


def _feed_payload_extras(c: sqlite3.Connection, element_ids: list[str]) -> dict[str, dict]:
    if not element_ids:
        return {}
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feed_items'").fetchone():
        return {}
    uniq_ids = list(dict.fromkeys(eid for eid in element_ids if eid))
    alias_to_canon: dict[str, str] = {eid: eid for eid in uniq_ids}
    for i in range(0, len(uniq_ids), 400):
        chunk = uniq_ids[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        for ar in c.execute(f"SELECT alias_id, element_id FROM design_element_aliases WHERE element_id IN ({ph})", chunk).fetchall():
            alias_to_canon.setdefault(ar["alias_id"], ar["element_id"])
    lookup_ids = list(alias_to_canon.keys())
    direct_hits: set[str] = set()
    out: dict[str, dict] = {}
    for i in range(0, len(lookup_ids), 400):
        chunk = lookup_ids[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        for r in c.execute(f"SELECT item_id, payload FROM feed_items WHERE item_id IN ({ph})", chunk).fetchall():
            p = _jload(r["payload"], {})
            if not isinstance(p, dict):
                continue
            ext = {k: p[k] for k in _FEED_EXTRA_KEYS if p.get(k) is not None}
            if not ext:
                continue
            iid = r["item_id"]
            canon = alias_to_canon.get(iid, iid)
            is_direct = iid == canon
            if is_direct or canon not in direct_hits:
                out[canon] = ext
                if is_direct:
                    direct_hits.add(canon)
    return out


def _weak_merge_aliases(date: str | None, title: str | None, raw_id: str) -> set[str]:
    """剥离非 ASCII 或截断后易碰撞的 js_design_item_id，仅登记为读别名、不用于归并覆盖。"""
    weak: set[str] = set()
    t = (title or "").strip()
    dt = (date or "").strip()
    if dt and t:
        js_id = js_design_item_id(dt, t)
        if js_id != raw_id:
            ascii_full = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")
            if not ascii_full or ascii_full == "item" or len(ascii_full) > 40 or any(ord(ch) > 127 for ch in t):
                weak.add(js_id)
    return weak


def _strong_merge_aliases(element_id: str, aliases: list[str], date: str | None = None, title: str | None = None) -> list[str]:
    weak = _weak_merge_aliases(date, title, element_id)
    out: list[str] = []
    for al in aliases:
        if not al or al == element_id:
            continue
        if al in weak or _DEGENERATE_JS_ID_RE.match(al):
            continue
        out.append(al)
    return out


def _find_existing(
    c: sqlite3.Connection,
    element_id: str,
    canonical_key: str,
    aliases: list[str],
    date: str | None = None,
    title: str | None = None,
) -> dict | None:
    r = c.execute("SELECT * FROM design_elements WHERE element_id=?", (element_id,)).fetchone()
    if r:
        return dict(r)
    rc = c.execute("SELECT * FROM design_elements WHERE canonical_key=?", (canonical_key,)).fetchone()
    if rc:
        return dict(rc)
    for al in [element_id, *_strong_merge_aliases(element_id, aliases, date=date, title=title)]:
        if al != element_id:
            r = c.execute("SELECT * FROM design_elements WHERE element_id=?", (al,)).fetchone()
            if r:
                return dict(r)
        a = c.execute("SELECT element_id FROM design_element_aliases WHERE alias_id=?", (al,)).fetchone()
        if a:
            r2 = c.execute("SELECT * FROM design_elements WHERE element_id=?", (a["element_id"],)).fetchone()
            if r2:
                return dict(r2)
    return None


def _pick_str(old: str | None, new: str | None, prefer_new: bool) -> str | None:
    o = (old or "").strip()
    n = (new or "").strip()
    if not n:
        return o or None
    if not o:
        return n
    return n if (prefer_new or len(n) > len(o) * 1.25) else o


def _merge_media(old_list: list[dict], new_list: list[dict]) -> list[dict]:
    combined = [*(old_list or []), *(new_list or [])]
    video_posters = {
        str(item.get("poster") or "").strip()
        for item in combined
        if isinstance(item, dict) and item.get("kind") == "video" and str(item.get("poster") or "").strip()
    }
    out: list[dict] = []
    seen: set[str] = set()
    for item in combined:
        if not isinstance(item, dict):
            continue
        key = str(item.get("src") or item.get("fav_file") or item.get("poster") or ("inline" if item.get("inline") else "")).strip()
        if not key or key in seen:
            continue
        if item.get("kind") == "image" and key in video_posters:
            continue
        seen.add(key)
        out.append(item)
    return out


def upsert_element(c: sqlite3.Connection, doc: dict, aliases: list[str] | None = None, commit: bool = False, _retry: bool = True) -> str:
    """幂等写入或按富字段优先级合并单条 design_element，并同步别名表与 FTS5。"""
    gran = doc.get("granularity") if doc.get("granularity") in ("entry", "atom") else "entry"
    raw_id = str(doc["element_id"]).strip()[:200]
    ckey = str(doc.get("canonical_key") or raw_id).strip()[:400]
    alias_list = list(dict.fromkeys([raw_id, *(aliases or [])]))
    ex = _find_existing(c, raw_id, ckey, alias_list, date=doc.get("date"), title=doc.get("title"))

    new_origin = str(doc.get("source_origin") or "manual")
    old_origin = str(ex["source_origin"]) if ex else ""
    prefer_new = (not ex) or (_SOURCE_RANK.get(new_origin, 0) >= _SOURCE_RANK.get(old_origin, 0))
    old_er = _ENRICH_RANK.get(str(ex.get("enriched_by") or "rule"), 0) if ex else 0
    new_er = _ENRICH_RANK.get(str(doc.get("enriched_by") or "rule"), 0)
    keep_enriched = bool(ex and old_er >= 1 and new_er < old_er)
    eid = ex["element_id"] if ex else raw_id
    final_ckey = ex["canonical_key"] if ex else ckey

    def _pick_sem(old: str | None, new: str | None) -> str | None:
        if keep_enriched and (old or "").strip():
            return old
        return _pick_str(old, new, prefer_new)

    title = _pick_sem(ex["title"] if ex else None, doc.get("title")) or eid
    subtitle = _pick_str(ex["subtitle"] if ex else None, doc.get("subtitle"), prefer_new)
    brand = _pick_str(ex["brand"] if ex else None, doc.get("brand") or brand_of(title), prefer_new)
    url = _pick_str(ex["url"] if ex else None, doc.get("url"), prefer_new)
    unorm = normalize_url(url) if url else (ex["url_norm"] if ex else None)
    date = _pick_str(ex["date"] if ex else None, doc.get("date"), False) or doc.get("date")

    tags = _jlist_unique(_jload(ex["tags"], []) if ex else [])
    tags = _jlist_unique([*tags, *_jlist_unique(_jload(doc.get("tags"), []))], limit=30)
    patterns = _jlist_unique([*(_jload(ex["patterns"], []) if ex else []), *_jload(doc.get("patterns"), [])], limit=20)
    use_cases = _jlist_unique([*(_jload(ex["use_cases"], []) if ex else []), *_jload(doc.get("use_cases"), [])], limit=20)
    aesthetic = _jlist_unique([*(_jload(ex["aesthetic"], []) if ex else []), *_jload(doc.get("aesthetic"), [])], limit=16)
    retrieval_qs = _jlist_unique([*(_jload(ex["retrieval_queries"], []) if ex else []), *_jload(doc.get("retrieval_queries"), [])], limit=10)
    params = _jlist_unique([*(_jload(ex["params"], []) if ex else []), *_jload(doc.get("params"), [])], limit=24)
    pairs_with = _jlist_unique([*(_jload(ex["pairs_with"], []) if ex else []), *_jload(doc.get("pairs_with"), [])], limit=8)
    knobs = _jload(doc.get("knobs"), []) or (_jload(ex["knobs"], []) if ex else [])
    media = _merge_media(_jload(ex["media"], []) if ex else [], _jload(doc.get("media"), []))

    summary = _pick_sem(ex["summary"] if ex else None, doc.get("summary")) or ""
    principle = _pick_sem(ex["design_principle"] if ex else None, doc.get("design_principle"))
    how = _pick_str(ex["how"] if ex else None, doc.get("how"), prefer_new)
    fresh = _pick_str(ex["fresh"] if ex else None, doc.get("fresh"), prefer_new)
    adapt_notes = _pick_sem(ex["adapt_notes"] if ex else None, doc.get("adapt_notes"))
    avoid_when = _pick_sem(ex["avoid_when"] if ex else None, doc.get("avoid_when"))
    css = _pick_str(ex["css"] if ex else None, doc.get("css"), prefer_new)
    js = _pick_str(ex["js"] if ex else None, doc.get("js"), prefer_new)
    code = _pick_str(ex["code"] if ex else None, doc.get("code"), prefer_new)
    demo_html = _pick_str(ex["demo_html"] if ex else None, doc.get("demo_html"), prefer_new)

    raw_cat = doc.get("category") if (prefer_new or not ex) else (ex["category"] or doc.get("category"))
    category = ex["category"] if (keep_enriched and ex.get("category")) else dsyn.normalize_category(raw_cat, f"{title} {summary} {' '.join(tags)} {css or ''}")

    raw_plat = doc.get("platform") or (ex["platform"] if ex else None)
    platform = ex["platform"] if (keep_enriched and ex.get("platform")) else dsyn.normalize_platform(raw_plat, url, tags)
    raw_focus = doc.get("focus") or (ex["focus"] if ex else None)
    focus = ex["focus"] if (keep_enriched and ex.get("focus")) else dsyn.normalize_focus(raw_focus, category)
    atom_role = ex["atom_role"] if (keep_enriched and ex.get("atom_role")) else (doc.get("atom_role") or (ex["atom_role"] if ex else None))
    if gran == "atom" and atom_role not in dsyn.ATOM_ROLES:
        atom_role = dsyn.CATEGORY_DEFAULT_ROLE.get(category, "affordance")
    elif gran == "entry" and atom_role not in dsyn.ATOM_ROLES:
        atom_role = None

    motion_level = ex["motion_level"] if (keep_enriched and ex.get("motion_level")) else dsyn.infer_motion_level(doc.get("motion_level"), f"{title} {summary} {how or ''}", f"{css or ''} {code or ''}")
    surface_tone = ex["surface_tone"] if (keep_enriched and ex.get("surface_tone")) else dsyn.infer_surface_tone(doc.get("surface_tone"), f"{title} {summary} {' '.join(params)}", f"{css or ''} {code or ''}")

    parent_id = doc.get("parent_id") or (ex["parent_id"] if ex else None)
    status = doc.get("status") if doc.get("status") in dsyn.STATUS_VALUES else (ex["status"] if ex else "recommended")
    explicit_fav = int(doc["explicit_fav"]) if "explicit_fav" in doc and doc["explicit_fav"] is not None else (int(ex["explicit_fav"]) if ex else 0)
    rating = float(doc["rating"]) if doc.get("rating") is not None else (ex["rating"] if ex else None)
    user_reasons = _jlist_unique([*(_jload(ex["user_reasons"], []) if ex else []), *_jload(doc.get("user_reasons"), [])], limit=10)
    user_comment = _pick_str(ex["user_comment"] if ex else None, doc.get("user_comment"), True)
    avoid_reason = _pick_sem(ex["avoid_reason"] if ex else None, doc.get("avoid_reason"))
    fav_at = doc.get("fav_at") or (ex["fav_at"] if ex else None)
    enriched_at = (ex["enriched_at"] or _now()) if keep_enriched else (doc.get("enriched_at") or (ex["enriched_at"] if ex else _now()))
    enriched_by = ex["enriched_by"] if keep_enriched else (doc.get("enriched_by") or (ex["enriched_by"] if ex else None) or "rule")
    old_db = ex["decomposed_by"] if ex else None
    new_db = doc.get("decomposed_by")
    if old_db and (not new_db or _ENRICH_RANK.get(str(new_db), 0) < _ENRICH_RANK.get(str(old_db), 0)):
        decomposed_by = old_db
        decomposed_at = ex["decomposed_at"] if ex else doc.get("decomposed_at")
    else:
        decomposed_by = new_db or old_db
        decomposed_at = doc.get("decomposed_at") or (ex["decomposed_at"] if ex else None)
    origin = new_origin if prefer_new else old_origin

    has_code = 1 if any((s or "").strip() for s in (css, js, code, demo_html)) else 0
    has_media = 1 if media else 0

    rec = {
        "element_id": eid, "granularity": gran, "parent_id": parent_id, "atom_role": atom_role,
        "pairs_with": json.dumps(pairs_with, ensure_ascii=False), "canonical_key": final_ckey,
        "source_origin": origin, "title": title, "subtitle": subtitle, "brand": brand,
        "url": url, "url_norm": unorm, "date": date, "platform": platform, "focus": focus,
        "category": category, "patterns": json.dumps(patterns, ensure_ascii=False),
        "use_cases": json.dumps(use_cases, ensure_ascii=False), "aesthetic": json.dumps(aesthetic, ensure_ascii=False),
        "motion_level": motion_level, "surface_tone": surface_tone, "tags": json.dumps(tags, ensure_ascii=False),
        "summary": summary, "design_principle": principle, "retrieval_queries": json.dumps(retrieval_qs, ensure_ascii=False),
        "how": how, "fresh": fresh, "params": json.dumps(params, ensure_ascii=False),
        "adapt_notes": adapt_notes, "avoid_when": avoid_when, "has_code": has_code, "has_media": has_media,
        "css": css, "js": js, "code": code, "demo_html": demo_html,
        "knobs": json.dumps(knobs, ensure_ascii=False), "media": json.dumps(media, ensure_ascii=False),
        "status": status, "explicit_fav": explicit_fav, "rating": rating,
        "user_reasons": json.dumps(user_reasons, ensure_ascii=False), "user_comment": user_comment,
        "avoid_reason": avoid_reason, "fav_at": fav_at,
        "enriched_at": enriched_at, "enriched_by": enriched_by,
        "decomposed_at": decomposed_at, "decomposed_by": decomposed_by,
    }
    body_text, aesthetic_brand, search_cjk, search_syns, code_hints = _build_derived_columns(rec)
    rec.update(
        body_text=body_text, aesthetic_brand=aesthetic_brand, search_cjk=search_cjk,
        search_synonyms=search_syns, code_hints=code_hints, updated_at=_now(),
    )

    cols = list(rec.keys())
    ph = ",".join("?" for _ in cols)
    upd = ",".join(f"{col}=excluded.{col}" for col in cols if col not in ("element_id", "canonical_key"))
    try:
        c.execute(
            f"INSERT INTO design_elements({','.join(cols)}) VALUES({ph}) ON CONFLICT(element_id) DO UPDATE SET {upd}",
            [rec[col] for col in cols],
        )
    except sqlite3.IntegrityError:
        if not ex and _retry:
            return upsert_element(c, doc, aliases=aliases, commit=commit, _retry=False)
        raise
    register_aliases(c, eid, alias_list)
    if commit:
        c.commit()
    return eid


def _upsert_atoms_for_parent(
    c: sqlite3.Connection,
    parent_id: str,
    parent_meta: dict,
    atoms: list[dict],
    source_origin: str,
    enriched_by: str | None = None,
    enforce_limit: bool = False,
) -> list[str]:
    if enforce_limit and not (1 <= len(atoms) <= MAX_ATOMS_PER_ENTRY):
        raise ValueError(f"atoms count must be between 1 and {MAX_ATOMS_PER_ENTRY}, got {len(atoms)}")
    created: list[str] = []
    id_map: dict[str, str] = {}
    psuffix = _slug_key(parent_id.replace("design:", ""), 40)
    if psuffix == "item":
        psuffix = f"item-{hashlib.sha1(parent_id.encode('utf-8')).hexdigest()[:6]}"
    is_legacy = source_origin in ("library_json", "design_tokens")
    for idx, raw in enumerate(atoms):
        if not isinstance(raw, dict):
            raise ValueError(f"atom[{idx}] must be object")
        title = str(raw.get("title") or "").strip()
        if not title:
            raise ValueError(f"atom[{idx}] missing title")
        role = raw.get("atom_role")
        if enforce_limit and role not in dsyn.ATOM_ROLES:
            raise ValueError(f"atom[{idx}] invalid atom_role: {role!r}")
        if enforce_limit and not (str(raw.get("design_principle") or "").strip() or str(raw.get("summary") or "").strip()):
            raise ValueError(f"atom[{idx}] needs design_principle or summary")
        raw_aid = str(raw.get("id") or raw.get("element_id") or (f"{psuffix}-{idx + 1}" if is_legacy else f"{idx + 1}")).strip()
        bare = raw_aid.removeprefix("atom:").removeprefix("token:")
        bare_slug = _slug_key(bare, 90 if is_legacy else 48)
        if bare_slug == "item" and bare.lower() != "item":
            bare_slug = f"item-{hashlib.sha1(f'{parent_id}:{bare}:{title}'.encode('utf-8')).hexdigest()[:6]}"
        if is_legacy or bare_slug == psuffix or bare_slug.startswith(f"{psuffix}-"):
            slug_id = bare_slug[:90]
        else:
            slug_id = f"{psuffix}-{bare_slug}"[:90]
        aid = f"atom:{slug_id}"
        id_map[raw_aid] = aid
        id_map[bare] = aid
        st = raw.get("status") if raw.get("status") in dsyn.STATUS_VALUES else parent_meta.get("status", "recommended")
        if raw.get("favorite") is True and st == "recommended":
            st = "favorite"
        aliases = [aid, f"token:{bare}", f"token:{slug_id}", bare] if is_legacy else [aid, f"token:{slug_id}"]
        doc = {
            "element_id": aid,
            "canonical_key": f"atom:{slug_id}",
            "granularity": "atom",
            "parent_id": parent_id,
            "atom_role": role if role in dsyn.ATOM_ROLES else None,
            "source_origin": source_origin,
            "title": title,
            "brand": raw.get("source") or raw.get("brand") or parent_meta.get("brand"),
            "url": raw.get("url") or parent_meta.get("url"),
            "date": raw.get("added") or raw.get("date") or parent_meta.get("date"),
            "platform": raw.get("platform") or parent_meta.get("platform") or "web",
            "focus": raw.get("focus") or parent_meta.get("focus"),
            "category": raw.get("category") or raw.get("type"),
            "patterns": raw.get("patterns") or [],
            "use_cases": raw.get("use_cases") or [],
            "aesthetic": raw.get("aesthetic") or parent_meta.get("aesthetic") or [],
            "motion_level": raw.get("motion_level"),
            "surface_tone": raw.get("surface_tone"),
            "tags": raw.get("tags") or [],
            "summary": raw.get("summary") or raw.get("description") or "",
            "design_principle": raw.get("design_principle"),
            "retrieval_queries": raw.get("retrieval_queries") or [],
            "how": raw.get("how"),
            "fresh": raw.get("fresh"),
            "params": raw.get("params") or [],
            "adapt_notes": raw.get("adapt_notes"),
            "avoid_when": raw.get("avoid_when"),
            "css": raw.get("css"),
            "js": raw.get("js"),
            "code": raw.get("code"),
            "status": st,
            "explicit_fav": 1 if (raw.get("favorite") is True or st == "favorite" and parent_meta.get("explicit_fav")) else 0,
            "rating": raw.get("rating") if raw.get("rating") is not None else parent_meta.get("rating"),
            "avoid_reason": raw.get("avoid_reason"),
            "fav_at": parent_meta.get("fav_at"),
            "enriched_by": enriched_by,
        }
        if enriched_by in _VALID_ENRICH_BY:
            doc["enriched_at"] = _now()
        created.append(upsert_element(c, doc, aliases=aliases, commit=False))

    # 归一化写入同源 pairs_with
    for idx, raw in enumerate(atoms):
        aid = created[idx]
        explicit_pairs = [id_map.get(str(p).strip(), str(p).strip()) for p in _jload(raw.get("pairs_with"), [])]
        explicit_pairs = [p for p in explicit_pairs if p and p != aid]
        if not explicit_pairs and len(created) > 1:
            explicit_pairs = [other for other in created if other != aid][:3]
        c.execute("UPDATE design_elements SET pairs_with=? WHERE element_id=?", (json.dumps(explicit_pairs, ensure_ascii=False), aid))
    return created


def upsert_entry_from_feed(c: sqlite3.Connection, item: dict, commit: bool = False) -> list[str]:
    """将 feed_items(channel='design') 入库载荷同步写入 design_elements（含可选原子件）。"""
    iid = str(item.get("item_id") or "").strip()
    title = str(item.get("title") or "").strip()
    if not iid or not title:
        return []
    payload = _jload(item.get("payload"), {})
    date = item.get("date")
    url = item.get("url") or item.get("item_url")
    media: list[dict] = []
    if payload.get("video_src"):
        media.append({"kind": "video", "src": payload["video_src"], "poster": payload.get("poster")})
    elif payload.get("video_b64"):
        media.append({"kind": "video", "src": payload["video_b64"], "poster": payload.get("poster"), "encoded": "b64"})
    for img_k in ("preview_img", "poster", "thumb"):
        val = payload.get(img_k)
        if val and not str(val).startswith("data:") and not any(m.get("poster") == val or m.get("src") == val for m in media):
            media.append({"kind": "image", "src": val})
    if isinstance(payload.get("media"), list) and payload["media"]:
        media = _merge_media(media, payload["media"])

    block_key = iid.split(":", 2)[2] if iid.startswith("design:") and iid.count(":") >= 2 else None
    aliases = aliases_for_entry(date, title, block_key=block_key, item_id=iid)
    ckey = canonical_key_for_entry(date, title, url)
    tags = _jlist_unique([*_jload(item.get("tags"), []), *_jload(item.get("entities"), [])], limit=30)
    doc = {
        "element_id": iid,
        "canonical_key": ckey,
        "granularity": "entry",
        "source_origin": "feed_items",
        "title": title,
        "subtitle": item.get("subtitle") or payload.get("subtitle"),
        "brand": item.get("author") or brand_of(title),
        "url": url,
        "date": date,
        "platform": item.get("platform") or item.get("kind"),
        "focus": item.get("focus"),
        "category": item.get("category") or payload.get("category"),
        "patterns": item.get("patterns") or payload.get("patterns") or [],
        "use_cases": item.get("use_cases") or payload.get("use_cases") or [],
        "aesthetic": item.get("aesthetic") or payload.get("aesthetic") or [],
        "motion_level": item.get("motion_level") or payload.get("motion_level"),
        "surface_tone": item.get("surface_tone") or payload.get("surface_tone"),
        "tags": tags,
        "summary": item.get("summary") or item.get("summary_zh") or item.get("why") or "",
        "design_principle": item.get("design_principle") or payload.get("design_principle"),
        "retrieval_queries": item.get("retrieval_queries") or payload.get("retrieval_queries") or [],
        "how": payload.get("how"),
        "fresh": payload.get("fresh"),
        "params": payload.get("params") or [],
        "adapt_notes": item.get("adapt_notes") or payload.get("adapt_notes"),
        "avoid_when": item.get("avoid_when") or payload.get("avoid_when"),
        "css": payload.get("css"),
        "js": payload.get("js"),
        "code": payload.get("code"),
        "demo_html": payload.get("demo_html"),
        "knobs": payload.get("knobs") or [],
        "media": media,
    }
    explicit_by = str(item.get("enriched_by") or payload.get("enriched_by") or "").strip().lower()
    if explicit_by in _VALID_ENRICH_BY:
        doc["enriched_by"] = explicit_by
        doc["enriched_at"] = _now()
    elif any(doc[k] for k in ("patterns", "use_cases", "retrieval_queries", "adapt_notes")):
        cm = payload.get("craft_meta") if isinstance(payload.get("craft_meta"), dict) else {}
        cm_mode = str(cm.get("mode") or "")
        doc["enriched_by"] = "dual" if cm_mode.startswith("dual") else "muse"
        doc["enriched_at"] = _now()
    eid = upsert_element(c, doc, aliases=aliases, commit=False)
    touched = [eid]
    has_sig = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signals'").fetchone()
    if has_sig:
        for tid in sync_signal_state(c, eid, commit=False):
            if tid not in touched:
                touched.append(tid)
    atoms = item.get("atoms") or payload.get("atoms")
    if isinstance(atoms, list) and atoms:
        prow = dict(
            c.execute(
                "SELECT brand, url, date, platform, focus, aesthetic, status, explicit_fav, rating, fav_at, decomposed_by "
                "FROM design_elements WHERE element_id=?",
                (eid,),
            ).fetchone()
        )
        child_by = doc.get("enriched_by") if doc.get("enriched_by") in _VALID_ENRICH_BY else "muse"
        created = _upsert_atoms_for_parent(
            c, eid,
            {
                "brand": prow["brand"], "url": prow["url"], "date": prow["date"],
                "platform": prow["platform"], "focus": prow["focus"],
                "aesthetic": _jload(prow["aesthetic"], []),
                "status": prow["status"], "explicit_fav": prow["explicit_fav"],
                "rating": prow["rating"], "fav_at": prow["fav_at"],
            },
            atoms[:MAX_ATOMS_PER_ENTRY], source_origin="muse_atom", enriched_by=child_by, enforce_limit=False,
        )
        if not prow.get("decomposed_by") or _ENRICH_RANK.get(child_by, 0) >= _ENRICH_RANK.get(str(prow.get("decomposed_by") or "rule"), 0):
            c.execute("UPDATE design_elements SET decomposed_at=?, decomposed_by=? WHERE element_id=?", (_now(), child_by, eid))
        for cid in created:
            if cid not in touched:
                touched.append(cid)
    if commit:
        c.commit()
    return touched


def sync_signal_state(c: sqlite3.Connection, item_id: str, commit: bool = False) -> list[str]:
    """按 signals 表时间顺序重放某条设计元素的当前状态（支持跨别名归并与 4★→3★ 退出收藏）。"""
    eid = resolve_element_id(c, item_id)
    if not eid:
        return []
    cur = c.execute("SELECT * FROM design_elements WHERE element_id=?", (eid,)).fetchone()
    if not cur:
        return []
    aliases = [r["alias_id"] for r in c.execute("SELECT alias_id FROM design_element_aliases WHERE element_id=?", (eid,)).fetchall()]
    all_ids = list(dict.fromkeys([eid, *aliases]))
    ph = ",".join("?" for _ in all_ids)
    rows = c.execute(
        f"SELECT action, value, meta, coalesce(occurred_at, ts) AS occ FROM signals "
        f"WHERE source_type='design' AND item_id IN ({ph}) AND coalesce(json_extract(meta,'$.test'),0)=0 "
        f"ORDER BY occ, id",
        all_ids,
    ).fetchall()
    if not rows:
        return []

    explicit_fav = False
    implicit_fav = False
    vote: str | None = None
    rating: float | None = None
    prev_rate_pol: str | None = None
    fav_at: str | None = None
    vote_reasons: list[str] = []
    rate_reasons: list[str] = []
    comment: str | None = cur["user_comment"]

    for r in rows:
        act = r["action"]
        meta = _jload(r["meta"], {})
        rs = [str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()]
        if act == "fav":
            explicit_fav = True
            fav_at = r["occ"]
        elif act == "unfav":
            explicit_fav = False
            implicit_fav = False
            fav_at = None
        elif act == "rate" and r["value"] is not None:
            rating = float(r["value"])
            new_pol = "neg" if rating <= 2 else ("pos" if rating >= 4 else "neu")
            if prev_rate_pol and prev_rate_pol != new_pol:
                rate_reasons = []
            prev_rate_pol = new_pol
            if rating >= 4:
                implicit_fav = True
                fav_at = fav_at or r["occ"]
            else:
                # 4★ 改评 3★ 且未显式收藏时，退出隐式收藏
                implicit_fav = False
            if "reasons" in meta:
                rate_reasons = rs
        elif act == "unvote":
            t_all = meta.get("target") == "all"
            if t_all or meta.get("target") == "rate" or not vote:
                rating = None
                prev_rate_pol = None
                implicit_fav = False
                rate_reasons = []
            if t_all or meta.get("target") != "rate":
                vote = None
                vote_reasons = []
        elif act == "like":
            if vote and vote != "like":
                vote_reasons = []
            vote = "like"
            if "reasons" in meta:
                vote_reasons = rs
        elif act == "dislike":
            if vote and vote != "dislike":
                vote_reasons = []
            vote = "dislike"
            if "reasons" in meta:
                vote_reasons = rs
        elif act == "comment" and meta.get("note"):
            comment = str(meta["note"]).strip()

    reasons = list(vote_reasons) if vote is not None else (list(rate_reasons) if rating is not None else list(vote_reasons))
    only_poor_repro = bool(vote == "dislike" and vote_reasons and set(vote_reasons) == {"poor_repro"})
    if explicit_fav or implicit_fav:
        status = "favorite"
    elif rating is not None and rating <= 2:
        status = "avoid"
    elif only_poor_repro:
        status = "archived"
    elif vote == "dislike":
        status = "avoid"
    else:
        status = "recommended"

    avoid_reasons = rate_reasons or (vote_reasons if vote == "dislike" else []) if (rating is not None and rating <= 2) else (vote_reasons if vote == "dislike" else [])
    if status == "archived" and only_poor_repro:
        avoid_reason = "poor_repro:复刻失真"
    elif status == "avoid":
        avoid_reason = "、".join(avoid_reasons) if avoid_reasons else cur["avoid_reason"]
    elif cur["source_origin"] == "design_tokens":
        avoid_reason = cur["avoid_reason"]
    else:
        avoid_reason = None

    rec_copy = dict(cur)
    rec_copy.update(user_comment=comment, avoid_reason=avoid_reason)
    body_text, aesthetic_brand, search_cjk, search_syns, code_hints = _build_derived_columns(rec_copy)
    c.execute(
        """UPDATE design_elements SET
          status=?, explicit_fav=?, rating=?, user_reasons=?, user_comment=?, avoid_reason=?, fav_at=?,
          body_text=?, aesthetic_brand=?, search_cjk=?, search_synonyms=?, code_hints=?, updated_at=?
        WHERE element_id=?""",
        (
            status, 1 if explicit_fav else 0, rating, json.dumps(reasons, ensure_ascii=False),
            comment, avoid_reason, fav_at, body_text, aesthetic_brand, search_cjk, search_syns,
            code_hints, _now(), eid,
        ),
    )
    touched = [eid]
    if cur["granularity"] == "entry":
        children = c.execute("SELECT element_id, status, source_origin, avoid_reason FROM design_elements WHERE parent_id=?", (eid,)).fetchall()
        exp_int = 1 if explicit_fav else 0
        now_ts = _now()
        for ch in children:
            # 保留手工归档的原子件；仅因父级 poor_repro 连带归档的原子件允许随父级恢复
            if ch["status"] == "archived" and ch["avoid_reason"] != "poor_repro:parent":
                continue
            # design-tokens.json 中单独标为 avoid 的原子件不因同品牌高分被强行洗白
            if ch["source_origin"] == "design_tokens" and ch["status"] == "avoid" and status != "avoid":
                continue
            if status == "archived" and only_poor_repro:
                ch_avoid = "poor_repro:parent"
            elif ch["avoid_reason"] == "poor_repro:parent":
                ch_avoid = None
            else:
                ch_avoid = ch["avoid_reason"]
            c.execute(
                "UPDATE design_elements SET status=?, explicit_fav=?, rating=?, avoid_reason=?, fav_at=?, updated_at=? WHERE element_id=?",
                (status, exp_int, rating, ch_avoid, fav_at, now_ts, ch["element_id"]),
            )
            touched.append(ch["element_id"])
    if commit:
        c.commit()
    return touched


def parse_design_html(html_text: str, date: str) -> list[dict]:
    """解析各代 design/YYYY-MM-DD.html 中的 <article class="block design"> 卡片。"""
    out: list[dict] = []
    for m in re.finditer(r'(<article\b[^>]*class="[^"]*\bblock\b[^"]*"[^>]*>)([\s\S]*?)</article>', html_text or "", re.I):
        open_tag, inner = m.group(1), m.group(2)

        def attr(name: str) -> str:
            am = re.search(rf'\b{name}="([^"]*)"', open_tag, re.I)
            return _html.unescape(am.group(1)).strip() if am else ""

        site = attr("data-site")
        if not site:
            hm = re.search(r"<h2[^>]*>([\s\S]*?)</h2>", inner, re.I)
            site = _strip_tags(hm.group(1)) if hm else ""
        if not site or site == "test":
            continue
        url = attr("data-url")
        sig_id = attr("data-sig-id")
        art_id = attr("id")
        block_key = art_id[2:] if art_id.startswith("b-") else (art_id or "")
        kind_attr = attr("data-kind")
        if not kind_attr:
            km = re.search(r'<span class="kind[^"]*">([\s\S]*?)</span>', inner, re.I)
            kind_attr = _strip_tags(km.group(1)) if km else ""
        focus_attr = attr("data-focus")
        if not focus_attr:
            fm = re.search(r'<span class="focus[^"]*">([\s\S]*?)</span>', inner, re.I)
            focus_attr = _strip_tags(fm.group(1)) if fm else ""

        sub_m = re.search(r'<span class="sub">([\s\S]*?)</span>', inner, re.I)
        subtitle = _strip_tags(sub_m.group(1)) if sub_m else ""
        why_m = re.search(r'<p class="why">([\s\S]*?)</p>', inner, re.I)
        why = _strip_tags(why_m.group(1)) if why_m else ""
        tags = [_strip_tags(t) for t in re.findall(r'<span class="tag">([\s\S]*?)</span>', inner, re.I)]
        if attr("data-tags"):
            tags.extend(x.strip() for x in re.split(r"[,，]+", attr("data-tags")) if x.strip())

        how = fresh = ""
        hf_m = re.search(r'<dl class="hf">([\s\S]*?)</dl>', inner, re.I)
        if hf_m:
            pairs = re.findall(r"<dt[^>]*>([\s\S]*?)</dt>\s*<dd[^>]*>([\s\S]*?)</dd>", hf_m.group(1), re.I)
            for dt_s, dd_s in pairs:
                lab = _strip_tags(dt_s)
                if "操作" in lab:
                    how = _strip_tags(dd_s)
                elif "新鲜" in lab:
                    fresh = _strip_tags(dd_s)

        params: list[str] = []
        pm = re.search(r'<ul class="params">([\s\S]*?)</ul>', inner, re.I)
        if pm:
            params = [_strip_tags(li) for li in re.findall(r"<li[^>]*>([\s\S]*?)</li>", pm.group(1), re.I)]

        code = ""
        cm = re.search(r'<textarea\b[^>]*class="[^"]*\bcode\b[^"]*"[^>]*>([\s\S]*?)</textarea>', inner, re.I)
        if cm:
            code = _html.unescape(cm.group(1)).strip()

        knobs: list[dict] = []
        knm = re.search(r'<div class="knobs"[^>]*>([\s\S]*?)</div>', inner, re.I)
        if knm:
            for lm in re.finditer(r"<label[^>]*>([\s\S]*?)</label>", knm.group(1), re.I):
                lb = lm.group(1)
                var_m = re.search(r'data-var="([^"]+)"', lb)
                if not var_m:
                    continue
                lbl_m = re.search(r"<strong>([\s\S]*?)</strong>", lb)
                val_m = re.search(r'value="([^"]*)"', lb)
                unit_m = re.search(r'data-unit="([^"]*)"', lb)
                knobs.append({
                    "var": var_m.group(1),
                    "label": _strip_tags(lbl_m.group(1)) if lbl_m else var_m.group(1),
                    "value": val_m.group(1) if val_m else "",
                    "unit": unit_m.group(1) if unit_m else "",
                })

        demo_html = ""
        dm = re.search(r'<div class="demo\b[^"]*">([\s\S]*?)</div>\s*<div class="bb">', inner, re.I)
        if dm:
            demo_raw = dm.group(1).strip()
            # 历史 App 卡片常内联超大 base64 图片，不把 data URI 复制进 demo_html 列
            if "data:image/" not in demo_raw and "data:video/" not in demo_raw and dsyn.normalize_platform(kind_attr, url, tags) != "ios":
                demo_html = demo_raw

        media: list[dict] = []
        for attr_name, encoded in (("data-src", None), ("data-b64", "b64")):
            for rel in dict.fromkeys(re.findall(rf'{attr_name}="([^"]+)"', inner)):
                if rel.startswith(("data:", "blob:")):
                    continue
                src_path = rel if rel.startswith(("http://", "https://", "/")) else "/design/" + rel.lstrip("/")
                entry_m: dict = {"kind": "video", "src": src_path}
                if encoded:
                    entry_m["encoded"] = encoded
                media.append(entry_m)
        for rel in dict.fromkeys(re.findall(r'(?:src|poster)="(assets/[^"]+\.(?:mp4|webm|png|jpe?g|webp|gif))"', inner, re.I)):
            kind_m = "video" if rel.lower().endswith((".mp4", ".webm")) else "image"
            media.append({"kind": kind_m, "src": "/design/" + rel.lstrip("/")})
        if not media and re.search(r'data:(?:image|video)/[a-z0-9+]+;base64,[A-Za-z0-9+/=]{2000,}', inner, re.I):
            media.append({"kind": "image", "inline": True, "page": f"/design/{date}.html"})

        out.append({
            "date": date, "site": site, "url": url, "sig_id": sig_id, "block_key": block_key,
            "kind": kind_attr, "focus": focus_attr, "subtitle": subtitle, "why": why,
            "tags": _jlist_unique(tags), "how": how, "fresh": fresh, "params": params,
            "code": code, "knobs": knobs, "demo_html": demo_html, "media": media,
        })
    return out


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _iter_design_pages(site_dir: str | None, git_ref: str | None, repo_dir: str | None = None):
    seen_dates: set[str] = set()
    ddir = os.path.join(site_dir, "design") if site_dir else ""
    if ddir and os.path.isdir(ddir):
        for fn in sorted(os.listdir(ddir)):
            m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.html", fn)
            if not m:
                continue
            dt = m.group(1)
            seen_dates.add(dt)
            with open(os.path.join(ddir, fn), encoding="utf-8", errors="ignore") as f:
                yield dt, f.read()
    if git_ref:
        cwd = repo_dir or os.getcwd()
        res = subprocess.run(["git", "ls-tree", "--name-only", git_ref, "design/"], cwd=cwd, capture_output=True, text=True)
        if res.returncode == 0:
            for line in sorted(res.stdout.splitlines()):
                fn = os.path.basename(line.strip())
                m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.html", fn)
                if not m or m.group(1) in seen_dates:
                    continue
                show = subprocess.run(["git", "show", f"{git_ref}:design/{fn}"], cwd=cwd, capture_output=True)
                if show.returncode == 0:
                    yield m.group(1), show.stdout.decode("utf-8", errors="ignore")


def backfill(
    c: sqlite3.Connection,
    data_dir: str | None = None,
    site_dir: str | None = None,
    fav_dir: str | None = None,
    git_ref: str | None = None,
    repo_dir: str | None = None,
    with_embed: bool = False,
    commit: bool = True,
) -> dict:
    """6 源幂等回填：gh_pages -> library.json -> design-tokens.json -> feed_items -> feedback/favorites -> signals。"""
    ensure_schema(c, commit=False)
    stats = {"pages": 0, "html_entries": 0, "library_entries": 0, "tokens": 0, "feed_entries": 0, "feedback_rows": 0, "fav_dirs": 0, "signals_synced": 0}

    # 1) 静态归档 HTML（先建完整的 entry 骨架与 block_key / py / js 别名）
    for dt, text in _iter_design_pages(site_dir, git_ref, repo_dir=repo_dir):
        stats["pages"] += 1
        for blk in parse_design_html(text, dt):
            bk = blk["block_key"]
            eid = blk["sig_id"] or (f"design:{dt}:{bk}" if bk else py_design_item_id(dt, blk["site"]))
            aliases = aliases_for_entry(dt, blk["site"], block_key=bk, item_id=eid)
            ckey = canonical_key_for_entry(dt, blk["site"], blk["url"])
            upsert_element(c, {
                "element_id": eid, "canonical_key": ckey, "granularity": "entry", "source_origin": "gh_pages",
                "title": blk["site"], "subtitle": blk["subtitle"], "brand": brand_of(blk["site"]),
                "url": blk["url"], "date": dt, "platform": blk["kind"], "focus": blk["focus"],
                "tags": blk["tags"], "summary": blk["why"] or blk["subtitle"],
                "how": blk["how"], "fresh": blk["fresh"], "params": blk["params"],
                "code": blk["code"], "knobs": blk["knobs"], "demo_html": blk["demo_html"],
                "media": blk["media"],
            }, aliases=aliases, commit=False)
            stats["html_entries"] += 1

    # 2) library.json（含手工录屏条目 lib-* 与嵌套 tokens[]）
    if data_dir:
        lib_rows = _read_json(os.path.join(data_dir, "library.json"), [])
        for r in lib_rows if isinstance(lib_rows, list) else []:
            site = str(r.get("site") or "").strip()
            if not site or site == "test":
                continue
            dt = r.get("date")
            sh = r.get("slug")
            eid = f"design:{sh}" if (sh and str(sh).startswith("lib-")) else (py_design_item_id(dt, site) if dt else f"design:{_slug_key(site)}")
            aliases = aliases_for_entry(dt, site, item_id=eid, slug_hint=sh)
            ckey = canonical_key_for_entry(dt, site, r.get("url"), slug_hint=sh)
            qual = r.get("fav") is True or (r.get("rating") or 0) >= 4
            status = "favorite" if qual else ("avoid" if (r.get("rating") is not None and r["rating"] <= 2) else "recommended")
            peid = upsert_element(c, {
                "element_id": eid, "canonical_key": ckey, "granularity": "entry", "source_origin": "library_json",
                "title": site, "brand": brand_of(site), "url": r.get("url"), "date": dt,
                "platform": r.get("kind"), "focus": r.get("focus"),
                "tags": ["library"] if r.get("library") else [],
                "summary": r.get("notes") or "", "status": status,
                "explicit_fav": 1 if r.get("fav") is True else 0, "rating": r.get("rating"),
                "fav_at": r.get("ts") if status == "favorite" else None,
            }, aliases=aliases, commit=False)
            stats["library_entries"] += 1
            if r.get("tokens"):
                _upsert_atoms_for_parent(
                    c, peid,
                    {"brand": brand_of(site), "url": r.get("url"), "date": dt, "platform": dsyn.normalize_platform(r.get("kind"), r.get("url")), "status": status, "explicit_fav": 1 if r.get("fav") is True else 0, "rating": r.get("rating"), "fav_at": r.get("ts")},
                    r["tokens"], source_origin="library_json", enforce_limit=False,
                )

        # 3) design-tokens.json（原子 CSS/JS 片段，映射为 atom 并尝试挂接同品牌/同 URL 父 entry）
        tok_doc = _read_json(os.path.join(data_dir, "design-tokens.json"), {})
        for t in (tok_doc.get("tokens") or []) if isinstance(tok_doc, dict) else []:
            tid = str(t.get("id") or "").strip()
            title = str(t.get("title") or "").strip()
            if not tid or not title:
                continue
            slug_id = _slug_key(tid, 90)
            aid = f"atom:{slug_id}"
            src_brand = str(t.get("source") or "").strip()
            turl = str(t.get("url") or "").strip()
            unorm = normalize_url(turl)
            parent_row = None
            if unorm and unorm not in _GENERIC_URLS:
                parent_row = c.execute(
                    "SELECT element_id FROM design_elements WHERE granularity='entry' AND url_norm=? ORDER BY rating DESC NULLS LAST, date ASC LIMIT 1",
                    (unorm,),
                ).fetchone()
            if not parent_row and src_brand:
                parent_row = c.execute(
                    "SELECT element_id FROM design_elements WHERE granularity='entry' AND lower(brand)=lower(?) ORDER BY rating DESC NULLS LAST, date ASC LIMIT 1",
                    (src_brand,),
                ).fetchone()
            st = t.get("status") if t.get("status") in dsyn.STATUS_VALUES else ("favorite" if t.get("favorite") else "recommended")
            upsert_element(c, {
                "element_id": aid, "canonical_key": f"atom:{slug_id}", "granularity": "atom",
                "parent_id": parent_row["element_id"] if parent_row else None,
                "source_origin": "design_tokens", "title": title, "brand": src_brand or None,
                "url": turl or None, "date": t.get("added"), "category": t.get("type"),
                "platform": dsyn.normalize_platform(None, turl, t.get("tags")),
                "tags": t.get("tags") or [], "summary": t.get("description") or "",
                "css": t.get("css"), "js": t.get("js"), "status": st,
                "explicit_fav": 1 if (t.get("favorite") is True or st == "favorite") else 0,
                "rating": t.get("rating"), "avoid_reason": t.get("avoid_reason"),
                "user_comment": t.get("feedback"),
            }, aliases=[aid, f"token:{tid}", f"token:{slug_id}", tid], commit=False)
            stats["tokens"] += 1

    # 4) feed_items (channel='design')
    has_fi = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feed_items'").fetchone()
    if has_fi:
        for fr in c.execute("SELECT * FROM feed_items WHERE channel='design' AND status='active' ORDER BY date, item_id").fetchall():
            upsert_entry_from_feed(c, dict(fr), commit=False)
            stats["feed_entries"] += 1

    # 5) feedback.json 与 favorites/<slug>/meta.json
    fb_decided: set[str] = set()
    if data_dir:
        fb = _read_json(os.path.join(data_dir, "feedback.json"), {})
        for r in (fb.values() if isinstance(fb, dict) else []):
            site = str(r.get("site") or "").strip()
            dt = str(r.get("date") or "").strip()
            if not site or not dt or site == "test" or r.get("test"):
                continue
            eid = py_design_item_id(dt, site)
            aliases = aliases_for_entry(dt, site, item_id=eid, slug_hint=r.get("slug"))
            ckey = canonical_key_for_entry(dt, site, r.get("url"))
            ex = _find_existing(c, eid, ckey, aliases, date=dt, title=site)
            if ex and ex.get("source_origin") == "manual":
                continue
            rating = r.get("rating")
            fav = r.get("fav") is True
            status = "favorite" if (fav or (rating is not None and rating >= 4)) else ("avoid" if (rating is not None and rating <= 2) else "recommended")
            fav_ts = r.get("ts") if status == "favorite" else None
            peid = upsert_element(c, {
                "element_id": eid, "canonical_key": ckey, "granularity": "entry", "source_origin": "feedback_json",
                "title": site, "brand": brand_of(site), "url": r.get("url"), "date": dt,
                "platform": r.get("kind"), "focus": r.get("focus"), "summary": r.get("notes") or "",
                "status": status, "explicit_fav": 1 if fav else 0, "rating": rating,
                "user_reasons": r.get("reasons") or [], "fav_at": fav_ts,
            }, aliases=aliases, commit=False)
            if peid:
                fb_decided.add(peid)
                c.execute(
                    "UPDATE design_elements SET status=?, explicit_fav=?, rating=?, fav_at=? WHERE element_id=? AND source_origin != 'manual'",
                    (status, 1 if fav else 0, rating, fav_ts if status != "favorite" else (fav_ts or (ex["fav_at"] if ex else None)), peid),
                )
            stats["feedback_rows"] += 1

    if fav_dir and os.path.isdir(fav_dir):
        for sl in sorted(os.listdir(fav_dir)):
            meta = _read_json(os.path.join(fav_dir, sl, "meta.json"), None)
            if not isinstance(meta, dict):
                continue
            site = str(meta.get("site") or sl).strip()
            dt = meta.get("date")
            media = []
            for fn in meta.get("media") or []:
                low = str(fn).lower()
                mk = "video" if low.endswith((".mp4", ".webm", ".mov")) else "image"
                media.append({"kind": mk, "fav_file": f"{sl}/{fn}", "src": f"/favorites/{sl}/{fn}"})
            eid = f"design:{sl}" if (sl.startswith("lib-") or not dt) else py_design_item_id(dt, site)
            aliases = aliases_for_entry(dt, site, item_id=eid, slug_hint=sl)
            ckey = canonical_key_for_entry(dt, site, meta.get("url"), slug_hint=sl)
            ex = _find_existing(c, eid, ckey, aliases, date=dt, title=site)
            if ex and ex.get("source_origin") == "manual":
                continue
            fav_doc: dict = {
                "element_id": eid, "canonical_key": ckey, "granularity": "entry", "source_origin": "favorites_meta",
                "title": site, "brand": brand_of(site), "url": meta.get("url"), "date": dt,
                "summary": meta.get("notes") or "", "media": media,
            }
            # 历史 favorites/<slug> 降星后不会删目录，避免重跑 backfill 时复活 feedback.json 已降级条目
            if not (ex and (ex["element_id"] in fb_decided or ex.get("source_origin") == "feedback_json") and ex.get("status") in ("avoid", "recommended")):
                fav_doc["status"] = "favorite"
            upsert_element(c, fav_doc, aliases=aliases, commit=False)
            stats["fav_dirs"] += 1

    # 6) signals 表实时状态覆盖（唯一权威用户反馈流水）
    has_sig = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signals'").fetchone()
    if has_sig:
        sig_eids: set[str] = set()
        for sr in c.execute("SELECT DISTINCT item_id FROM signals WHERE source_type='design' AND item_id IS NOT NULL").fetchall():
            resolved = resolve_element_id(c, sr["item_id"])
            if resolved:
                sig_eids.add(resolved)
        for eid in sorted(sig_eids):
            if sync_signal_state(c, eid, commit=False):
                stats["signals_synced"] += 1

    if commit:
        c.commit()
    if with_embed:
        stats["embeddings"] = demb.sync_embeddings(c)
    return stats


def _summary_row(r: dict, sibling_count: int = 0, parent_title: str | None = None, match_why: list[str] | None = None, score: float | None = None, warning: str | None = None) -> dict:
    item = {
        "element_id": r["element_id"],
        "granularity": r["granularity"],
        "parent_id": r["parent_id"],
        "parent_title": parent_title,
        "atom_role": r["atom_role"],
        "pairs_with": _jload(r["pairs_with"], []),
        "sibling_count": sibling_count,
        "title": r["title"],
        "brand": r["brand"] or "",
        "platform": r["platform"],
        "focus": r["focus"],
        "category": r["category"],
        "patterns": _jload(r["patterns"], []),
        "use_cases": _jload(r["use_cases"], []),
        "aesthetic": _jload(r["aesthetic"], []),
        "motion_level": r["motion_level"],
        "surface_tone": r["surface_tone"],
        "summary": (r["summary"] or "")[:240],
        "design_principle": r["design_principle"],
        "status": r["status"],
        "explicit_fav": bool(r["explicit_fav"]),
        "rating": r["rating"],
        "user_reasons": _jload(r["user_reasons"], []),
        "date": r["date"],
        "url": r["url"] or "",
        "has_code": bool(r["has_code"]),
        "has_media": bool(r["has_media"]),
    }
    if r["avoid_reason"]:
        item["avoid_reason"] = r["avoid_reason"]
    if match_why is not None:
        item["match_why"] = match_why
    if score is not None:
        item["score"] = round(float(score), 4)
    if warning:
        item["vibe_risk_warning"] = warning
    return item


def _fts_match_expr(text: str) -> str:
    raw = (text or "").replace("\x00", " ").strip()
    if not raw:
        return ""
    en = dsyn.tokenize_english(raw, max_tokens=20)
    cjk = dsyn.cjk_bigrams(raw, max_tokens=24)
    syns = dsyn.expand_synonyms(raw, max_terms=20)
    syn_cjk = dsyn.cjk_bigrams(" ".join(syns), max_tokens=24)
    terms = list(dict.fromkeys([*en, *cjk, *syns, *syn_cjk]))[:48]
    if not terms:
        return ""
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms if t.strip())


def _lexical_rank(c: sqlite3.Connection, text: str, candidate_set: set[str], limit: int = 60) -> list[tuple[str, float]]:
    expr = _fts_match_expr(text)
    if not expr or not candidate_set:
        return []
    rows = c.execute(
        "SELECT d.element_id, bm25(design_elements_fts, 6.0, 5.0, 4.5, 3.5, 3.0, 2.0, 2.0, 1.2, 0.8) AS bscore "
        "FROM design_elements_fts JOIN design_elements d ON d.rowid = design_elements_fts.rowid "
        "WHERE design_elements_fts MATCH ? ORDER BY bscore ASC LIMIT ?",
        (expr, max(limit * 3, 120)),
    ).fetchall()
    out: list[tuple[str, float]] = []
    for r in rows:
        eid = r["element_id"]
        if eid in candidate_set:
            # bm25 越小（越负）越相关，转为正向分
            out.append((eid, -float(r["bscore"])))
            if len(out) >= limit:
                break
    return out


def _pref_score(r: dict, want_category: str | None = None, want_focus: str | None = None) -> float:
    s = 0.25 if r["status"] == "favorite" else 0.0
    if r["explicit_fav"]:
        s += 0.25
    rating = r.get("rating")
    if rating is not None:
        s += max(0.0, min(0.35, (float(rating) - 2.5) * 0.14))
    reasons = set(_jload(r.get("user_reasons"), []))
    if want_category == "motion" and "great_motion" in reasons:
        s += 0.12
    elif want_category == "card" and "great_card" in reasons:
        s += 0.12
    elif want_focus == "interaction" and "great_ux" in reasons:
        s += 0.10
    elif want_focus == "ui" and "great_ui" in reasons:
        s += 0.10
    dt = r.get("date")
    if dt and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(dt)):
        try:
            age_days = max(0.0, (datetime.date.today() - datetime.date.fromisoformat(str(dt))).days)
            s += 0.08 * (0.5 ** (age_days / 365.0))
        except ValueError:
            pass
    return min(1.0, s)


def _facet_score(r: dict, platform: str | None, category: str | None, atom_role: str | None, pattern: str | None, focus: str | None, motion_level: str | None, surface_tone: str | None) -> float:
    checks = 0
    hits = 0.0
    if platform:
        checks += 1
        if r["platform"] == platform:
            hits += 1.0
        elif r["platform"] == "cross" or (platform in ("web", "macos") and r["platform"] in ("web", "macos")):
            hits += 0.55
    for field, want in (("category", category), ("atom_role", atom_role), ("focus", focus), ("motion_level", motion_level), ("surface_tone", surface_tone)):
        if want:
            checks += 1
            rv = r.get(field)
            if rv == want:
                hits += 1.0
            elif field == "focus" and rv == "both":
                hits += 0.75
            elif field == "surface_tone" and rv in ("any", "dual"):
                hits += 0.7
    if pattern:
        checks += 1
        pats = {p.lower() for p in _jload(r.get("patterns"), [])}
        if pattern.lower() in pats:
            hits += 1.0
    return (hits / checks) if checks else 0.5


def _asset_score(r: dict, platform: str | None) -> float:
    if platform == "ios" or r.get("atom_role") == "choreography":
        return 0.85 if (r["has_code"] or r["has_media"] or r.get("design_principle")) else 0.5
    if r["has_code"]:
        return 1.0 if r["granularity"] == "atom" else 0.9
    if r["has_media"]:
        return 0.55
    return 0.4


def _avoid_matches(
    c: sqlite3.Connection,
    lex_text: str,
    queries_by_slot: dict[str, str],
    platform: str | None,
    embed_cfg: dict,
    precomputed_qvecs: dict[tuple[str, str], tuple[float, ...]] | None = None,
    transport=None,
    limit: int = 3,
) -> list[dict]:
    sql = "SELECT * FROM design_elements WHERE status='avoid'"
    args: list = []
    if platform and platform in dsyn.PLATFORMS:
        sql += " AND platform IN (?, 'cross')"
        args.append(platform)
    rows = {r["element_id"]: dict(r) for r in c.execute(sql, args).fetchall()}
    out: list[dict] = []
    if rows:
        rank_lists: list[list[str]] = []
        if lex_text:
            lex = _lexical_rank(c, lex_text, set(rows.keys()), limit=limit * 3)
            if lex:
                rank_lists.append([eid for eid, _ in lex])
        neg_q = {s: queries_by_slot[s] for s in ("intent", "mechanism") if queries_by_slot.get(s)}
        if neg_q and embed_cfg.get("enabled"):
            vres = demb.multi_aspect_search(c, neg_q, {"intent": 0.6, "mechanism": 0.4}, list(rows.keys()), cfg=embed_cfg, precomputed_qvecs=precomputed_qvecs, transport=transport, top_k=limit * 3)
            if vres and vres[0]:
                rank_lists.append([eid for eid, sim in vres[0] if sim > 0.25])
        fused = demb.rrf_fuse(rank_lists) if rank_lists else {}
        chosen_ids = [eid for eid, _ in sorted(fused.items(), key=lambda kv: -kv[1])[:limit]]
        for eid in chosen_ids:
            r = rows[eid]
            out.append({
                "element_id": eid,
                "title": r["title"],
                "brand": r["brand"] or "",
                "platform": r["platform"],
                "category": r["category"],
                "rating": r["rating"],
                "avoid_reason": r["avoid_reason"] or "、".join(_jload(r["user_reasons"], [])) or "历史低分回避",
                "url": r["url"] or "",
            })
    if len(out) < limit and lex_text:
        has_mem = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'").fetchone()
        if has_mem:
            low_terms = set(dsyn.tokenize_english(lex_text)) | set(dsyn.cjk_bigrams(lex_text))
            for mr in c.execute(
                "SELECT id, text, key FROM memories WHERE polarity='avoid' AND status='active' AND invalid_at IS NULL "
                "AND (scope IN ('design','element') OR (scope='item' AND (coalesce(key,'') LIKE 'note:design:%' OR coalesce(key,'') LIKE 'design:%'))) "
                "ORDER BY source='manual' DESC, id DESC LIMIT 30"
            ).fetchall():
                mt = str(mr["text"] or "")
                if any(t in mt.lower() for t in low_terms):
                    out.append({"memory_id": mr["id"], "title": mr["key"] or f"memory#{mr['id']}", "avoid_reason": mt})
                    if len(out) >= limit:
                        break
    return out


def _parent_metadata(c: sqlite3.Connection, rows: list[dict]) -> tuple[dict[str, str], dict[str, int]]:
    pids = list({r["parent_id"] for r in rows if r.get("parent_id")})
    eids = list({r["element_id"] for r in rows})
    all_p = list(dict.fromkeys([*pids, *eids]))
    titles: dict[str, str] = {}
    counts: dict[str, int] = {}
    if pids:
        ph = ",".join("?" for _ in pids)
        for r in c.execute(f"SELECT element_id, title FROM design_elements WHERE element_id IN ({ph})", pids).fetchall():
            titles[r["element_id"]] = r["title"]
    if all_p:
        ph = ",".join("?" for _ in all_p)
        for r in c.execute(f"SELECT parent_id, count(*) AS cnt FROM design_elements WHERE parent_id IN ({ph}) GROUP BY parent_id", all_p).fetchall():
            counts[r["parent_id"]] = int(r["cnt"])
    return titles, counts


def catalog(c: sqlite3.Connection, platform: str | None = None, embed_cfg: dict | None = None) -> dict:
    """返回紧凑的总览地图与用户设计味觉红线。"""
    ensure_schema(c, commit=False)
    where = "WHERE status='favorite'"
    args: list = []
    plat = dsyn.normalize_platform(platform) if platform else None
    if plat:
        where += " AND platform IN (?, 'cross')"
        args.append(plat)

    def _group(col: str) -> dict[str, int]:
        return {
            str(r[0]): int(r[1])
            for r in c.execute(f"SELECT coalesce({col},'none'), count(*) FROM design_elements {where} GROUP BY 1 ORDER BY 2 DESC", args)
        }

    total_by_status = {str(r[0]): int(r[1]) for r in c.execute("SELECT status, count(*) FROM design_elements GROUP BY 1")}
    pat_counts: dict[str, int] = {}
    tag_counts: dict[str, int] = {}
    for r in c.execute(f"SELECT patterns, tags FROM design_elements {where}", args):
        for p in _jload(r["patterns"], []):
            pat_counts[p] = pat_counts.get(p, 0) + 1
        for t in _jload(r["tags"], []):
            if not str(t).startswith(("format:", "elem:", "src:")):
                tag_counts[str(t)] = tag_counts.get(str(t), 0) + 1

    avoid_samples = [
        {"element_id": r["element_id"], "title": r["title"], "avoid_reason": r["avoid_reason"] or "低分回避"}
        for r in c.execute("SELECT element_id, title, avoid_reason FROM design_elements WHERE status='avoid' ORDER BY updated_at DESC LIMIT 8")
    ]
    manual_avoid: list[str] = []
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'").fetchone():
        manual_avoid = [
            r["text"]
            for r in c.execute(
                "SELECT text FROM memories WHERE source='manual' AND polarity='avoid' AND status='active' "
                "AND invalid_at IS NULL "
                "AND (scope IN ('design','element') OR (scope='item' AND (coalesce(key,'') LIKE 'note:design:%' OR coalesce(key,'') LIKE 'design:%'))) "
                "ORDER BY id DESC LIMIT 10"
            )
        ]

    cf = embed_cfg if embed_cfg is not None else demb.embed_config()
    emb_info: dict = {"enabled": bool(cf.get("enabled")), "model": cf.get("model") or None, "dim": cf.get("dim") or None, "vectors": 0, "covered_elements": 0}
    if cf.get("enabled"):
        er = c.execute(
            "SELECT count(*) AS n, count(DISTINCT element_id) AS e FROM design_element_embeddings WHERE model=?" + (" AND dim=?" if cf.get("dim") else ""),
            ([cf["model"], cf["dim"]] if cf.get("dim") else [cf["model"]]),
        ).fetchone()
        emb_info["vectors"] = int(er["n"])
        emb_info["covered_elements"] = int(er["e"])

    by_gran = _group("granularity")
    all_by_platform = {
        str(r[0]): int(r[1])
        for r in c.execute("SELECT coalesce(platform,'none'), count(*) FROM design_elements WHERE status='favorite' GROUP BY 1 ORDER BY 2 DESC")
    }
    return {
        "platform_filter": plat,
        "counts_by_status": total_by_status,
        "favorites": {
            "total": sum(by_gran.values()),
            "by_granularity": by_gran,
            "by_platform": all_by_platform,
            "by_category": _group("category"),
            "by_atom_role": {k: v for k, v in _group("atom_role").items() if k != "none"},
            "by_focus": _group("focus"),
            "by_motion_level": _group("motion_level"),
            "by_surface_tone": _group("surface_tone"),
            "top_patterns": sorted(pat_counts.items(), key=lambda kv: -kv[1])[:25],
            "top_tags": sorted(tag_counts.items(), key=lambda kv: -kv[1])[:25],
        },
        "avoid_guardrails": {"elements": avoid_samples, "manual_rules": manual_avoid},
        "embedding": emb_info,
    }


def search_elements(
    c: sqlite3.Connection,
    query: str = "",
    intent_query: str = "",
    mechanism_query: str = "",
    vibe_query: str = "",
    weight_preset: str = "auto",
    diversity: float = 0.28,
    platform: str | None = None,
    category: str | None = None,
    atom_role: str | None = None,
    pattern: str | None = None,
    focus: str | None = None,
    motion_level: str | None = None,
    surface_tone: str | None = None,
    granularity: str = "all",
    status: str = "favorite",
    include_recommended: bool = False,
    has_code: bool | None = None,
    max_per_parent: int = 2,
    limit: int = 6,
    embed_cfg: dict | None = None,
    precomputed_qvecs: dict[tuple[str, str], tuple[float, ...]] | None = None,
    transport=None,
) -> dict:
    """SQL 硬过滤 → FTS5 BM25 + 三视角向量 RRF → MMR 多样性重排 + 同源折叠 + 反例护栏。"""
    ensure_schema(c, commit=False)
    lim = max(1, min(25, int(limit)))
    cf = embed_cfg if embed_cfg is not None else demb.embed_config()

    q = (query or "").strip()[:300]
    iq = (intent_query or "").strip()[:300] or q
    mq = (mechanism_query or "").strip()[:300] or q
    vq = (vibe_query or "").strip()[:300] or q
    explicit_slots = {"intent": (intent_query or "").strip(), "mechanism": (mechanism_query or "").strip(), "vibe": (vibe_query or "").strip()}
    queries_by_slot = {k: v for k, v in (("intent", iq), ("mechanism", mq), ("vibe", vq)) if v}
    lex_text = " ".join(dict.fromkeys(x for x in (q, intent_query.strip(), mechanism_query.strip(), vibe_query.strip()) if x))

    plat = dsyn.normalize_platform(platform) if platform else None
    cat = dsyn.normalize_category(category) if category else None
    role = atom_role.strip().lower() if atom_role and atom_role.strip().lower() in dsyn.ATOM_ROLES else None
    foc = dsyn.normalize_focus(focus) if focus else None
    mlvl = motion_level.strip().lower() if motion_level and motion_level.strip().lower() in dsyn.MOTION_LEVELS else None
    stone = surface_tone.strip().lower() if surface_tone and surface_tone.strip().lower() in dsyn.SURFACE_TONES else None
    gran_raw = str(granularity or "all").strip().lower()
    gran = gran_raw if gran_raw in ("all", "entry", "atom") else "all"

    if status == "all":
        statuses = ["favorite", "recommended", "avoid"]
    elif status:
        statuses = [s.strip() for s in status.split(",") if s.strip() in dsyn.STATUS_VALUES] or ["favorite"]
    else:
        statuses = ["favorite"]
    if include_recommended and "recommended" not in statuses:
        statuses.append("recommended")

    sql = "SELECT * FROM design_elements WHERE status IN (" + ",".join("?" for _ in statuses) + ")"
    args: list = list(statuses)
    if gran != "all":
        sql += " AND granularity=?"
        args.append(gran)
    if plat:
        sql += " AND platform IN (?, 'cross')"
        args.append(plat)
    if cat:
        sql += " AND category=?"
        args.append(cat)
    if role:
        sql += " AND atom_role=?"
        args.append(role)
    if foc:
        sql += " AND focus IN (?, 'both')" if foc in ("interaction", "ui") else " AND focus=?"
        args.append(foc)
    if mlvl:
        sql += " AND motion_level=?"
        args.append(mlvl)
    if stone and stone != "any":
        sql += " AND surface_tone IN (?, 'any', 'dual')"
        args.append(stone)
    if has_code is not None:
        sql += " AND has_code=?"
        args.append(1 if has_code else 0)

    sql += " ORDER BY explicit_fav DESC, rating DESC NULLS LAST, date DESC"
    cand_rows = {r["element_id"]: dict(r) for r in c.execute(sql, args).fetchall()}
    if pattern:
        pat_low = pattern.strip().lower()
        if pat_low:
            cand_rows = {
                eid: r for eid, r in cand_rows.items()
                if pat_low in {p.lower() for p in _jload(r["patterns"], [])}
            }
    preset_name, weights = demb.resolve_weights(weight_preset, category=cat, focus=foc, queries_by_slot=explicit_slots)
    expanded = dsyn.expand_synonyms(lex_text, max_terms=16) if lex_text else []

    avoid_cf = cf
    if not cand_rows:
        avoids = _avoid_matches(c, lex_text, queries_by_slot, plat, avoid_cf, precomputed_qvecs, transport) if "avoid" not in statuses else []
        return {"query": lex_text, "weight_preset": preset_name, "mode": "empty", "expanded_terms": expanded, "total": 0, "items": [], "avoid_matches": avoids}

    cand_ids = list(cand_rows.keys())
    used_vector = False
    lex_ranked = _lexical_rank(c, lex_text, set(cand_ids), limit=40) if lex_text else []
    vec_ranked: list[tuple[str, float]] = []
    slot_sims: dict[str, dict[str, float]] = {}

    if queries_by_slot and cf.get("enabled"):
        vres = demb.multi_aspect_search(c, queries_by_slot, weights, cand_ids, cfg=cf, precomputed_qvecs=precomputed_qvecs, transport=transport, top_k=40)
        if vres is not None:
            vec_ranked, slot_sims = vres
            used_vector = True
        else:
            avoid_cf = {**cf, "enabled": False}

    if lex_text:
        if not lex_ranked and not vec_ranked:
            pool_ids: list[str] = []
            rel_norm: dict[str, float] = {}
        elif used_vector:
            fused = demb.rrf_fuse([[e for e, _ in lex_ranked], [e for e, _ in vec_ranked]], weights=[1.0, 1.2], k=60)
            pool_ids = [e for e, _ in sorted(fused.items(), key=lambda kv: -kv[1])[:30]]
            mx = max(fused.values()) or 1.0
            rel_norm = {e: fused[e] / mx for e in pool_ids}
        else:
            pool_ids = [e for e, _ in lex_ranked[:30]]
            mx = max((s for _, s in lex_ranked), default=1.0) or 1.0
            rel_norm = {e: s / mx for e, s in lex_ranked[:30]}
    else:
        pool_ids = cand_ids
        rel_norm = {e: 0.5 for e in pool_ids}

    # 仅对未打分的 recommended 候选施加 vibe 负面软排斥（绝不误伤显式 favorite）
    rec_only = [eid for eid in pool_ids if cand_rows[eid]["status"] == "recommended"]
    vibe_penalties: dict[str, tuple[float, str]] = {}
    if rec_only and used_vector:
        avoid_ids = [r["element_id"] for r in c.execute("SELECT element_id FROM design_elements WHERE status='avoid' LIMIT 200").fetchall()]
        vibe_penalties = demb.vibe_avoid_penalties(c, rec_only, avoid_ids, cfg=cf, threshold=0.82)

    lex_set = {e for e, _ in lex_ranked}
    avoid_titles: dict[str, str] = {}
    if vibe_penalties:
        aids = list({aid for _, aid in vibe_penalties.values()})
        ph = ",".join("?" for _ in aids)
        avoid_titles = {r["element_id"]: r["title"] for r in c.execute(f"SELECT element_id, title FROM design_elements WHERE element_id IN ({ph})", aids).fetchall()}

    scored: list[dict] = []
    for eid in pool_ids:
        r = cand_rows[eid]
        s_rel = rel_norm.get(eid, 0.0)
        s_fac = _facet_score(r, plat, cat, role, pattern, foc, mlvl, stone)
        s_prf = _pref_score(r, want_category=cat, want_focus=foc)
        s_ast = _asset_score(r, plat)
        total_score = 0.50 * s_rel + 0.20 * s_fac + 0.20 * s_prf + 0.10 * s_ast
        why: list[str] = []
        if eid in lex_set:
            why.append("lexical")
        for sl, sim in sorted(slot_sims.get(eid, {}).items(), key=lambda kv: -kv[1]):
            why.append(f"{sl}:{sim:.2f}")
        if r["explicit_fav"]:
            why.append("fav")
        elif r.get("rating"):
            why.append(f"{r['rating']:g}★")
        warn = None
        if eid in vibe_penalties:
            psim, paid = vibe_penalties[eid]
            total_score *= 0.80
            warn = f"视觉气质接近回避项「{avoid_titles.get(paid, paid)}」(sim={psim:.2f})"
        row_copy = dict(r)
        row_copy["score"] = total_score
        row_copy["_why"] = why
        row_copy["_warn"] = warn
        row_copy["patterns"] = _jload(r["patterns"], [])
        scored.append(row_copy)

    scored.sort(key=lambda x: -x["score"])
    mech_vecs = demb.load_mechanism_vectors(c, [x["element_id"] for x in scored], cfg=cf) if used_vector else {}
    reranked = demb.mmr_rerank(scored, mech_vecs=mech_vecs, limit=lim, diversity=diversity, max_per_parent=max_per_parent)
    ptitles, pcounts = _parent_metadata(c, reranked)
    items = [
        _summary_row(
            r,
            sibling_count=pcounts.get(r["parent_id"] or r["element_id"], 0),
            parent_title=ptitles.get(r["parent_id"]) if r.get("parent_id") else None,
            match_why=r["_why"],
            score=r["score"],
            warning=r["_warn"],
        )
        for r in reranked
    ]
    avoids = _avoid_matches(c, lex_text, queries_by_slot, plat, avoid_cf, precomputed_qvecs, transport) if "avoid" not in statuses else []
    return {
        "query": lex_text,
        "weight_preset": preset_name,
        "mode": "hybrid_rrf_mmr" if used_vector else "lexical_fts5",
        "expanded_terms": expanded,
        "total": len(scored),
        "items": items,
        "avoid_matches": avoids,
    }


def match_slots(
    c: sqlite3.Connection,
    goal: str,
    platform: str,
    slots: list[dict],
    surface_tone: str | None = None,
    motion_level: str | None = None,
    diversity: float = 0.28,
    include_recommended: bool = False,
    limit_per_slot: int = 3,
    embed_cfg: dict | None = None,
    transport=None,
) -> dict:
    """批量匹配 1–6 个功能槽位，并将全部槽位查询合并为单次 batch embedding HTTP 请求。"""
    if not isinstance(slots, list) or not slots:
        raise ValueError("slots must be non-empty list")
    slots = slots[:6]
    cf = embed_cfg if embed_cfg is not None else demb.embed_config()

    batch_pairs: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for sl in slots:
        if not isinstance(sl, dict):
            raise ValueError("each slot must be object")
        q = str(sl.get("query") or "").strip()[:300]
        for sname, key in (("intent", "intent_query"), ("mechanism", "mechanism_query"), ("vibe", "vibe_query")):
            val = str(sl.get(key) or "").strip()[:300] or q
            if val and (sname, val) not in seen_pairs:
                seen_pairs.add((sname, val))
                batch_pairs.append((sname, val))

    slot_cf = cf
    precomputed: dict[tuple[str, str], tuple[float, ...]] = {}
    if batch_pairs and cf.get("enabled"):
        vecs = demb.embed_batch(batch_pairs, is_query=True, cfg=cf, transport=transport)
        if vecs is not None:
            for pair, vec in zip(batch_pairs, vecs):
                if vec:
                    precomputed[pair] = vec
        else:
            slot_cf = {**cf, "enabled": False}

    results: list[dict] = []
    all_avoids: dict[str, dict] = {}
    top_tones: set[str] = set()
    expressive_count = 0
    for idx, sl in enumerate(slots):
        name = str(sl.get("slot") or f"slot-{idx + 1}").strip()[:60]
        res = search_elements(
            c,
            query=str(sl.get("query") or ""),
            intent_query=str(sl.get("intent_query") or ""),
            mechanism_query=str(sl.get("mechanism_query") or ""),
            vibe_query=str(sl.get("vibe_query") or ""),
            weight_preset=str(sl.get("weight_preset") or "auto"),
            diversity=float(sl.get("diversity", diversity)),
            platform=sl.get("platform") or platform,
            category=sl.get("category"),
            atom_role=sl.get("atom_role"),
            pattern=sl.get("pattern"),
            focus=sl.get("focus"),
            motion_level=sl.get("motion_level") or motion_level,
            surface_tone=sl.get("surface_tone") or surface_tone,
            granularity=str(sl.get("granularity") or "all"),
            include_recommended=bool(sl.get("include_recommended", include_recommended)),
            has_code=sl.get("has_code"),
            max_per_parent=2,
            limit=max(1, min(6, int(sl.get("limit", limit_per_slot)))),
            embed_cfg=slot_cf,
            precomputed_qvecs=precomputed,
            transport=transport,
        )
        results.append({"slot": name, "weight_preset": res["weight_preset"], "mode": res["mode"], "items": res["items"]})
        if res["items"]:
            top = res["items"][0]
            if top["surface_tone"] in ("light", "dark"):
                top_tones.add(top["surface_tone"])
            if top["motion_level"] == "expressive":
                expressive_count += 1
        for av in res["avoid_matches"]:
            akey = av.get("element_id") or f"m:{av.get('memory_id')}"
            all_avoids.setdefault(akey, av)

    notes: list[str] = []
    if {"light", "dark"} <= top_tones:
        notes.append("不同槽位首选包含 light 与 dark 两种底色风格，落地时请统一绑定到当前项目的 theme tokens。")
    if expressive_count >= 2:
        notes.append(f"有 {expressive_count} 个槽位首选属于 expressive 动效，建议遵守克制预算，同屏仅保留 1–2 个动效焦点。")

    return {
        "goal": (goal or "").strip()[:300],
        "platform": platform,
        "slots": results,
        "compatibility_notes": notes,
        "avoid_guardrails": list(all_avoids.values())[:5],
    }


def get_element(c: sqlite3.Connection, element_id: str, include_demo: bool = False) -> dict | None:
    """按 ID 或任意历史别名获取完整规格，自动还原父级 entry、子 atoms 与 pairs_with 上下文。"""
    ensure_schema(c, commit=False)
    eid = resolve_element_id(c, element_id)
    if not eid:
        return None
    row = c.execute("SELECT * FROM design_elements WHERE element_id=?", (eid,)).fetchone()
    if not row:
        return None
    r = dict(row)
    detail = {
        "element_id": r["element_id"],
        "granularity": r["granularity"],
        "parent_id": r["parent_id"],
        "atom_role": r["atom_role"],
        "pairs_with": _jload(r["pairs_with"], []),
        "source_origin": r["source_origin"],
        "title": r["title"],
        "subtitle": r["subtitle"],
        "brand": r["brand"] or "",
        "url": r["url"] or "",
        "date": r["date"],
        "platform": r["platform"],
        "focus": r["focus"],
        "category": r["category"],
        "patterns": _jload(r["patterns"], []),
        "use_cases": _jload(r["use_cases"], []),
        "aesthetic": _jload(r["aesthetic"], []),
        "motion_level": r["motion_level"],
        "surface_tone": r["surface_tone"],
        "tags": _jload(r["tags"], []),
        "summary": r["summary"] or "",
        "design_principle": r["design_principle"],
        "retrieval_queries": _jload(r["retrieval_queries"], []),
        "how": r["how"],
        "fresh": r["fresh"],
        "params": _jload(r["params"], []),
        "adapt_notes": r["adapt_notes"],
        "avoid_when": r["avoid_when"],
        "has_code": bool(r["has_code"]),
        "has_media": bool(r["has_media"]),
        "css": r["css"],
        "js": r["js"],
        "code": r["code"],
        "has_demo_html": bool((r["demo_html"] or "").strip()),
        "knobs": _jload(r["knobs"], []),
        "media": _jload(r["media"], []),
        "status": r["status"],
        "explicit_fav": bool(r["explicit_fav"]),
        "rating": r["rating"],
        "user_reasons": _jload(r["user_reasons"], []),
        "user_comment": r["user_comment"],
        "avoid_reason": r["avoid_reason"],
        "fav_at": r["fav_at"],
        "usage_count": int(r["usage_count"] or 0),
        "last_used_at": r["last_used_at"],
        "enriched_by": r["enriched_by"],
        "decomposed_by": r["decomposed_by"],
    }
    if include_demo:
        detail["demo_html"] = r["demo_html"]
    extras = _feed_payload_extras(c, [eid]).get(eid) or {}
    for ek, ev in extras.items():
        detail[ek] = ev
    detail["color_swatches"] = _extract_color_swatches(extras.get("palette"), r["css"], r["code"], " ".join(detail["params"]))
    if r["parent_id"]:
        pr = c.execute("SELECT * FROM design_elements WHERE element_id=?", (r["parent_id"],)).fetchone()
        if pr:
            pd = dict(pr)
            detail["parent"] = _summary_row(pd)
            detail["parent"]["media"] = _jload(pd["media"], [])
    children = [dict(x) for x in c.execute("SELECT * FROM design_elements WHERE parent_id=? ORDER BY element_id", (eid,)).fetchall()]
    if children:
        detail["atoms"] = [_summary_row(ch) for ch in children]
    pair_ids = detail["pairs_with"]
    if pair_ids:
        ph = ",".join("?" for _ in pair_ids)
        detail["pairs_with_details"] = [_summary_row(dict(x)) for x in c.execute(f"SELECT * FROM design_elements WHERE element_id IN ({ph})", pair_ids).fetchall()]
    return detail


def list_vault_elements(
    c: sqlite3.Connection,
    status: str = "favorite",
    granularity: str = "entry",
    platform: str | None = None,
    category: str | None = None,
    atom_role: str | None = None,
    surface_tone: str | None = None,
    motion_level: str | None = None,
    has_code: bool | None = None,
    has_media: bool | None = None,
    query: str = "",
    sort: str = "recent",
    limit: int = 24,
    offset: int = 0,
) -> dict:
    """浏览器设计收藏馆专用真分页浏览查询（纯 SQL + FTS5 词法，不触发同步外部向量请求）。"""
    ensure_schema(c, commit=False)
    lim = max(1, min(60, int(limit)))
    off = max(0, int(offset))
    q = (query or "").strip()[:300]

    st_raw = (status or "favorite").strip().lower()
    if st_raw == "all":
        statuses = ["favorite", "recommended", "avoid", "archived"]
    else:
        statuses = [s.strip() for s in st_raw.split(",") if s.strip() in dsyn.STATUS_VALUES] or ["favorite"]

    conds = ["d.status IN (" + ",".join("?" for _ in statuses) + ")"]
    args: list = list(statuses)
    gran = (granularity or "entry").strip().lower()
    if gran in ("entry", "atom"):
        conds.append("d.granularity=?")
        args.append(gran)
    if platform and platform.strip().lower() != "all":
        plat_raw = platform.strip().lower()
        if plat_raw not in _KNOWN_PLATFORM_ALIASES:
            return {"total": 0, "offset": off, "limit": lim, "has_more": False, "items": []}
        conds.append("d.platform IN (?, 'cross')")
        args.append(dsyn.normalize_platform(plat_raw))
    if category and category.strip().lower() != "all":
        cat_raw = category.strip().lower().replace("-", "_").replace(" ", "_")
        cat_norm = dsyn.TYPE_TO_CATEGORY.get(cat_raw, cat_raw)
        if cat_norm not in dsyn.CATEGORIES:
            return {"total": 0, "offset": off, "limit": lim, "has_more": False, "items": []}
        conds.append("d.category=?")
        args.append(cat_norm)
    if atom_role and atom_role.strip().lower() in dsyn.ATOM_ROLES:
        conds.append("d.atom_role=?")
        args.append(atom_role.strip().lower())
    if surface_tone and surface_tone.strip().lower() not in ("all", "any"):
        st_val = surface_tone.strip().lower()
        if st_val in dsyn.SURFACE_TONES:
            conds.append("d.surface_tone IN (?, 'any', 'dual')")
            args.append(st_val)
    if motion_level and motion_level.strip().lower() != "all":
        ml_val = motion_level.strip().lower()
        if ml_val in dsyn.MOTION_LEVELS:
            conds.append("d.motion_level=?")
            args.append(ml_val)
    if has_code is not None:
        conds.append("d.has_code=?")
        args.append(1 if has_code else 0)
    if has_media is not None:
        conds.append("d.has_media=?")
        args.append(1 if has_media else 0)

    where_sql = " AND ".join(conds)
    sort_low = (sort or "recent").strip().lower()
    order_sql = {
        "rating": "ORDER BY d.rating DESC NULLS LAST, d.explicit_fav DESC, coalesce(d.fav_at, d.date, d.updated_at) DESC, d.element_id ASC",
        "usage": "ORDER BY d.usage_count DESC, d.rating DESC NULLS LAST, coalesce(d.fav_at, d.date, d.updated_at) DESC, d.element_id ASC",
    }.get(sort_low, "ORDER BY coalesce(d.fav_at, d.date, d.updated_at) DESC, d.explicit_fav DESC, d.updated_at DESC, d.element_id ASC")

    if q:
        expr = _fts_match_expr(q)
        total = 0
        page_rows: list[dict] = []
        if expr:
            fts_from = f"FROM design_elements_fts JOIN design_elements d ON d.rowid = design_elements_fts.rowid WHERE {where_sql} AND design_elements_fts MATCH ?"
            fts_args = (*args, expr)
            total = int(c.execute(f"SELECT count(*) {fts_from}", fts_args).fetchone()[0])
            if total > 0:
                fts_order = (
                    "ORDER BY bm25(design_elements_fts, 6.0, 5.0, 4.5, 3.5, 3.0, 2.0, 2.0, 1.2, 0.8) ASC, d.element_id ASC"
                    if sort_low == "relevance"
                    else order_sql
                )
                page_rows = [dict(r) for r in c.execute(f"SELECT d.* {fts_from} {fts_order} LIMIT ? OFFSET ?", (*fts_args, lim, off)).fetchall()]
        if total == 0:
            esc_q = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_pat = f"%{esc_q}%"
            like_from = (
                f"FROM design_elements d WHERE {where_sql} AND ("
                "lower(coalesce(d.title,'')) LIKE ? ESCAPE '\\' OR "
                "lower(coalesce(d.brand,'')) LIKE ? ESCAPE '\\' OR "
                "lower(coalesce(d.summary,'')) LIKE ? ESCAPE '\\' OR "
                "lower(coalesce(d.tags,'')) LIKE ? ESCAPE '\\')"
            )
            like_args = (*args, like_pat, like_pat, like_pat, like_pat)
            total = int(c.execute(f"SELECT count(*) {like_from}", like_args).fetchone()[0])
            page_rows = [dict(r) for r in c.execute(f"SELECT d.* {like_from} {order_sql} LIMIT ? OFFSET ?", (*like_args, lim, off)).fetchall()] if total > 0 else []
    else:
        total = int(c.execute(f"SELECT count(*) FROM design_elements d WHERE {where_sql}", args).fetchone()[0])
        page_rows = [dict(r) for r in c.execute(f"SELECT d.* FROM design_elements d WHERE {where_sql} {order_sql} LIMIT ? OFFSET ?", (*args, lim, off)).fetchall()]

    ptitles, pcounts = _parent_metadata(c, page_rows)
    eids = [r["element_id"] for r in page_rows]
    extras_map = _feed_payload_extras(c, eids)
    need_pm = list({r["parent_id"] for r in page_rows if r.get("parent_id") and not _jload(r["media"], [])})
    pmedia_map: dict[str, list[dict]] = {}
    if need_pm:
        ph = ",".join("?" for _ in need_pm)
        for pr in c.execute(f"SELECT element_id, media FROM design_elements WHERE element_id IN ({ph})", need_pm).fetchall():
            pmedia_map[pr["element_id"]] = _jload(pr["media"], [])

    items: list[dict] = []
    for r in page_rows:
        eid = r["element_id"]
        ext = extras_map.get(eid) or {}
        row_out = _summary_row(
            r,
            sibling_count=pcounts.get(r["parent_id"] or eid, 0),
            parent_title=ptitles.get(r["parent_id"]) if r.get("parent_id") else None,
        )
        media_list = _jload(r["media"], [])
        parent_media = pmedia_map.get(r["parent_id"], []) if (not media_list and r.get("parent_id")) else []
        demo_str = (r.get("demo_html") or "").strip()
        row_out.update(
            has_demo_html=bool(demo_str),
            fav_at=r.get("fav_at"),
            usage_count=int(r.get("usage_count") or 0),
            user_comment=r.get("user_comment"),
            tags=_jload(r.get("tags"), [])[:8],
            params=_jload(r.get("params"), [])[:4],
            media=media_list,
            parent_media=parent_media,
            enriched_by=r.get("enriched_by"),
            color_swatches=_extract_color_swatches(ext.get("palette"), r.get("css"), r.get("code"), " ".join(_jload(r.get("params"), []))),
        )
        has_visual_thumb = bool(media_list or parent_media or ext.get("palette") or ext.get("type_scale"))
        if (not has_visual_thumb) and 0 < len(demo_str) <= 20480:
            row_out["demo_html"] = demo_str
        if r.get("granularity") == "atom" or not demo_str:
            if r.get("css"):
                row_out["css"] = str(r["css"])[:1024]
            if r.get("code"):
                row_out["code"] = str(r["code"])[:1024]
        for ek in _FEED_EXTRA_KEYS:
            if ek in ext:
                row_out[ek] = ext[ek]
        items.append(row_out)
    return {
        "total": total,
        "offset": off,
        "limit": lim,
        "has_more": (off + len(items)) < total,
        "items": items,
    }


def list_unenriched(c: sqlite3.Connection, limit: int = 20, include_recommended: bool = False) -> list[dict]:
    """返回待语义补标或待原子拆解的高信号条目（默认仅 favorite / avoid，节省 token）。"""
    ensure_schema(c, commit=False)
    lim = max(1, min(100, int(limit)))
    sts = ("favorite", "avoid", "recommended") if include_recommended else ("favorite", "avoid")
    ph = ",".join("?" for _ in sts)
    rows = c.execute(
        f"SELECT * FROM design_elements WHERE status IN ({ph}) "
        f"AND (coalesce(enriched_by,'rule') = 'rule' OR (granularity='entry' AND decomposed_at IS NULL)) "
        f"ORDER BY (status='favorite') DESC, rating DESC NULLS LAST, date DESC LIMIT ?",
        (*sts, lim),
    ).fetchall()
    out: list[dict] = []
    for row in rows:
        r = dict(row)
        out.append({
            "element_id": r["element_id"],
            "granularity": r["granularity"],
            "status": r["status"],
            "title": r["title"],
            "subtitle": r["subtitle"],
            "brand": r["brand"],
            "platform": r["platform"],
            "focus": r["focus"],
            "category": r["category"],
            "tags": _jload(r["tags"], []),
            "summary": r["summary"],
            "how": r["how"],
            "fresh": r["fresh"],
            "params": _jload(r["params"], []),
            "code": (r["code"] or r["css"] or "")[:2000],
            "user_comment": r["user_comment"],
            "avoid_reason": r["avoid_reason"],
            "media": _jload(r["media"], []),
            "needs_enrich": (r["enriched_by"] or "rule") == "rule",
            "needs_decompose": r["granularity"] == "entry" and not r["decomposed_at"],
        })
    return out


def apply_enrichment(c: sqlite3.Connection, updates: list[dict], default_by: str = "muse", commit: bool = True) -> dict:
    """批量写回语义标注、Doc2Query retrieval_queries 与 1–4 个设计思路原子件。"""
    ensure_schema(c, commit=False)
    if not isinstance(updates, list) or not updates:
        raise ValueError("updates must be non-empty list")
    updated = 0
    atoms_written = 0
    touched: list[str] = []
    by = default_by if default_by in _VALID_ENRICH_BY else "muse"

    for i, u in enumerate(updates):
        if not isinstance(u, dict) or not u.get("element_id"):
            raise ValueError(f"updates[{i}] missing element_id")
        eid = resolve_element_id(c, str(u["element_id"]))
        if not eid:
            raise ValueError(f"updates[{i}] element not found: {u['element_id']}")
        cur = dict(c.execute("SELECT * FROM design_elements WHERE element_id=?", (eid,)).fetchone())
        atoms = u.get("atoms")
        if atoms is not None:
            if cur["granularity"] != "entry":
                raise ValueError(f"updates[{i}] cannot decompose atom {eid}")
            if not isinstance(atoms, list):
                raise ValueError(f"updates[{i}] atoms must be list")
        doc = {
            "element_id": eid,
            "canonical_key": cur["canonical_key"],
            "granularity": cur["granularity"],
            "parent_id": cur["parent_id"],
            "atom_role": u.get("atom_role") or cur["atom_role"],
            "source_origin": cur["source_origin"],
            "title": u.get("title") or cur["title"],
            "brand": cur["brand"],
            "url": cur["url"],
            "date": cur["date"],
            "platform": u.get("platform") or cur["platform"],
            "focus": u.get("focus") or cur["focus"],
            "category": u.get("category") or cur["category"],
            "patterns": u.get("patterns") if "patterns" in u else _jload(cur["patterns"], []),
            "use_cases": u.get("use_cases") if "use_cases" in u else _jload(cur["use_cases"], []),
            "aesthetic": u.get("aesthetic") if "aesthetic" in u else _jload(cur["aesthetic"], []),
            "motion_level": u.get("motion_level") or cur["motion_level"],
            "surface_tone": u.get("surface_tone") or cur["surface_tone"],
            "tags": u.get("tags") if "tags" in u else _jload(cur["tags"], []),
            "summary": u.get("summary") or cur["summary"],
            "design_principle": u.get("design_principle") if "design_principle" in u else cur["design_principle"],
            "retrieval_queries": u.get("retrieval_queries") if "retrieval_queries" in u else _jload(cur["retrieval_queries"], []),
            "adapt_notes": u.get("adapt_notes") if "adapt_notes" in u else cur["adapt_notes"],
            "avoid_when": u.get("avoid_when") if "avoid_when" in u else cur["avoid_when"],
            "avoid_reason": u.get("avoid_reason") if "avoid_reason" in u else cur["avoid_reason"],
            "status": cur["status"],
            "explicit_fav": cur["explicit_fav"],
            "rating": cur["rating"],
            "enriched_by": by,
            "enriched_at": _now(),
        }
        upsert_element(c, doc, commit=False)
        touched.append(eid)
        updated += 1
        if atoms is not None:
            created = _upsert_atoms_for_parent(
                c, eid,
                {"brand": cur["brand"], "url": cur["url"], "date": cur["date"], "platform": doc["platform"], "focus": doc["focus"], "aesthetic": doc["aesthetic"], "status": cur["status"], "explicit_fav": cur["explicit_fav"], "rating": cur["rating"], "fav_at": cur["fav_at"]},
                atoms, source_origin="muse_atom", enriched_by=by, enforce_limit=True,
            )
            if not cur.get("decomposed_by") or _ENRICH_RANK.get(by, 0) >= _ENRICH_RANK.get(str(cur.get("decomposed_by") or "rule"), 0):
                c.execute("UPDATE design_elements SET decomposed_at=?, decomposed_by=? WHERE element_id=?", (_now(), by, eid))
            atoms_written += len(created)
            touched.extend(created)
    if commit:
        c.commit()
    return {"updated": updated, "atoms_written": atoms_written, "touched_ids": list(dict.fromkeys(touched))}


def upsert_manual_element(c: sqlite3.Connection, doc: dict, commit: bool = True) -> dict:
    """手工/录屏收藏直写入口（替代直接编辑 library.json）。"""
    ensure_schema(c, commit=False)
    title = str(doc.get("title") or doc.get("site") or "").strip()
    if not title:
        raise ValueError("title is required")
    gran = doc.get("granularity") if doc.get("granularity") in ("entry", "atom") else "entry"
    slug_raw = str(doc.get("element_id") or doc.get("slug") or "").strip()
    if slug_raw:
        eid = slug_raw if slug_raw.startswith(("design:", "atom:")) else (f"atom:{_slug_key(slug_raw)}" if gran == "atom" else f"design:{_slug_key(slug_raw)}")
    else:
        dt = str(doc.get("date") or datetime.date.today().isoformat())
        prefix = "atom" if gran == "atom" else f"design:{dt}"
        eid = f"{prefix}:{_slug_ascii(title, 36)}-{hashlib.sha1(title.encode('utf-8')).hexdigest()[:6]}"
    payload = {
        **doc,
        "element_id": eid,
        "canonical_key": doc.get("canonical_key") or eid,
        "granularity": gran,
        "source_origin": "manual",
        "title": title,
        "summary": doc.get("summary") or doc.get("notes") or "",
        "status": doc.get("status") if doc.get("status") in dsyn.STATUS_VALUES else "favorite",
        "explicit_fav": 1 if doc.get("status", "favorite") == "favorite" else 0,
        "fav_at": doc.get("fav_at") or _now(),
        "enriched_by": "manual",
        "enriched_at": _now(),
    }
    saved_id = upsert_element(c, payload, aliases=doc.get("aliases") or [], commit=False)
    touched = [saved_id]
    atoms = doc.get("atoms")
    if gran == "entry" and atoms is not None:
        if not isinstance(atoms, list):
            raise ValueError("atoms must be list")
        created = _upsert_atoms_for_parent(
            c, saved_id,
            {"brand": payload.get("brand") or brand_of(title), "url": payload.get("url"), "date": payload.get("date"), "platform": dsyn.normalize_platform(payload.get("platform") or payload.get("kind"), payload.get("url")), "status": payload["status"], "explicit_fav": payload["explicit_fav"], "rating": payload.get("rating"), "fav_at": payload["fav_at"]},
            atoms, source_origin="manual", enriched_by="manual", enforce_limit=True,
        )
        c.execute("UPDATE design_elements SET decomposed_at=?, decomposed_by='manual' WHERE element_id=?", (_now(), saved_id))
        touched.extend(created)
    if commit:
        c.commit()
    return {"element_id": saved_id, "touched_ids": touched}


def record_usage(c: sqlite3.Connection, element_id: str, project: str, feature: str, note: str | None = None, commit: bool = True) -> dict:
    ensure_schema(c, commit=False)
    eid = resolve_element_id(c, element_id)
    if not eid:
        raise ValueError(f"element not found: {element_id}")
    proj = (project or "").strip()[:120]
    feat = (feature or "").strip()[:200]
    if not proj or not feat:
        raise ValueError("project and feature are required")
    nt = (note or "").strip()[:300] or None
    ts = _now()
    c.execute("INSERT INTO design_usage_log(element_id, project, feature, note, ts) VALUES(?,?,?,?,?)", (eid, proj, feat, nt, ts))
    c.execute("UPDATE design_elements SET usage_count=usage_count+1, last_used_at=? WHERE element_id=?", (ts, eid))
    if commit:
        c.commit()
    cnt = c.execute("SELECT usage_count FROM design_elements WHERE element_id=?", (eid,)).fetchone()["usage_count"]
    return {"ok": True, "element_id": eid, "usage_count": int(cnt), "recorded_at": ts}


def export_snapshot(c: sqlite3.Connection, since: str | None = None, include_demo: bool = False) -> dict:
    ensure_schema(c, commit=False)
    sql = "SELECT * FROM design_elements"
    args: list = []
    if since:
        sql += " WHERE updated_at >= ?"
        args.append(since.strip()[:40])
    sql += " ORDER BY updated_at ASC, element_id ASC"
    elems = []
    for row in c.execute(sql, args).fetchall():
        d = dict(row)
        for drop in ("body_text", "aesthetic_brand", "search_cjk", "search_synonyms"):
            d.pop(drop, None)
        if not include_demo:
            d.pop("demo_html", None)
        elems.append(d)
    aliases = [{"alias_id": r["alias_id"], "element_id": r["element_id"]} for r in c.execute("SELECT alias_id, element_id FROM design_element_aliases")]
    return {"exported_at": _now(), "since": since, "count": len(elems), "elements": elems, "aliases": aliases}


def _open_db(path: str) -> sqlite3.Connection:
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    ensure_schema(c, commit=True)
    return c


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="design_vault.py", description="Design Vault CLI")
    p.add_argument("--db", default=os.environ.get("PREFS_DB", "/srv/daily/data/prefs.db"))
    sp = p.add_subparsers(dest="cmd", required=True)

    bf = sp.add_parser("backfill")
    bf.add_argument("--data-dir", default=os.environ.get("DAILY_DATA_DIR", "/srv/daily/data"))
    bf.add_argument("--site-dir", default=os.environ.get("DAILY_SITE_DIR", "/srv/daily/site"))
    bf.add_argument("--fav-dir", default=os.environ.get("DAILY_FAV_DIR", "/srv/daily/favorites"))
    bf.add_argument("--git-ref")
    bf.add_argument("--repo-dir")
    bf.add_argument("--embed", action="store_true")

    re_p = sp.add_parser("reindex-embed")
    re_p.add_argument("--batch-size", type=int, default=None)
    re_p.add_argument("--status", help="逗号分隔 status，留空处理全部非 archived")

    ct = sp.add_parser("catalog")
    ct.add_argument("--platform")

    se = sp.add_parser("search")
    se.add_argument("query", nargs="?", default="")
    se.add_argument("--intent", default="")
    se.add_argument("--mechanism", default="")
    se.add_argument("--vibe", default="")
    se.add_argument("--preset", default="auto")
    se.add_argument("--platform")
    se.add_argument("--category")
    se.add_argument("--status", default="favorite")
    se.add_argument("--include-recommended", action="store_true")
    se.add_argument("--limit", type=int, default=6)

    gt = sp.add_parser("get")
    gt.add_argument("element_id")
    gt.add_argument("--include-demo", action="store_true")

    ar = p.parse_args(argv)
    c = _open_db(ar.db)
    try:
        if ar.cmd == "backfill":
            out = backfill(c, data_dir=ar.data_dir, site_dir=ar.site_dir, fav_dir=ar.fav_dir, git_ref=ar.git_ref, repo_dir=ar.repo_dir, with_embed=ar.embed)
        elif ar.cmd == "reindex-embed":
            sts = tuple(x.strip() for x in ar.status.split(",") if x.strip()) if ar.status else None
            out = demb.sync_embeddings(c, batch_size=ar.batch_size, statuses=sts)
        elif ar.cmd == "catalog":
            out = catalog(c, platform=ar.platform)
        elif ar.cmd == "search":
            out = search_elements(c, query=ar.query, intent_query=ar.intent, mechanism_query=ar.mechanism, vibe_query=ar.vibe, weight_preset=ar.preset, platform=ar.platform, category=ar.category, status=ar.status, include_recommended=ar.include_recommended, limit=ar.limit)
        else:
            out = get_element(c, ar.element_id, include_demo=ar.include_demo) or {"error": "not found"}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
