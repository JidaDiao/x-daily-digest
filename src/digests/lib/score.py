#!/usr/bin/env python3
"""叼报精选 v2 · 无 LLM 确定性基线打分 + Muse 语义结果融合器。

核心特点：
1. 本脚本零 LLM Token 消耗：可独立确定性打分，也可通过 `--muse-scores <json>` 融合 Muse 产出的语义分与事件聚类；
2. 彻底移除周六副业精选（sidehustle）与过时旧事件正则；
3. 博客条目（source=blog）独立走 `blog_pick`（每日最多 6 篇），不挤占主精选；
4. 自动对接 prefs.db v7：读取动态画像加分、learning v2 钥匙因子与近 14 天已入库去重；
5. 支持 `--to-feed-json <path>` 直接导出供 `/api/feed/ingest` 使用的标准流卡片载荷。
"""
from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import sys
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    _p = Path(__file__).resolve()
    if len(_p.parents) > 2:
        _src_root = _p.parents[2]
        if str(_src_root) not in sys.path:
            sys.path.insert(0, str(_src_root))
    from dd_common.paths import digests_root, portal_bin_dir  # noqa: E402
except ImportError:
    def digests_root() -> Path:
        env = os.environ.get("DIGESTS_ROOT")
        return Path(env) if env else Path("/workspace/digests")

    def portal_bin_dir() -> Path:
        env = os.environ.get("DAILY_PORTAL_BIN")
        if env:
            return Path(env)
        srv = Path("/srv/daily/bin")
        return srv if srv.is_dir() else Path(__file__).resolve().parent

SH = timezone(timedelta(hours=8))
ROOT = digests_root()
LIB = Path(__file__).resolve().parent

TITLE_STOP = {
    "the", "a", "an", "of", "and", "to", "for", "on", "in", "with", "from",
    "by", "at", "as", "is", "are", "was", "were", "be", "new", "show", "hn",
    "的", "了", "和", "与", "在", "是", "也", "就", "都", "而", "及", "或",
}
TRACKING_KEYS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "ref", "fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "si",
}

TOPIC_CAP = 2
CATEGORY_CAPS = {
    "vps": 4,
    "benchmark": 2,
    "model_release": 4,
    "github": 10,
    "hn": 10,
}
BLOG_DAILY_CAP = 6
EVENT_CAP = 1
STALE_DAYS, STALE_FACTOR = 3, 0.6
DEFAULT_LIMIT = 30
MIN_QUALITY_SCORE = 32.0

ANIME_RE = re.compile(
    r"二次元|acg|动画|anime|声优|漫画|周边|剧场版|pv公开|定档|万圣节视觉|"
    r"库洛米|mappa|シャンフロ|柊家|药屋|一式",
    re.I,
)
ANDROID_RE = re.compile(r"安卓去广告|android\s*ad|去广告", re.I)
RUST_RE = re.compile(r"\brust\b|用\s*rust\s*", re.I)
GENEALOGY_RE = re.compile(r"族谱|家谱|genealogy|历史研究", re.I)
LISTICLE_RE = re.compile(
    r"(\d+\s*项设置|入门指南|路线图|一文看懂|最全盘点|盘点\d+|top\s*\d+|listicle)",
    re.I,
)
BENCHMARK_RE = re.compile(
    r"榜上线|排行榜|benchmark|hle[\s\-]?diamond|intelligence\s*index|arena\s*elo|lmsys|只有一张榜",
    re.I,
)
VPS_RE = re.compile(
    r"vps|机场|中转|失联|vless|3x-?ui|reality|sni|节点|住宅\s*ip|家宽|gfw|封锁|端口被封|dmit",
    re.I,
)
MODEL_REL_RE = re.compile(
    r"上线|发布|半价|开源权重|权重|上架|放出|新模型|flash|release|launch|weights",
    re.I,
)
RUMOR_RE = re.compile(r"未证实|传闻|据说|有说法称", re.I)
METRIC_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|倍|x|ms|s|gb|mb|tok/s|tokens?/s|k\s*star|stars?|\$|美元|元|折)",
    re.I,
)
ACTION_RE = re.compile(
    r"可跑|实测|步骤|怎么搭|照着|开源|免费|轮换|省\s*token|防失联|自建|仓库|skill|cli|mcp|benchmark",
    re.I,
)
CORE_REL_RE = re.compile(
    r"api\s*key|算力|vps|gfw|封锁|中转|拼车|本地|mac|macos|前端|ui|ux|design|"
    r"claude|gemini|deepseek|openai|anthropic|agent|mcp|codex|cursor|开源",
    re.I,
)

