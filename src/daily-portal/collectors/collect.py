#!/usr/bin/env python3
"""DiaoDaily 公开来源抓取器 v2：
- GitHub Trending / New Search（过滤无描述与刷星合集仓）
- Hacker News Top + Show HN（官方 Firebase JSON API，并发抓取）
- 官方一手 AI/工程 RSS（sources.yaml ai_feeds）
- 93 站个人实践博客（并发抓源 + 条件缓存 + 主题相关性门控 + 每批至多 2 篇，每日不超过 6 篇）
- linux.do RSS（保留并优雅跳过）

默认零 LLM Token：输出标准 items-public-DATE[THH].json 供 Muse 语义加工；
同时支持 --ingest-fallback 将确定性候选直接写入持久内容池 feed_items（本地 PREFS_DB 或 VPS /api/feed/ingest）。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
from contextlib import closing
import fcntl
import html
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    _p = Path(__file__).resolve()
    if len(_p.parents) > 2:
        _src_root = _p.parents[2]
        if str(_src_root) not in sys.path:
            sys.path.insert(0, str(_src_root))
    from dd_common.paths import digests_root, portal_bin_dir, sources_yaml_path  # noqa: E402
except ImportError:
    def digests_root() -> Path:
        env = os.environ.get("DIGESTS_ROOT")
        return Path(env) if env else Path("/workspace/digests")

    def portal_bin_dir() -> Path:
        env = os.environ.get("DAILY_PORTAL_BIN")
        if env:
            return Path(env)
        here = Path(HERE)
        if (here / "prefs.py").is_file():
            return here
        srv = Path("/srv/daily/bin")
        return srv if srv.is_dir() else here.parent / "bin"

    def sources_yaml_path() -> Path:
        env = os.environ.get("DAILY_SOURCES_YAML")
        if env:
            return Path(env)
        for cand in (
            Path(HERE) / "sources.yaml",
            Path(HERE).parent / "etc" / "sources.yaml",
            Path("/srv/daily/etc/sources.yaml"),
        ):
            if cand.is_file():
                return cand
        return Path("/srv/daily/etc/sources.yaml")

sys.path.insert(0, str(portal_bin_dir()))
import prefs  # noqa: E402

SH = datetime.timezone(datetime.timedelta(hours=8))
UA = "Mozilla/5.0 (X11; Linux x86_64) DiaoDaily/2.0 (+https://daily.jidadiao.fun)"
VPS = os.environ.get("DAILY_VPS") or ""
KEY = os.environ.get("DAILY_SSH_KEY", os.path.expanduser("~/.ssh/vps_jidadiao"))

TOTAL = 40
EXPLORE = 0.15
PER_SRC = 10
PER_SRC_CAP = {"blog": 2, "github": 14, "hn": 14, "ai": 12, "linuxdo": 5}
BLOG_TOTAL = 2
BLOG_DAILY_CAP = 6
BLOG_SITE_COOLDOWN_DAYS = 7
BLOG_MIN_RANK = 3.5

BLOG_SKIP_RE = re.compile(r"/(?:privacy|editorial-policy|about|topics|tag|tags|archive|archives/?$)", re.I)
GH_SLOP_RE = re.compile(r"\b(?:awesome-|roadmap|interview[-_\s]|cheatsheet|free-books|100-days)\b", re.I)
ANIME_RE = re.compile(r"二次元|acg|动画|anime|声优|漫画", re.I)
RUST_RE = re.compile(r"\brust\b", re.I)

ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}"
BLOG_WINDOW_DAYS = 180
BLOG_PER_SITE = 1
BLOG_FETCH_TOP, BLOG_FETCH_MIN, BLOG_FETCH_SLEEP = 2, 1400, 0.2

# 中英文思考深度词 & 技术主题相关性门控
THINK_RE = re.compile(
    r"结论|取舍|反思|教训|复盘|思考|为什么|权衡|代价|边界|踩坑|经验|总结|我认为|我觉得|回顾|误区|本质|"
    r"trade-?off|lesson|retro|postmortem|architecture|benchmark|latency|production|why we|deep dive|lessons learned",
    re.I,
)
LISTICLE_RE = re.compile(
    r"周刊|weekly|第\s*\d+\s*期|\bvol\.?\s*\d+|合集|盘点|汇总|清单|\d+\s*(?:个|款|条)(?:工具|网站|推荐)|top\s*\d+",
    re.I,
)
TUTORIAL_RE = re.compile(
    r"指南|教程|入门|步骤|怎么做|如何|一文搞懂|一文读懂|手把手|清单|攻略|速查|cheatsheet|how to|guide",
    re.I,
)
REFLECT_RE = re.compile(
    r"取舍|反思|教训|复盘|权衡|代价|边界|本质|误区|为什么|我认为|我觉得|思考|trade-?off|lesson|postmortem|why we",
    re.I,
)
TECH_REL_RE = re.compile(
    r"ai|llm|agent|model|gpt|claude|gemini|deepseek|gpu|cuda|api|http|tcp|linux|docker|k8s|sql|sqlite|postgres|"
    r"redis|git|react|typescript|python|golang|wasm|browser|frontend|css|ui|ux|design|infra|vps|network|proxy|"
    r"compiler|kernel|server|cloud|serverless|cli|mcp|workflow|eval|benchmark|inference|token|"
    r"架构|模型|前端|后端|运维|网络|中转|数据库|源码|开源|工具|效率|设计|产品|工程|性能|部署|调试|踩坑|系统",
    re.I,
)
OFFTOPIC_RE = re.compile(
    r"读书会|读后感|书评|阿伦特|哲学|散文|游记|随笔|日记|年终总结|育儿|婚姻|美食|旅行|电影|影评|小说",
    re.I,
)


MAX_READ_BYTES = 2 * 1024 * 1024


def get(url: str, accept: str = "*/*", tries: int = 2, timeout: int = 15, extra_headers: dict | None = None) -> str:
    last = None
    headers = {"User-Agent": UA, "Accept": accept}
    for i in range(tries):
        try:
            request = urllib.request.Request(url, headers=headers)
            for key, value in (extra_headers or {}).items():
                request.add_unredirected_header(key, value)
            with urllib.request.urlopen(request, timeout=timeout) as r:
                return r.read(MAX_READ_BYTES).decode("utf-8", "replace")
        except Exception as e:
            last = e
            if getattr(e, "code", 0) in (304, 403, 404):
                raise
            time.sleep(1.5 + i * 2)
    raise last


def get_cached(url: str, cache: dict, accept: str = "*/*", timeout: int = 12, cache_limit: int = 250_000) -> tuple[str | None, bool]:
    """支持 ETag / Last-Modified 条件请求；304 时直接返回缓存文本。"""
    entry = cache.get(url) or {}
    hdrs: dict[str, str] = {"User-Agent": UA, "Accept": accept}
    if entry.get("body") and entry.get("etag"):
        hdrs["If-None-Match"] = entry["etag"]
    if entry.get("body") and entry.get("last_modified"):
        hdrs["If-Modified-Since"] = entry["last_modified"]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout) as resp:
            body = resp.read(MAX_READ_BYTES).decode("utf-8", "replace")
            cache[url] = {
                "etag": resp.headers.get("ETag"),
                "last_modified": resp.headers.get("Last-Modified"),
                "body": body if len(body) <= cache_limit else "",
                "at": int(time.time()),
            }
            return body, False
    except urllib.error.HTTPError as e:
        if e.code == 304 and entry.get("body"):
            entry["at"] = int(time.time())
            return entry["body"], True
        raise


def clean(s: str | None, n: int = 240) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n]


def it(src, iid, title, url, desc="", tags=(), author="", **kw):
    return {
        "source": src,
        "id": f"{src}:{iid}",
        "title": clean(title, 180),
        "url": url,
        "summary": clean(desc, 360),
        "tags": [t for t in tags if t],
        "author": author,
        **kw,
    }


def gh_trending():
    h = get("https://github.com/trending?since=daily")
    out = []
    for art in h.split('<article class="Box-row')[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="/([^"]+)"', art)
        if not m:
            continue
        repo = m.group(1).strip()
        d = re.search(r'<p class="[^"]*">(.*?)</p>', art, re.S)
        desc = clean(d.group(1), 300) if d else ""
        if len(desc) < 8 or GH_SLOP_RE.search(repo + " " + desc) or ANIME_RE.search(desc):
            continue
        lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', art)
        lang_s = lang.group(1).strip() if lang else ""
        if lang_s.lower() == "rust" and RUST_RE.search(repo):
            continue
        st = re.search(r'([\d,]+) stars today', art)
        out.append(it(
            "github", "trending/" + repo, repo, "https://github.com/" + repo, desc,
            [lang_s], repo.split("/")[0],
            language=lang_s, stars_today=int(st.group(1).replace(",", "")) if st else 0, via="trending",
        ))
    return out


def gh_search():
    since = (datetime.datetime.now(SH).date() - datetime.timedelta(days=7)).isoformat()
    q = urllib.parse.quote(f"created:>{since} stars:>40")
    token = os.environ.get("GITHUB_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    d = json.loads(get(f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page=60",
                       "application/vnd.github+json", extra_headers=headers))
    out = []
    for r in d.get("items", []):
        desc = clean(r.get("description") or "", 300)
        name = r["full_name"]
        if len(desc) < 10 or GH_SLOP_RE.search(name + " " + desc) or ANIME_RE.search(desc):
            continue
        if (r.get("language") or "").lower() == "rust" and RUST_RE.search(name):
            continue
        out.append(it(
            "github", "new/" + name, name, r["html_url"], desc,
            [r.get("language") or ""] + r.get("topics", [])[:6],
            r["owner"]["login"], language=r.get("language") or "", stars=r["stargazers_count"], via="search-new",
            published_at=r.get("created_at"),
        ))
    return out


def hn():
    """Hacker News Top 80 + Show HN 40，并发拉取高赞技术/产品/工具贴。"""
    top_ids = json.loads(get("https://hacker-news.firebaseio.com/v0/topstories.json", timeout=12))[:80]
    show_ids = json.loads(get("https://hacker-news.firebaseio.com/v0/showstories.json", timeout=12))[:40]
    ids = list(dict.fromkeys(list(top_ids) + list(show_ids)))
    show_set = set(show_ids)

    def fetch_one(hid: int):
        try:
            d = json.loads(get(f"https://hacker-news.firebaseio.com/v0/item/{hid}.json", timeout=10))
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    out = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        for d in ex.map(fetch_one, ids):
            if not d or d.get("deleted") or d.get("dead") or d.get("type") != "story":
                continue
            title = clean(d.get("title") or "", 180)
            url = d.get("url") or f"https://news.ycombinator.com/item?id={d['id']}"
            score_v = int(d.get("score") or 0)
            comms = int(d.get("descendants") or 0)
            is_show = d["id"] in show_set or title.lower().startswith("show hn:")
            if not is_show and score_v < 80:
                continue
            if is_show and score_v < 30:
                continue
            if ANIME_RE.search(title) or (RUST_RE.search(title) and "rust" in title.lower()):
                continue
            pub = datetime.datetime.fromtimestamp(int(d.get("time") or time.time()), tz=datetime.timezone.utc).isoformat()
            tags = ["hn"] + (["show-hn"] if is_show else [])
            out.append(it(
                "hn", str(d["id"]), title, url,
                f"HN {score_v} 分 / {comms} 条讨论 · {clean(d.get('text') or '', 220)}".strip(" ·"),
                tags, d.get("by") or "",
                points=score_v, comments=comms,
                discuss=f"https://news.ycombinator.com/item?id={d['id']}",
                published_at=pub, via="show-hn" if is_show else "top",
            ))
    return out


def _load_sources_yaml() -> dict:
    try:
        import yaml
        p = sources_yaml_path()
        if p.is_file():
            return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        pass
    return {}


def ai_release():
    """官方一手 AI/工程源（近 10 天），独立于 93 站个人博客。"""
    y = _load_sources_yaml()
    feeds = y.get("ai_feeds") or []
    if not feeds:
        return []
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=10)
    out = []

    cache_path = os.path.join(HERE, "logs", "ai-cache.json")
    cache = _load_feed_cache(cache_path)

    def fetch_feed(f: dict):
        fid = f.get("id") or "ai"
        name = f.get("name") or fid
        url = f.get("url") or ""
        topics = f.get("topics") or ["ai"]
        rows = []
        try:
            x, _ = get_cached(url, cache, "application/rss+xml, application/atom+xml, application/xml",
                              timeout=12, cache_limit=MAX_READ_BYTES)
            if not x or x.lstrip().startswith("<!DOCTYPE html") or "<html" in x[:300].lower():
                return []
            root = ET.fromstring(x.lstrip("\ufeff").strip())
            for title, link, desc, body, pub, cats in _blog_entries(root):
                if not link:
                    continue
                dt = _parse_dt(pub)
                if dt and dt < cutoff:
                    continue
                slug = re.sub(r"[^A-Za-z0-9._-]+", "-", urllib.parse.urlsplit(link).path.strip("/"))[:100] or "post"
                tags = list(dict.fromkeys(list(topics) + [c for c in cats if c]))[:8]
                rows.append(it(
                    "ai", f"{fid}/{slug}", title, link, desc or body, tags, name,
                    via="official-rss", published_at=dt.isoformat() if dt else (pub or None),
                ))
        except Exception:
            return []
        return rows[:4]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(fetch_feed, feeds):
            out.extend(res)
    _save_feed_cache(cache_path, cache)
    return out


def rss(src, url, idf):
    x = get(url, "application/rss+xml, application/atom+xml, application/xml")
    if x.lstrip().startswith("<!DOCTYPE html") or "<html" in x[:300].lower():
        raise RuntimeError("got HTML (blocked/challenge)")
    root = ET.fromstring(x)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in root.iter("item"):
        link = (e.findtext("link") or "").strip()
        out.append(it(src, idf(link), e.findtext("title") or "", link, e.findtext("description") or "", [e.findtext("category") or ""], e.findtext("{http://purl.org/dc/elements/1.1/}creator") or ""))
    for e in root.findall("a:entry", ns):
        l = e.find("a:link", ns)
        link = l.get("href") if l is not None else ""
        cat = e.find("a:category", ns)
        out.append(it(src, idf(link), e.findtext("a:title", "", ns), link, e.findtext("a:content", "", ns), [cat.get("term") if cat is not None else ""], (e.findtext("a:author/a:name", "", ns) or "").lstrip("/u/")))
    return out


def linuxdo():
    out = []
    for u in ("https://linux.do/top.rss?period=daily", "https://linux.do/latest.rss"):
        try:
            out += rss("linuxdo", u, lambda l: (re.search(r"/t/(?:[^/]+/)?(\d+)", l) or re.search(r"(\d+)", l)).group(1))
        except Exception as e:
            print("linuxdo", u, "fail:", e, file=sys.stderr)
        if out:
            break
    if not out:
        raise RuntimeError("linux.do RSS 不可用（多为 Cloudflare 挑战）")
    return out


def _blog_feeds():
    path = os.path.join(HERE, "feeds-blog.json")
    doc = json.load(open(path, encoding="utf-8"))
    feeds = doc.get("feeds") or []
    if not feeds:
        raise RuntimeError("feeds-blog.json empty")
    return feeds


def _article_text(url: str) -> str:
    try:
        h = get(url, "text/html", tries=1, timeout=12)
    except Exception:
        return ""
    h = re.sub(r"(?is)<(script|style|nav|header|footer|aside)[^>]*>.*?</\1>", " ", h)
    m = re.search(r"(?is)<article[^>]*>(.*)</article>", h) or re.search(r"(?is)<main[^>]*>(.*)</main>", h)
    return m.group(1) if m else h


def _parse_dt(v: str) -> datetime.datetime | None:
    v = (v or "").strip()
    if not v:
        return None
    try:
        d = parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def blog_relevance_ok(title: str, body: str, tags: list[str] | None = None) -> tuple[bool, str]:
    """主题相关性门控：拦截哲学读书会/生活流水账/ACG/Rust 专题，只放行技术/AI/工程/设计/产品深文。"""
    head = (title or "") + " " + " ".join(str(t) for t in (tags or []))
    text = head + " " + clean(body, 6000)
    if ANIME_RE.search(head):
        return False, "anime"
    if OFFTOPIC_RE.search(head) and len(TECH_REL_RE.findall(text)) < 3:
        return False, "offtopic"
    hits = len(set(m.lower() for m in TECH_REL_RE.findall(text)))
    if hits < 2:
        return False, "low-tech-relevance"
    return True, "ok"


def think_score(title: str, body: str, recent_n: int = 0, age_days: float = 10.0) -> tuple[float, list[str]]:
    """思考深度打分（中英文双语 + 时效收紧 + 相关性门控）。"""
    t = clean(body, 100000)
    n = len(t)
    s, why = 0.0, []
    if n >= 3000:
        s += 2.0
        why.append("long")
    elif n >= 1200:
        s += 1.0
        why.append("mid")
    fp = len(re.findall(r"我|\bI\b|\bmy\b|\bwe\b|\bour\b", t)) / max(n / 1000, 1)
    if fp >= 3:
        s += 1.5
        why.append("1st-person")
    elif fp >= 1:
        s += 0.5
    k = len(set(m.lower() for m in THINK_RE.findall(title + " " + t)))
    s += min(k, 6) * 0.5
    if k:
        why.append(f"think{k}")
    if re.search(r"\d+(?:\.\d+)?\s*(?:%|倍|ms|GB|MB|tok/s|分钟|小时|美元|\$)", t):
        s += 0.5
        why.append("numbers")
    if re.search(r"<img|截图", body or ""):
        s += 0.3
    if LISTICLE_RE.search(title):
        s -= 3.0
        why.append("listicle")
    head = title + " " + t[:300]
    if TUTORIAL_RE.search(head):
        r = len(set(m.lower() for m in REFLECT_RE.findall(title + " " + t)))
        if r < 3:
            s -= 2.5
            why.append("tutorial")
        else:
            s -= 0.5
            why.append("tutorial-soft")
    if REFLECT_RE.search(title):
        s += 1.0
        why.append("reflect-title")
    if recent_n > 30:
        s -= 2.0
        why.append("high-freq")

    # 时效权重收紧：30 天内满权，31-90 天 ×0.75，>90 天 ×0.45
    if age_days > 90:
        s *= 0.45
        why.append("stale>90d")
    elif age_days > 30:
        s *= 0.75
        why.append("age>30d")
    return round(s, 2), why


def _blog_entries(root):
    if root.tag == ATOM + "feed" or root.tag.endswith("}feed") or root.tag == "feed":
        ns = ATOM if root.tag.startswith(ATOM) else ""
        for e in root.iter(ns + "entry"):
            link = ""
            for l in e.findall(ns + "link"):
                if l.get("rel", "alternate") == "alternate":
                    link = l.get("href", "")
                    break
            body = e.findtext(ns + "content") or ""
            desc = e.findtext(ns + "summary") or body
            cats = [c.get("term", "") for c in e.findall(ns + "category")]
            yield (
                e.findtext(ns + "title") or "", link.strip(), desc, body or desc,
                e.findtext(ns + "published") or e.findtext(ns + "updated") or "", cats,
            )
    else:
        for e in root.iter("item"):
            desc = e.findtext("description") or ""
            body = e.findtext(CONTENT_NS + "encoded") or desc
            cats = [(c.text or "").strip() for c in e.findall("category")]
            yield (
                e.findtext("title") or "", (e.findtext("link") or "").strip(),
                desc, body, e.findtext("pubDate") or "", cats,
            )


def _write_json(path: Path, doc: dict):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        try:
            json.dump(doc, tmp, ensure_ascii=False, indent=1)
            tmp.close()
            os.chmod(tmp.name, 0o644)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _load_feed_cache(path: str) -> dict:
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return {}


def _save_feed_cache(path: str, cache: dict):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 仅保留近 14 天缓存，避免无限膨胀
        cut = int(time.time()) - 14 * 86400
        trimmed = {k: v for k, v in cache.items() if (v.get("at") or 0) >= cut}
        _write_json(Path(path), trimmed)
    except Exception:
        pass


def blog(debug: bool = False):
    """并发抓取 93 站白名单个人博客 + 条件缓存 + 相关性门控。"""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now_utc - datetime.timedelta(days=BLOG_WINDOW_DAYS)
    cache_path = os.path.join(HERE, "logs", "feed-cache.json")
    cache = _load_feed_cache(cache_path)
    cache_lock = __import__("threading").Lock()

    def process_site(feed: dict):
        fid = (feed.get("id") or "").strip()
        name = (feed.get("name") or fid).strip() or "blog"
        rss_url = (feed.get("rss") or "").strip()
        inc = feed.get("include_paths") or ([feed["post_path_must_include"]] if feed.get("post_path_must_include") else [])
        exc = feed.get("exclude_paths") or []
        base_tags = [t for t in (feed.get("topics") or []) if t]
        if not fid or not rss_url:
            return None, f"{fid or '?'}:bad-config", {"site": fid, "error": "bad-config"}
        try:
            with cache_lock:
                local_cache = {rss_url: cache.get(rss_url)} if rss_url in cache else {}
            x, _ = get_cached(rss_url, local_cache, "application/rss+xml, application/atom+xml, application/xml", timeout=12)
            with cache_lock:
                if rss_url in local_cache:
                    cache[rss_url] = local_cache[rss_url]
            if not x or x.lstrip().startswith("<!DOCTYPE html") or "<html" in x[:300].lower():
                raise RuntimeError("got HTML (blocked/challenge)")
            root = ET.fromstring(x.lstrip("\ufeff").strip())
            ents = list(_blog_entries(root))
            cands = []
            recent_n = sum(1 for e in ents if (_parse_dt(e[4]) or cutoff) > cutoff)
            for idx, (title, link, desc, body, pub, cats) in enumerate(ents[:15]):
                if not link:
                    continue
                path = urllib.parse.urlsplit(link).path or "/"
                if inc and not any(p in path for p in inc):
                    continue
                if any(p in path for p in exc) or BLOG_SKIP_RE.search(path):
                    continue
                if path.rstrip("/") in ("", "/") and "?" not in link:
                    continue
                dt = _parse_dt(pub)
                if dt and dt < cutoff:
                    continue
                m = re.search(r"/posts/([^/]+)/?", path)
                slug = (m.group(1) if m else (path.strip("/").replace("/", "-") or urllib.parse.urlsplit(link).query))[:120]
                if not slug:
                    continue
                fetched = False
                if idx < BLOG_FETCH_TOP and len(clean(body, 100000)) < BLOG_FETCH_MIN:
                    page = _article_text(link)
                    time.sleep(BLOG_FETCH_SLEEP)
                    if len(clean(page, 100000)) > len(clean(body, 100000)):
                        body, fetched = page, True
                tags = list(dict.fromkeys(base_tags + [c for c in cats if c]))[:8]
                rel_ok, rel_reason = blog_relevance_ok(title, body, tags)
                if not rel_ok:
                    continue
                age_days = max(0.0, (now_utc - dt).total_seconds() / 86400.0) if dt else 14.0
                ts, twhy = think_score(title, body, recent_n, age_days=age_days)
                if fetched:
                    twhy = twhy + ["fulltext"]
                kw = {"via": "rss", "site": name, "think_score": ts, "think_why": twhy}
                plain_body = clean(body, 60000)
                if fetched or len(plain_body) >= BLOG_FETCH_MIN:
                    cjk_n = len(re.findall(r"[\u4e00-\u9fff]", plain_body))
                    latin_n = len(re.findall(r"[A-Za-z0-9_]+", plain_body))
                    wc = cjk_n + latin_n
                    if wc >= 80:
                        kw["word_count"] = wc
                        kw["read_min"] = max(1, round(cjk_n / 400.0 + latin_n / 220.0))
                if dt:
                    kw["published_at"] = dt.isoformat()
                elif pub:
                    kw["published_at"] = pub
                cands.append(it("blog", f"{fid}/{slug}", title, link, desc, tags, name, **kw))
            if not cands:
                return None, f"{fid}:no-posts", {"site": fid, "latest": None}
            best = max(cands, key=lambda i: i["think_score"])
            rep = {
                "site": fid, "fetched": len(cands), "recent_180d": recent_n,
                "pick": best and best["title"], "pick_score": best and best["think_score"], "why": best and best["think_why"],
            }
            return cands, None, rep
        except Exception as e:
            return None, f"{fid}:{getattr(e, 'code', e)}", {"site": fid, "error": str(e)[:120]}

    out, errs, report = [], [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        for candidates, err, rep in ex.map(process_site, _blog_feeds()):
            if candidates:
                out.extend(candidates)
            if err:
                errs.append(err)
            if rep:
                report.append(rep)
    _save_feed_cache(cache_path, cache)
    if debug:
        print(json.dumps({"errs": errs[:20], "sites": report[:20]}, ensure_ascii=False, indent=1))
    if not out:
        raise RuntimeError("blog RSS empty " + ",".join(errs[:10]))
    return out


SOURCES = {
    "github": lambda: gh_trending() + gh_search(),
    "hn": hn,
    "ai": ai_release,
    "linuxdo": linuxdo,
    "blog": blog,
}


def ssh(cmd: str, stdin: str | None = None) -> tuple[str, str]:
    import paramiko
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(VPS, username="root", key_filename=KEY, timeout=15)
    i, o, e = c.exec_command(cmd, timeout=90)
    if stdin is not None:
        i.write(stdin)
        i.channel.shutdown_write()
    out, err = o.read().decode(), e.read().decode()
    c.close()
    return out, err


def _readonly_db(db):
    conn = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def profile() -> dict:
    db_path = os.environ.get("PREFS_DB")
    if db_path and os.path.isfile(db_path):
        with _readonly_db(db_path) as conn:
            return prefs.profile(conn).get("recommend", {})
    if not VPS:
        return {}
    out, _ = ssh('. /etc/daily/api.env; curl -s -m 20 -H "Authorization: Bearer $DAILY_API_TOKEN" http://127.0.0.1:9090/api/profile')
    return json.loads(out).get("recommend", {})


def score(item: dict, keys: list[dict]) -> tuple[float, list[str]]:
    hay = " ".join([item["title"], item["summary"], item["author"], " ".join(item["tags"])]).lower()
    s, why = 0.0, []
    for k in keys:
        kk = k["key"].lower()
        if len(kk) < 2:
            continue
        if (k["scope"] in ("lang", "author") and (kk in [t.lower() for t in item["tags"]] or kk == item["author"].lower())) or (
            k["scope"] == "topic" and re.search(r"(?<![a-z0-9])" + re.escape(kk) + r"(?![a-z0-9])", hay)
        ):
            s += k["weight"]
            why.append(k["key"])
    return s, why


def popularity(i: dict) -> float:
    v = i.get("stars_today") or i.get("points") or i.get("upvotes") or i.get("likes") or i.get("stars") or 0
    return min(v, 5000) / 5000 * 0.04


def _item_id(item: dict) -> str:
    raw = str(item.get("item_id") or item.get("id") or "").strip()
    src = item.get("source")
    if src == "github" or raw.startswith(("github:", "gh:")):
        repo = re.match(r"^https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+)/?(?:[?#]|$)",
                        str(item.get("url") or ""), re.I)
        if repo:
            raw = "gh:repo/" + repo.group(1)
        elif raw.startswith(("github:trending/", "github:new/")):
            raw = "gh:repo/" + raw.split("/", 1)[1]
    if raw and ":" not in raw and src:
        raw = f"{src}:{raw}"
    return re.sub(r"[^A-Za-z0-9._:/@#+-]", "-", raw)[:200]


def _identity(item: dict):
    iid = _item_id(item)
    url = prefs.normalize_url(item.get("url") or "")
    if iid.startswith("gh:repo/"):
        iid = iid.lower()
    if url.startswith("https://github.com/"):
        url = url.lower()
    return iid, url


def _sites(item: dict) -> set[str]:
    host, _ = prefs.design_url_parts(item.get("url"))
    return {str(x).strip().casefold() for x in (host, item.get("author"), item.get("site")) if x}


def _filter_history(by_src: dict, date: str, output: Path) -> int:
    """先剔除 DB 和其他批次已占用的 ID、URL，返回今日剩余博客名额。"""
    recent = {}
    db = os.environ.get("PREFS_DB")
    if db and Path(db).is_file():
        with _readonly_db(db) as conn:
            recent = prefs.recent_pushed(conn, days=14)
    ids = {_identity({"item_id": x})[0] for x in recent.get("item_ids", ())}
    urls = {_identity({"url": x})[1] for x in recent.get("urls", ())}
    sites = set(recent.get("blog_recent_sites", ()))
    used = recent.get("blog_today_count", 0)
    today = datetime.date.fromisoformat(date)
    for path in sorted(output.parent.glob("items-public-*.json"), reverse=True):
        if path == output or ".status." in path.name:
            continue
        try:
            day = datetime.date.fromisoformat(path.name[len("items-public-"):][:10])
            if not 0 <= (today - day).days <= BLOG_SITE_COOLDOWN_DAYS:
                continue
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"skip history {path.name}: {exc}", file=sys.stderr)
            continue
        for item in (doc.get("items") if isinstance(doc, dict) else doc) or []:
            if not isinstance(item, dict):
                continue
            iid, url = _identity(item)
            if item.get("source") == "blog":
                sites.update(_sites(item))
                # 已入库或在多个文件里出现的同一篇只占用一个名额。
                if day == today and iid not in ids and url not in urls:
                    used += 1
            if iid:
                ids.add(iid)
            if url:
                urls.add(url)
    for src, items in by_src.items():
        fresh = []
        for item in items:
            iid, url = _identity(item)
            if iid in ids or url in urls or (src == "blog" and sites & _sites(item)):
                continue
            fresh.append(item)
            if iid:
                ids.add(iid)
            if url:
                urls.add(url)
        by_src[src] = fresh
    return max(0, BLOG_DAILY_CAP - used)


def select_blog(items: list[dict], rec: dict, limit: int = BLOG_TOTAL) -> list[dict]:
    """通过质量门槛后优先近 30 天新文，同站至多 1 篇。"""
    ex, xp = rec.get("exploit", []), rec.get("explore", [])
    for i in items:
        s, why = score(i, ex)
        xs, xwhy = score(i, xp)
        f = max(0.8, min(1.25, 1 + 0.1 * (s + 0.5 * xs)))
        i["blog_rank"] = round(i.get("think_score", 0) * f, 2)
        i["match"] = why or xwhy
    cutoff = datetime.datetime.now(SH) - datetime.timedelta(days=30)

    def order(item):
        pub = _parse_dt(item.get("published_at"))
        return (not pub or pub < cutoff, -item["blog_rank"])

    out, sites = [], set()
    for i in sorted(items, key=order):
        if len(out) >= min(limit, BLOG_TOTAL):
            break
        if i["blog_rank"] < BLOG_MIN_RANK or sites & _sites(i):
            continue
        sites.update(_sites(i))
        i["pick"] = "exploit"
        out.append(i)
    return out


def select(by_src: dict, rec: dict, blog_limit: int = BLOG_TOTAL) -> list[dict]:
    by_src = dict(by_src)
    blogs = select_blog(by_src.pop("blog", []), rec, blog_limit)
    return blogs + _select(by_src, rec, TOTAL - len(blogs))


def _select(by_src: dict, rec: dict, total: int) -> list[dict]:
    ex, xp = rec.get("exploit", []), rec.get("explore", [])
    n_explore = round(total * EXPLORE)
    cands = []
    for src, items in by_src.items():
        for i in items:
            s, why = score(i, ex)
            xs, xwhy = score(i, xp)
            i["_s"] = s + popularity(i)
            i["_x"] = xs
            i["match"] = why or xwhy
            cands.append(i)
    picked, cnt = [], {}

    def src_cap(s):
        return PER_SRC_CAP.get(s, PER_SRC)

    def take(i, kind):
        if cnt.get(i["source"], 0) >= src_cap(i["source"]) or i in picked:
            return False
        i["pick"] = kind
        picked.append(i)
        cnt[i["source"]] = cnt.get(i["source"], 0) + 1
        return True

    ranked = {s: sorted(v, key=lambda i: -i["_s"]) for s, v in by_src.items()}
    goal = total - n_explore
    while sum(1 for p in picked if p["pick"] == "exploit") < goal and any(ranked.values()):
        for s in list(ranked):
            while ranked[s] and not take(ranked[s].pop(0), "exploit"):
                pass
            if sum(1 for p in picked if p["pick"] == "exploit") >= goal:
                break
        ranked = {s: v for s, v in ranked.items() if v and cnt.get(s, 0) < src_cap(s)}

    rest = [i for i in cands if i not in picked]
    rest.sort(key=lambda i: (-i["_x"], -i["_s"]))
    for i in rest:
        if sum(1 for p in picked if p["pick"] == "explore") >= n_explore or len(picked) >= total:
            break
        if i["_x"] > 0 or i["_s"] < 0.05:
            take(i, "explore")
    for i in picked:
        i.pop("_s", None)
        i.pop("_x", None)
    return picked


def _positive_metric_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, int):
        return v if 0 < v <= 10**15 else None
    if not math.isfinite(v) or v <= 0 or v > 1e15:
        return None
    return int(v) if v.is_integer() else round(v, 1)


def _build_feed_payload(i: dict) -> dict:
    """透传来源原生热度指标与延伸信息，供信息流卡片按需渲染（纯文无图时不造占位）。"""
    raw_p = i.get("payload")
    payload = dict(raw_p) if isinstance(raw_p, dict) else {}
    raw_m = payload.get("metrics")
    src_m = raw_m if isinstance(raw_m, dict) else {}
    metrics = {}
    for mk in ("stars", "stars_today", "points", "comments", "likes", "reposts", "replies", "upvotes", "bookmarks", "views", "read_min", "word_count"):
        val = _positive_metric_num(src_m.get(mk))
        if val is None:
            v = i.get(mk)
            if mk == "reposts" and _positive_metric_num(v) is None:
                rt = src_m.get("retweets")
                v = rt if _positive_metric_num(rt) is not None else i.get("retweets")
            val = _positive_metric_num(v)
        if val is not None:
            metrics[mk] = val
    lang_raw = src_m.get("language") if isinstance(src_m.get("language"), str) else i.get("language")
    if isinstance(lang_raw, str) and lang_raw.strip():
        metrics["language"] = lang_raw.strip()[:40]
    if metrics:
        payload["metrics"] = metrics
    else:
        payload.pop("metrics", None)
    for tk, lim in (("via", 60), ("site", 120), ("discuss", 500), ("quote", 600)):
        val = payload.get(tk) if tk in payload else i.get(tk)
        if isinstance(val, str) and val.strip():
            payload[tk] = val.strip()[:lim]
        else:
            payload.pop(tk, None)
    for lk in ("bullets", "media"):
        val = payload.get(lk) if lk in payload else i.get(lk)
        if isinstance(val, list) and val:
            payload[lk] = val[:6]
        else:
            payload.pop(lk, None)
    raw_also = payload.get("also") if "also" in payload else i.get("also")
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


def to_feed_items(items: list[dict], date: str) -> list[dict]:
    """转换成持久内容池 feed_items 载荷（供 fallback 直接入库或给 Muse 加工）。"""
    out = []
    for i in items:
        src = i.get("source") or "news"
        ch = "blog" if src == "blog" else "news"
        base = 64.0 if src == "blog" else (58.0 if src == "ai" else 52.0)
        if i.get("points"):
            base += min(18.0, float(i["points"]) / 25.0)
        if i.get("stars_today"):
            base += min(18.0, float(i["stars_today"]) / 40.0)
        row = {
            "item_id": _item_id(i),
            "channel": ch,
            "source": src,
            "title": i["title"],
            "summary": i.get("summary_zh") or i.get("summary") or "",
            "url": i["url"],
            "author": i.get("author") or "",
            "topic": (i.get("match") or [src])[0],
            "tags": i.get("tags") or [],
            "base_score": round(min(92.0, base), 2),
            "published_at": i.get("published_at"),
            "date": date,
        }
        payload = _build_feed_payload(i)
        if payload:
            row["payload"] = payload
        out.append(row)
    return out


def push(items: list[dict], date: str, ingest_fallback: bool = False, batch: str | None = None):
    db_path = os.environ.get("PREFS_DB")
    if ingest_fallback and db_path:
        c = prefs.connect(db_path)
        try:
            return json.dumps(prefs.ingest_feed_items(c, to_feed_items(items, date)), ensure_ascii=False)
        finally:
            c.close()

    if not VPS:
        return "skipped (no DAILY_VPS)"

    sig = [{
        "source_type": i["source"], "action": "read", "item_id": i["id"][:200], "item_url": i["url"][:500],
        "title": i["title"], "topic": (i["match"] or [i["source"]])[0], "tags": i["tags"][:8],
        "author": i["author"] or None, "summary": i.get("summary") or None,
        "meta": {"candidate": True, "weight_factor": 0, "pick": i["pick"], "date": date, "batch": batch, "via": i.get("via", "")},
        "dedup_key": f"{i['source']}:read:cand-{batch or date}-{i['id'].split(':', 1)[1]}"[:240],
    } for i in items]
    for s in sig:
        if not s["author"]:
            s.pop("author")
        if not s["summary"]:
            s.pop("summary")
        s["item_id"] = re.sub(r"[^A-Za-z0-9._:/@#+-]", "-", s["item_id"])
        s["dedup_key"] = re.sub(r"\s", "-", s["dedup_key"])
    body = json.dumps({"signals": sig}, ensure_ascii=False)
    out, err = ssh('. /etc/daily/api.env; curl -s -m 30 -X POST -H "Authorization: Bearer $DAILY_API_TOKEN" -H "Content-Type: application/json" --data-binary @- http://127.0.0.1:9090/api/signals/batch', body)
    if ingest_fallback:
        fbody = json.dumps({"items": to_feed_items(items, date)}, ensure_ascii=False)
        out2, _ = ssh('. /etc/daily/api.env; curl -s -m 30 -X POST -H "Authorization: Bearer $DAILY_API_TOKEN" -H "Content-Type: application/json" --data-binary @- http://127.0.0.1:9090/api/feed/ingest', fbody)
        return (out.strip() or err.strip()) + " | feed=" + out2.strip()
    return out.strip() or err.strip()


def _batch_id(date, batch, now):
    if batch is None:
        return None
    if batch == "auto":
        return f"{date}T{now:%H}"
    if batch.startswith(date):
        batch = batch[len(date):]
    if re.fullmatch(r"T?(?:[01][0-9]|2[0-3])", batch):
        return date + "T" + batch.removeprefix("T")
    if not re.fullmatch(r"-?[a-z][a-z0-9_-]{0,31}", batch):
        raise ValueError("batch must be auto, HH, matching DATEThh or a short label such as am")
    return date + "-" + batch.removeprefix("-")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--batch", help="auto 为上海小时批次，也可指定 THH、YYYY-MM-DDTHH 或 am/pm")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--ingest-fallback", action="store_true", help="直接作为兜底入库持久内容池 feed_items")
    ap.add_argument("--out-dir", default=str(digests_root()))
    a = ap.parse_args()
    now = datetime.datetime.now(SH)
    try:
        date = datetime.date.fromisoformat(a.date).isoformat() if a.date else now.date().isoformat()
        batch = _batch_id(date, a.batch, now)
    except ValueError as exc:
        ap.error(str(exc))
    path = Path(a.out_dir) / f"items-public-{batch or date}.json"
    by_src, status = {}, {}
    for name, fn in SOURCES.items():
        t = time.time()
        try:
            got = fn()
            seen = {}
            for i in got:
                seen.setdefault(i["id"], i)
            by_src[name] = list(seen.values())
            status[name] = {"ok": True, "fetched": len(by_src[name])}
        except Exception as e:
            status[name] = {"ok": False, "skipped": True, "error": str(getattr(e, "code", "") or e)[:200]}
        status[name]["secs"] = round(time.time() - t, 1)

    try:
        rec = profile()
        prof_ok = bool(rec.get("exploit"))
    except Exception as e:
        rec, prof_ok = {}, False
        print("profile fail:", e, file=sys.stderr)

    # 选择和原子发布共用目录锁，重叠调度不会各自消费最后的名额。
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        remaining = _filter_history(by_src, date, path)
        picked = select(by_src, rec, remaining)
        for s in status:
            status[s]["picked"] = sum(1 for i in picked if i["source"] == s)
        doc = {
            "date": date, "issue": f"社区精选 {date}", "source": "公开来源抓取",
            "generated": datetime.datetime.now(SH).isoformat(timespec="seconds"),
            "profile_used": prof_ok, "status": status, "items": picked,
        }
        if batch:
            doc["batch"] = batch
        if picked or not path.exists():
            _write_json(path, doc)
    finally:
        os.close(fd)
    res = "skipped (--no-push)" if a.no_push else (
        push(picked, date, ingest_fallback=a.ingest_fallback, batch=batch) if picked else "nothing")
    print(json.dumps({
        "file": str(path), "profile_used": prof_ok, "total": len(picked),
        "blog_picked": status.get("blog", {}).get("picked", 0),
        "explore": sum(1 for i in picked if i["pick"] == "explore"),
        "status": status, "vps": res,
    }, ensure_ascii=False, indent=1))
    return 0 if any(v["ok"] for v in status.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