RECENT_PUSHED_PATH = ROOT / "lib" / "recent-pushed.json"


def fold(text: str) -> str:
    text = (text or "").lower().replace("_", " ")
    text = re.sub(r"[\-./]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def title_tokens(title: str) -> list[str]:
    t = fold(title)
    en = [tok for tok in re.findall(r"[a-z0-9]+", t) if tok not in TITLE_STOP and len(tok) > 1]
    zh = [m.group(0) for m in re.finditer(r"[\u4e00-\u9fff]{2,}", title or "")]
    return en + zh


def titles_similar(left: str, right: str) -> bool:
    a, b = title_tokens(left), title_tokens(right)
    if len(a) < 2 or len(b) < 2:
        return False
    sa, sb = set(a), set(b)
    union = sa | sb
    if not union:
        return False
    if len(sa & sb) / len(union) >= 0.72:
        return True
    return difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio() >= 0.86


def normalize_url(url: str) -> str:
    parts = urllib.parse.urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https"):
        return (url or "").strip()
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", parts.path or "") or "/"
    if host.endswith("reddit.com"):
        match = re.match(r"(/r/[^/]+/comments/[^/]+)", path, re.I)
        if match:
            path = match.group(1).lower()
        host = "reddit.com"
    if host in ("x.com", "twitter.com"):
        host = "x.com"
        path = path.lower()
    if host == "news.ycombinator.com":
        query = urllib.parse.parse_qs(parts.query)
        if "id" in query:
            return f"https://news.ycombinator.com/item?id={query['id'][0]}"
    kept = []
    for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=False):
        if key.lower() in TRACKING_KEYS or key.lower().startswith("utm_"):
            continue
        kept.append((key, value))
    kept.sort()
    return urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(kept), ""))


def blob(it: dict) -> str:
    return " ".join(
        str(it.get(k) or "")
        for k in ("title", "summary", "summary_zh", "topic", "cat", "tags", "pick", "entities")
    )


def category_of(it: dict) -> str | None:
    text = blob(it)
    topic = str(it.get("topic") or "")
    src = str(it.get("source") or "").lower()
    if BENCHMARK_RE.search(text) or ("榜" in (it.get("title") or "") and "AI" in topic):
        if re.search(r"榜|benchmark|index|arena", text, re.I) and not MODEL_REL_RE.search(it.get("title") or ""):
            return "benchmark"
    if VPS_RE.search(text) or "中转" in topic or "VPS" in topic.upper():
        return "vps"
    if MODEL_REL_RE.search(text) and re.search(r"gpt|claude|gemini|deepseek|qwen|kimi|model|权重|flash|agent", text, re.I):
        return "model_release"
    if src in ("github", "hn"):
        return src
    return None


def event_key(it: dict) -> str | None:
    """事件/仓库去重钥匙：仅提取 Muse event_cluster 或 GitHub repo:。"""
    if it.get("event_cluster"):
        return f"ev:{str(it['event_cluster']).lower()}"
    m = re.match(r"https?://github\.com/([\w.-]+)/([\w.-]+)", it.get("url") or "", re.I)
    if m:
        return f"repo:{m.group(1)}/{m.group(2)}".lower()
    return None


def topic_key(it: dict) -> str | None:
    """主题聚合钥匙：用于同主题上限 TOPIC_CAP=2 控制。"""
    if it.get("topic_key"):
        return str(it["topic_key"]).lower()
    tp = str(it.get("topic") or "").strip()
    if tp:
        return f"topic:{fold(tp)}"
    for t in it.get("tags") or []:
        ts = str(t).strip()
        if ts.startswith("topic:") and ts[6:].strip():
            return f"topic:{fold(ts[6:])}"
    toks = title_tokens(it.get("title") or "")
    if len(toks) >= 2:
        return "t:" + "-".join(toks[:3]).lower()
    return None


def hard_exclude(it: dict) -> str | None:
    text = blob(it)
    topic = str(it.get("topic") or "")
    title = str(it.get("title") or "")
    raw_tags = it.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [x for x in re.split(r"[,，\s]+", raw_tags) if x]
    if ANIME_RE.search(text) or topic.upper() in ("ACG", "二次元", "ANIME"):
        return "anime"
    if ANDROID_RE.search(text):
        return "android"
    if RUST_RE.search(title) or any(re.fullmatch(r"(?:(?:topic|lang):)?rust", str(t).strip(), re.I) for t in raw_tags):
        return "rust"
    if GENEALOGY_RE.search(text):
        return "genealogy"
    if LISTICLE_RE.search(text):
        return "listicle"
    if BENCHMARK_RE.search(title) and len(it.get("summary") or it.get("summary_zh") or "") < 40:
        return "benchmark_thin"
    if RUMOR_RE.search(text) and not METRIC_RE.search(text):
        return "rumor"
    return None


def parse_time(v) -> datetime | None:
    if not v:
        return None
    if isinstance(v, (int, float)):
        ts = float(v)
        if ts > 1e12:
            ts /= 1000
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                d = datetime.strptime(s[:16], fmt)
                break
            except ValueError:
                d = None
        if d is None:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=SH)
    return d.astimezone(timezone.utc)


def engagement(it: dict) -> float:
    src = str(it.get("source") or "").lower()
    pts = max(0, int(it.get("likes") or it.get("points") or it.get("stars") or it.get("stars_today") or 0))
    com = max(0, int(it.get("rts") or it.get("comments") or it.get("forks") or 0))
    if "github" in src or (it.get("url") or "").startswith("https://github.com"):
        scale = 2000
    elif "hn" in src or "ycombinator" in (it.get("url") or ""):
        scale = 400
    elif src in ("blog", "ai"):
        scale = 100
    else:
        scale = 120
    return min(1.0, (math.log1p(pts) + 0.5 * math.log1p(com)) / (1.5 * math.log1p(scale)))


def score_parts(it: dict, now: datetime, dynamic_terms: set[str] | None = None) -> dict:
    text = blob(it)
    # 信息差：实测数字指标 + 一手发布/价格/故障事件 + 抑制纯传闻
    info = 0.22
    if METRIC_RE.search(text):
        info += 0.35
    if re.search(r"上线|发布|披露|开源|实测|短缺|被盗|半价|涨价|降价|更正|翻车|postmortem|release|benchmark", text, re.I):
        info += 0.28
    if str(it.get("source") or "").lower() in ("ai", "blog"):
        info += 0.10
    if RUMOR_RE.search(text):
        info -= 0.35
    if BENCHMARK_RE.search(text) and not METRIC_RE.search(it.get("summary") or ""):
        info -= 0.25
    info = max(0.0, min(1.0, info))

    # 干货：可行动 / 可跑工具 / 有步骤结论
    dry = 0.15
    if ACTION_RE.search(text):
        dry += 0.38
    if re.search(r"github\.com|huggingface\.co", it.get("url") or "", re.I):
        dry += 0.20
    if METRIC_RE.search(text):
        dry += 0.18
    if LISTICLE_RE.search(text):
        dry -= 0.40
    if str(it.get("source") or "").lower() == "blog" and re.search(r"复盘|排障|实测|踩坑|实战|postmortem|trade-?off", text, re.I):
        dry += 0.20
    dry = max(0.0, min(1.0, dry))

    # 相关：基线核心词 + 动态偏好画像词匹配
    rel = 0.20
    if CORE_REL_RE.search(text):
        rel += 0.42
    if category_of(it) == "vps":
        rel += 0.25
    if dynamic_terms:
        tl = text.lower()
        dyn_hits = sum(1 for term in dynamic_terms if term in tl)
        rel += min(0.35, dyn_hits * 0.15)
    rel = max(0.0, min(1.0, rel))

    # 新鲜度
    pub = parse_time(it.get("published_at") or it.get("created_at") or it.get("date"))
    age_h = max(0.0, (now - pub).total_seconds() / 3600) if pub else 12.0
    src_l = str(it.get("source") or "").lower()
    if src_l in ("x", "grok bot x 日报"):
        half_life = 24.0
    elif src_l == "blog":
        half_life = 168.0
    else:
        half_life = 72.0
    decay = 0.5 ** (age_h / half_life)

    eng = engagement(it)
    base = (0.36 * info + 0.30 * dry + 0.22 * rel + 0.12 * eng) * (0.45 + 0.55 * decay)
    total = round(base * 100, 2)
    return {
        "total": total,
        "info_gap": round(info, 3),
        "dry_goods": round(dry, 3),
        "relevance": round(rel, 3),
        "engagement": round(eng, 3),
        "decay": round(decay, 3),
        "age_h": round(age_h, 1),
    }


def load_items(date: str, root: Path | None = None) -> list[dict]:
    """依次合并当日 X 和公开源各批次，兼容旧日文件。"""
    base = root or ROOT
    out: list[dict] = []
    for path in sorted(base.glob(f"items-{date}*.json")) + sorted(base.glob(f"items-public-{date}*.json")):
        name = path.name
        if not path.is_file() or "sidehustle" in name or ".status." in name:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else data
        for it in items or []:
            row = dict(it)
            row["_file"] = name
            if not row.get("summary") and row.get("summary_zh"):
                row["summary"] = row["summary_zh"]
            out.append(row)
    return out


def load_muse_scores(path: str | None) -> dict[str, dict]:
    if not path or not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        doc = json.loads(f.read())
    rows = doc.get("items") if isinstance(doc, dict) else doc
    out: dict[str, dict] = {}
    for r in rows or []:
        if isinstance(r, dict) and r.get("id"):
            out[str(r["id"])] = r
    return out


def load_recent_pushed(date: str, conn=None, prefs_mod=None, days: int = 14, *, recent=None) -> tuple[set[str], set[str]]:
    if recent is None:
        recent = prefs_mod.recent_pushed(conn, days=days) if conn is not None and prefs_mod else {}
    urls = {normalize_url(u) for u in recent.get("urls", ()) if u}
    clusters = {c.lower() for c in recent.get("clusters", ()) if c}
    if RECENT_PUSHED_PATH.is_file():
        try:
            data = json.loads(RECENT_PUSHED_PATH.read_text(encoding="utf-8"))
            cutoff = datetime.fromisoformat(date).date() - timedelta(days=days)
            for row in data if isinstance(data, list) else data.get("items") or []:
                d = str(row.get("date") or "")[:10]
                try:
                    if datetime.fromisoformat(d).date() < cutoff or d == date:
                        continue
                except ValueError:
                    continue
                for k in row.get("keys") or []:
                    clusters.add(str(k).lower())
                for u in row.get("urls") or []:
                    urls.add(normalize_url(u))
        except Exception:
            pass
    return urls, clusters


def key_factor_for(it: dict, prefs_mod, conn, fb, rules=None) -> dict:
    if prefs_mod is None or conn is None:
        return {"factor": 1.0, "keys": [], "why": []}
    card = {
        "url": it.get("url") or "",
        "title": it.get("title") or "",
        "summary": it.get("summary") or "",
        "author": it.get("handle") or it.get("author") or "",
        "handle": it.get("handle") or it.get("author") or "",
        "topic": it.get("topic") or "",
        "source": it.get("source") or "",
        "tags": it.get("tags") or [],
        "entities": it.get("entities") or [],
        "id": it.get("id") or "",
        "item_id": it.get("id") or "",
    }
    return prefs_mod.item_factor(conn, card, fb=fb, rules=rules)


def dedupe(items: list[dict]) -> list[dict]:
    items = sorted(items, key=lambda i: -i["score"]["total"])
    kept: list[dict] = []
    by_url: dict[str, dict] = {}
    for item in items:
        nu = normalize_url(item.get("url") or "")
        twin = by_url.get(nu) if nu else None
        if twin is None:
            twin = next((k for k in kept if titles_similar(k.get("title") or "", item.get("title") or "")), None)
        if twin is not None:
            twin.setdefault("also", []).append(
                {"source": item.get("source"), "url": item.get("url"), "title": item.get("title")}
            )
            continue
        kept.append(item)
        if nu:
            by_url[nu] = item
    return kept


def apply_caps(ranked: list[dict], limit: int, min_quality: float = MIN_QUALITY_SCORE) -> tuple[list[dict], dict]:
    picked: list[dict] = []
    cat_counts: dict[str, int] = defaultdict(int)
    topic_counts: dict[str, list] = defaultdict(list)
    event_counts: dict[str, int] = defaultdict(int)
    rejected: dict[str, int] = defaultdict(int)

    for it in ranked:
        if it["score"]["total"] < min_quality:
            rejected["below_quality_floor"] += 1
            continue
        ek = event_key(it) or normalize_url(it.get("url") or "") or it.get("id") or it.get("title")
        cat = category_of(it)
        tk = topic_key(it)

        if ek and event_counts[ek] >= EVENT_CAP:
            for p in picked:
                pek = event_key(p) or normalize_url(p.get("url") or "") or p.get("id") or p.get("title")
                if pek == ek or titles_similar(p.get("title") or "", it.get("title") or ""):
                    p.setdefault("also", []).append(
                        {"source": it.get("source"), "url": it.get("url"), "title": it.get("title")}
                    )
                    break
            rejected["event_cap"] += 1
            continue
        if cat and cat_counts[cat] >= CATEGORY_CAPS.get(cat, 99):
            rejected[f"cap_{cat}"] += 1
            continue
        if tk and len(topic_counts[tk]) >= TOPIC_CAP:
            topic_counts[tk][0].setdefault("also", []).append(
                {"source": it.get("source"), "url": it.get("url"), "title": it.get("title")}
            )
            rejected["topic_cap"] += 1
            continue

        picked.append(it)
        if ek:
            event_counts[ek] += 1
        if cat:
            cat_counts[cat] += 1
        if tk:
            topic_counts[tk].append(it)
        if len(picked) >= limit:
            break

    leftover = len(ranked) - len(picked) - sum(rejected.values())
    if leftover > 0:
        rejected["truncated"] += leftover
    return picked, dict(rejected)


def scoring_time(date: str) -> datetime:
    now = datetime.now(SH)
    if date < now.date().isoformat():
        return datetime.fromisoformat(f"{date}T12:00:00+08:00")
    return now


def mark_stale_by_age(items: list[dict], now: datetime) -> None:
    for it in items:
        pub = parse_time(it.get("published_at") or it.get("created_at"))
        if not pub:
            continue
        if (now - pub.astimezone(SH)).days > STALE_DAYS:
            it["score"] = {
                **it["score"],
                "total": round(it["score"]["total"] * STALE_FACTOR, 2),
                "stale": STALE_FACTOR,
            }
            it["stale"] = True


def _positive_metric_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, int):
        return v if 0 < v <= 10**15 else None
    if not math.isfinite(v) or v <= 0 or v > 1e15:
        return None
    return int(v) if v.is_integer() else round(v, 1)


def _extract_news_payload(it: dict) -> dict:
    """抽取并规整资讯/博客附加元数据，供 feed_items.payload 透传展示。"""
    raw_p = it.get("payload")
    payload = dict(raw_p) if isinstance(raw_p, dict) else {}
    raw_m = payload.get("metrics")
    src_m = raw_m if isinstance(raw_m, dict) else {}
    metrics = {}
    for mk in ("stars", "stars_today", "points", "comments", "likes", "reposts", "replies", "upvotes", "bookmarks", "views", "read_min", "word_count"):
        val = _positive_metric_num(src_m.get(mk))
        if val is None:
            v = it.get(mk)
            if mk == "reposts" and _positive_metric_num(v) is None:
                rt = src_m.get("retweets")
                v = rt if _positive_metric_num(rt) is not None else it.get("retweets")
            val = _positive_metric_num(v)
        if val is not None:
            metrics[mk] = val
    lang_raw = src_m.get("language") if isinstance(src_m.get("language"), str) else it.get("language")
    if isinstance(lang_raw, str) and lang_raw.strip():
        metrics["language"] = lang_raw.strip()[:40]
    if metrics:
        payload["metrics"] = metrics
    else:
        payload.pop("metrics", None)
    for tk, lim in (("via", 60), ("site", 120), ("discuss", 500), ("quote", 600)):
        val = payload.get(tk) if tk in payload else it.get(tk)
        if isinstance(val, str) and val.strip():
            payload[tk] = val.strip()[:lim]
        else:
            payload.pop(tk, None)
    for lk in ("bullets", "media"):
        val = payload.get(lk) if lk in payload else it.get(lk)
        if isinstance(val, list) and val:
            payload[lk] = val[:6]
        else:
            payload.pop(lk, None)
    raw_also = payload.get("also") if "also" in payload else it.get("also")
    if isinstance(raw_also, list):
        cleaned_also = []
        for a in raw_also:
            if not isinstance(a, dict):
                continue
            entry = {}
            for k in ("source", "title", "label"):
                v = a.get(k)
                if isinstance(v, str) and v.strip():
                    entry[k] = v.strip()[:240]
            u = a.get("url")
            if isinstance(u, str) and u.strip() and len(u.strip()) <= 500 and u.strip().lower().startswith(("http://", "https://")):
                entry["url"] = u.strip()
            if entry.get("url") or entry.get("title") or entry.get("label"):
                cleaned_also.append(entry)
            if len(cleaned_also) >= 6:
                break
        if cleaned_also:
            payload["also"] = cleaned_also
        else:
            payload.pop("also", None)
    else:
        payload.pop("also", None)
    return payload


def _serialize_row(it: dict, rank: int) -> dict:
    row = {
        "rank": rank,
        "id": it.get("id"),
        "title": it.get("title"),
        "url": it.get("url"),
        "source": it.get("source"),
        "author": it.get("author") or it.get("handle") or "",
        "topic": it.get("topic"),
        "tags": it.get("tags") or [],
        "entities": it.get("entities") or [],
        "category": it.get("category"),
        "topic_key": it.get("topic_key"),
        "event_key": it.get("event_key"),
        "event_cluster": it.get("event_cluster"),
        "score": it.get("score"),
        "muse_scores": it.get("muse_scores") or {},
        "key_factor": it.get("key_factor"),
        "key_why": it.get("key_why"),
        "summary": (it.get("summary") or it.get("summary_zh") or "")[:360],
        "published_at": it.get("published_at"),
        "also": it.get("also") or [],
    }
    payload = _extract_news_payload(it)
    if payload:
        row["payload"] = payload
    return row


def pick(
    date: str,
    limit: int = DEFAULT_LIMIT,
    prefs_db: str | None = None,
    muse_scores_path: str | None = None,
    root: Path | None = None,
    min_quality: float = MIN_QUALITY_SCORE,
    record_pushed: bool = False,
    blog_limit: int = BLOG_DAILY_CAP,
) -> dict:
    raw = load_items(date, root=root)
    muse_map = load_muse_scores(muse_scores_path)
    now = scoring_time(date)
    recent = {}
    rules = None
    exclude_counts: dict[str, int] = defaultdict(int)
    prefs_mod = conn = fb = None
    dynamic_terms: set[str] = set()
    db_path = prefs_db or os.environ.get("PREFS_DB")
    if db_path and os.path.isfile(db_path):
        pdir = str(portal_bin_dir())
        if pdir not in sys.path:
            sys.path.insert(0, pdir)
        try:
            import prefs as prefs_mod  # type: ignore
            conn = prefs_mod.connect(db_path)
            fb = prefs_mod.feedback_from_db(conn)
            rules = prefs_mod.manual_rules(conn)
            recent = prefs_mod.recent_pushed(conn, days=14)
            for k, val in fb.boost.items():
                if val >= 0.4 and k.startswith("kw:"):
                    dynamic_terms.add(k[3:].replace("_", " "))
        except Exception as e:
            if conn is not None:
                conn.close()
            exclude_counts["prefs_error"] = 1
            prefs_mod = conn = fb = None
            sys.stderr.write(f"[score] prefs unavailable: {e}\n")

    recent_urls, recent_clusters = load_recent_pushed(date, recent=recent)
    main_scored: list[dict] = []
    blog_cands: list[dict] = []

    for it in raw:
        reason = hard_exclude(it)
        if reason:
            exclude_counts[reason] += 1
            continue

        ms = muse_map.get(str(it.get("id") or ""))
        it = dict(it)
        if ms:
            if float(ms.get("slop_risk") or 0) >= 7:
                exclude_counts["muse_slop"] += 1
                continue
            if ms.get("title"):
                it["title"] = ms["title"]
            if ms.get("blurb") or ms.get("summary_zh"):
                it["summary"] = ms.get("blurb") or ms.get("summary_zh")
            if ms.get("event_cluster"):
                it["event_cluster"] = ms["event_cluster"]
            if ms.get("entities"):
                it["entities"] = ms["entities"]
            it["muse_scores"] = ms

        ek = event_key(it)
        tk = topic_key(it)
        nu = normalize_url(it.get("url") or "")
        cl = str(it.get("event_cluster") or "").lower()
        if (it.get("id") in recent.get("item_ids", ()) or (nu and nu in recent_urls)
                or (cl and cl in recent_clusters) or (ek and ek in recent_clusters)):
            exclude_counts["recent_pushed"] += 1
            continue

        parts = score_parts(it, now, dynamic_terms=dynamic_terms)
        it["category"] = category_of(it)
        it["topic_key"] = tk
        it["event_key"] = ek
        info = key_factor_for(it, prefs_mod, conn, fb, rules)
        factor = float(info.get("factor") or 1.0)
        it["key_factor"] = factor
        it["key_keys"] = info.get("keys") or []
        it["key_why"] = info.get("why") or []

        det_total = parts["total"]
        if ms:
            ig = float(ms.get("info_gap") or 5.0)
            ac = float(ms.get("actionability") or 5.0)
            rl = float(ms.get("relevance") or 5.0)
            muse_total = (0.38 * ig + 0.34 * ac + 0.28 * rl) * 10.0
            blended = 0.30 * det_total + 0.70 * muse_total
        else:
            blended = det_total

        it["score"] = {
            **parts,
            "det_total": det_total,
            "total": round(blended * factor, 2),
            "feedback": factor,
        }
        if str(it.get("source") or "").lower() == "blog":
            blog_cands.append(it)
        else:
            main_scored.append(it)

    # 博客按当日剩余名额单独精选（补质量门槛与时效检查；不二次乘 key_factor）
    blog_cands = dedupe(blog_cands)
    mark_stale_by_age(blog_cands, now)
    blog_cands = [b for b in blog_cands if b["score"]["total"] >= min_quality]

    def _blog_sort_key(b: dict) -> float:
        if b.get("blog_rank"):
            stale_f = float(b["score"].get("stale") or 1.0)
            return float(b["blog_rank"]) * 10.0 * float(b.get("key_factor") or 1.0) * stale_f
        return float(b["score"]["total"])

    blog_cands.sort(key=lambda b: -_blog_sort_key(b))
    remaining = max(0, min(blog_limit, BLOG_DAILY_CAP) - recent.get("blog_today_count", 0))
    blog_pick = [_serialize_row(item, i) for i, item in enumerate(blog_cands[:remaining], 1)]

    main_scored = dedupe(main_scored)
    mark_stale_by_age(main_scored, now)
    main_scored.sort(key=lambda i: -i["score"]["total"])
    selected, cap_rej = apply_caps(main_scored, limit, min_quality=min_quality)
    for k, v in cap_rej.items():
        exclude_counts[k] += v

    result = {
        "date": date,
        "tz": "Asia/Shanghai",
        "rerank_mode": "muse_blended" if muse_map else "deterministic",
        "limit": limit,
        "input_total": len(raw),
        "after_exclude": len(main_scored) + len(blog_cands),
        "selected_count": len(selected),
        "selected": [_serialize_row(it, i + 1) for i, it in enumerate(selected)],
        "blog_pick": blog_pick,
        "excluded": dict(exclude_counts),
        "caps": {"event": EVENT_CAP, "topic": TOPIC_CAP, "category": CATEGORY_CAPS},
        "copy_prompt": str(LIB / "copy-prompt.md"),
        "rules": str(LIB / "pick-rules.md"),
    }

    if record_pushed and conn is not None and prefs_mod is not None:
        feed_payload = to_feed_payload(result)
        result["ingest"] = prefs_mod.ingest_feed_items(conn, feed_payload)

    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    return result


def to_feed_payload(result: dict) -> list[dict]:
    """将 score.py 输出转换成可直接 POST 到 /api/feed/ingest 的标准数组。"""
    dt = result["date"]
    rows = []
    for item in result.get("selected", []) + result.get("blog_pick", []):
        src = str(item.get("source") or "news").lower()
        ch = "blog" if src == "blog" else "news"
        row = {
            "item_id": item.get("id"),
            "channel": ch,
            "source": src,
            "title": item.get("title"),
            "summary": item.get("summary") or "",
            "url": item.get("url") or "",
            "author": item.get("author") or "",
            "topic": item.get("topic") or "",
            "tags": item.get("tags") or [],
            "entities": item.get("entities") or [],
            "event_cluster": item.get("event_cluster") or item.get("event_key"),
            "base_score": float((item.get("score") or {}).get("total") or 50.0),
            "muse_scores": item.get("muse_scores") or {},
            "published_at": item.get("published_at"),
            "date": dt,
        }
        payload = _extract_news_payload(item)
        if payload:
            row["payload"] = payload
        rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="叼报精选 v2：确定性打分 + Muse 语义融合")
    ap.add_argument("--date", required=True, help="YYYY-MM-DD")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--blog-limit", type=int, default=BLOG_DAILY_CAP, choices=range(BLOG_DAILY_CAP + 1))
    ap.add_argument("--json", action="store_true", help="只打 JSON 到 stdout")
    ap.add_argument("-o", "--out", help="写入 JSON 文件")
    ap.add_argument("--prefs-db", default=None, help="prefs.db 路径；默认读 PREFS_DB")
    ap.add_argument("--muse-scores", default=None, help="Muse 语义打分 JSON 路径（可选）")
    ap.add_argument("--to-feed-json", default=None, help="导出 /api/feed/ingest 标准载荷 JSON")
    ap.add_argument("--record-pushed", action="store_true", help="将结果直接写入 PREFS_DB feed_items")
    ap.add_argument("--min-quality", type=float, default=MIN_QUALITY_SCORE)
    args = ap.parse_args(argv)

    result = pick(
        args.date, limit=args.limit, prefs_db=args.prefs_db,
        muse_scores_path=args.muse_scores, min_quality=args.min_quality,
        record_pushed=args.record_pushed, blog_limit=args.blog_limit,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    if args.to_feed_json:
        Path(args.to_feed_json).write_text(
            json.dumps({"items": to_feed_payload(result)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if args.json or args.out:
        if args.json:
            print(text)
    else:
        print(
            f"date={result['date']} mode={result['rerank_mode']} input={result['input_total']} "
            f"selected={result['selected_count']} blog={len(result['blog_pick'])} excluded={result['excluded']}"
        )
        for row in result["selected"]:
            s = row["score"]
            print(f"{row['rank']:2d}. [{s['total']:5.1f}×{row['key_factor']}] {(row.get('category') or '-'):12s} {row['title'][:48]}")
            print(f"    {row['url']}")
        for b in result["blog_pick"]:
            print(f"📝 BLOG: {b['title'][:52]} ({b['url']})")
    assert result["selected_count"] <= args.limit, "over limit"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
