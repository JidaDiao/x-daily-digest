#!/usr/bin/env python3
"""钥匙级偏好学习 v2（DiaoDaily Feed）。

钥匙维度：
  repo:owner/name · x:@账号 · sub:版块 · feed:源名 · site:域名 · kw:细分词
  design_site:<站点/App> · design_kind:<web|macos|app> · design_focus:<ix|ui|both> · design_tag:<标签>

核心升级：
1. 正负区分度更大：PENALTY_FLOOR=0.12（原 0.4），BOOST_CAP=0.65（原 0.30）。
2. 结构化原因分级（meta.reasons）：
   - author_mute（少推这作者/站）：作者/站点钥匙权重 2.5，单次即免门控强降权；
   - not_interested（不关心这方向）：细分 kw:/design_tag: 权重 1.5，单次即免门控生效；
   - no_info_gap / low_quality：对来源/作者惩罚，并进入偏好摘要供 Muse 避坑；
   - 正向理由（firsthand / useful_tool / deep_thinking / great_ux / great_ui / great_card）：额外加权。
3. 支持 unvote 撤销与同条目改票归并（collapse_vote_signals），避免撤销/改票残留脏惩罚。
4. 纳入轻量隐式信号（dwell / interact / open 正向，quick_skip 弱负且带门控防误伤）。
5. 精简 BROAD 黑名单，释放细分方向词（diffusion / quantization / gguf / benchmark / workflow 等）。
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

try:
    import design_synonyms as _dsyn
except ImportError:
    _here = os.path.dirname(os.path.abspath(__file__))
    if _here not in sys.path:
        sys.path.insert(0, _here)
    try:
        import design_synonyms as _dsyn
    except ImportError:
        _dsyn = None

BROAD = {
    "ai", "llm", "agent", "agents", "model", "models", "gpt",
    "open source", "图片视频音频",
    # 中文大话题 / 栏目名：不进 kw 惩罚
    "二次元", "二次元/acg", "acg", "动画", "anime", "vps", "中转站", "中转站/vps/自建",
    "中转/vps", "中转", "自建", "行业", "工具", "开源", "模型", "ai 模型",
    "typescript", "javascript", "python", "rust", "go", "java", "c++", "新闻", "设计",
    # 噪声 / 元标签
    "github", "gitlab", "web", "app", "macos", "news", "design", "own", "people", "thread",
    "repo", "status", "null", "true", "false", "http", "https", "www", "blog", "community",
    "ai_release", "official", "实测", "一手实测", "ai 模型与价格", "中转站/vps/网络封锁",
}
BRANDS = {
    "gpt", "openai", "anthropic", "claude", "gemini", "google", "deepmind", "nvidia",
    "deepseek", "qwen", "meta", "llama", "mistral", "xai", "grok", "kimi", "moonshot",
    "minimax", "chatgpt", "codex", "cursor", "apple", "microsoft", "copilot", "amazon",
    "aws", "huggingface", "hugging_face", "flux", "sora", "veo", "midjourney", "zhipu",
    "glm", "baidu", "ernie", "alibaba", "tencent", "hunyuan", "bytedance", "doubao",
    "ollama", "vllm", "comfyui", "perplexity", "stability", "runway", "kling",
}
BRAND_RE = re.compile(
    r"^(?:%s)(?:$|[-_.\d])" % "|".join(re.escape(b) for b in sorted(BRANDS, key=len, reverse=True))
)
FIRST_PARTY_RE = re.compile(
    r"openai|anthropic|deepmind|google|gemini|hf-blog|huggingface|nvidia|"
    r"meta\.com|ai\.meta|mistral|x\.ai|qwen|deepseek|microsoft|apple"
)
GENERIC_HOSTS = {
    "github.com", "x.com", "twitter.com", "reddit.com", "old.reddit.com",
    "huggingface.co", "news.ycombinator.com", "youtube.com", "youtu.be",
    "medium.com", "substack.com", "i.redd.it", "v.redd.it", "mobbin.com",
}

HALF_LIFE_DAYS = 30
KEY_CAP = 2.5
PENALTY_PER = 0.35
PENALTY_FLOOR = 0.12
BOOST_PER = 0.15
BOOST_CAP = 0.65
DISLIKE_WEIGHT = 0.85
TRASH_WEIGHT = 1.2
LIKE_WEIGHT = 1.0
IMPLICIT_ITEM_CAP = 1.05
MAX_DURATION_MS = 600_000
IMPLICIT_POSITIVE = ("dwell", "open", "interact")
IMPLICIT_ACTIONS = IMPLICIT_POSITIVE + ("quick_skip",)

# 结构化原因配置
DISLIKE_REASONS = {
    "no_info_gap": "没信息差/早知道",
    "low_quality": "太水/AI味",
    "not_interested": "不关心这方向",
    "author_mute": "少推这作者",
    # 设计页专属负原因
    "poor_repro": "复刻失真（仅隐藏，不降权原设计）",
    "generic": "太常规",
    "too_flashy": "太花哨/太AI",
    "weak_ux": "交互没新意",
    "style_mismatch": "风格不合",
}
LIKE_REASONS = {
    "firsthand": "一手实测",
    "useful_tool": "工具实用",
    "deep_thinking": "深度思考",
    # 设计页专属正原因
    "great_ux": "交互惊艳",
    "great_ui": "视觉高级",
    "great_motion": "微动效好",
    "great_card": "卡片好看",
    "great_color": "配色高级",
    "great_type": "排版好看",
    "great_layout": "版式舒服",
}

AUTHOR_PREFIXES = ("x:@", "site:", "feed:", "repo:", "design_site:", "hf:")
TOPIC_PREFIXES = ("kw:", "sub:", "design_tag:", "design_category:", "hffam:")

# 动作 → 学习侧（None = 不参与钥匙学习）
ACTION_SIDE = {
    "dislike": ("penalty", DISLIKE_WEIGHT),
    "unfav": ("penalty", TRASH_WEIGHT),
    "quick_skip": ("penalty", 0.18),
    "like": ("boost", LIKE_WEIGHT),
    "fav": ("boost", LIKE_WEIGHT),
    "star": ("boost", LIKE_WEIGHT),
    "bookmark": ("boost", LIKE_WEIGHT),
    "follow": ("boost", LIKE_WEIGHT),
    "upvote": ("boost", 0.7),
    "submit": ("boost", 0.8),
    "dwell": ("boost", 0.35),
    "interact": ("boost", 0.55),
    "open": ("boost", 0.42),
    # dismiss/skip/read/unvote/comment(单独处理)/rate(单独) → 见 signal_event
    "dismiss": None,
    "skip": None,
    "read": None,
    "unvote": None,
}

ANIME_MARKERS = ("二次元", "acg", "动画", "anime", "漫画", "声优")
ANDROID_MARKERS = ("安卓去广告", "android ad", "去广告")


def is_brand(term: str) -> bool:
    return bool(BRAND_RE.match(re.sub(r"\s+", "_", term.lower().strip())))


def gated(k: str) -> bool:
    """默认需 ≥2 条不同条目才惩罚的钥匙。"""
    return k.startswith(("kw:", "design_tag:")) or (
        k.startswith(("feed:", "site:")) and bool(FIRST_PARTY_RE.search(k))
    )


def _norm_kw(t: str) -> str | None:
    t = str(t).lower().strip()
    t = re.sub(r"\s+", "_", t)
    t = t.strip("_")
    if len(t) < 3 or t in BROAD or is_brand(t):
        return None
    if "/" in t and t.replace("_", " ") in BROAD:
        return None
    if t in {b.replace(" ", "_") for b in BROAD}:
        return None
    return t


def _norm_design_slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff._-]+", "-", (s or "").strip().lower()).strip("-")
    return s[:60]


def item_keys(card: dict) -> list[str]:
    """从卡片或信号行抽出钥匙列表（小写、排序、去重）。"""
    keys: set[str] = set()
    url = str(card.get("url") or card.get("item_url") or "")
    label = str(card.get("source_label") or "")
    source = str(card.get("source") or card.get("source_type") or "").lower()
    author = str(card.get("author") or card.get("handle") or "").strip()
    topic = str(card.get("topic") or "").strip()
    item_id = str(card.get("item_id") or card.get("id") or "")

    # 设计类条目钥匙
    is_design = source == "design" or item_id.startswith("design:") or topic.startswith("design:")
    if is_design:
        brand = author or str(card.get("title") or "").split("·")[0].strip()
        bs = _norm_design_slug(brand)
        if bs:
            keys.add(f"design_site:{bs}")
        kind = str(card.get("kind") or card.get("platform") or "").lower().strip()
        if not kind and topic.startswith("design:"):
            kind = topic.split(":", 1)[1].lower().strip()
        kind = {
            "ios": "app", "iphone": "app", "ipad": "app", "mobile": "app",
            "mac": "macos", "osx": "macos", "desktop": "macos",
        }.get(kind, kind)
        if kind in ("web", "macos", "app"):
            keys.add(f"design_kind:{kind}")
        focus = str(card.get("focus") or "").strip()
        if focus:
            fkey = focus.lower() if focus.isascii() else focus
            fmap = {"交互": "ix", "interaction": "ix", "界面": "ui", "visual": "ui", "兼具": "both"}.get(fkey, focus.lower())
            keys.add(f"design_focus:{fmap}")
        payload = card.get("payload") if isinstance(card.get("payload"), dict) else {}
        cat = str(card.get("category") or payload.get("category") or "").strip().lower().replace("-", "_").replace(" ", "_")
        if cat:
            if _dsyn is not None:
                cat = _dsyn.TYPE_TO_CATEGORY.get(cat, cat)
            keys.add(f"design_category:{cat}")

    m = re.match(r"^https?://github\.com/([\w.-]+)/([\w.-]+)", url, re.I)
    if m:
        keys.add(f"repo:{m.group(1)}/{m.group(2)}".lower())
    if not m and item_id.startswith("gh:repo/"):
        rest = item_id[len("gh:repo/"):]
        if "/" in rest:
            keys.add("repo:" + rest.lower())

    m = re.match(r"^https?://huggingface\.co/([\w.-]+)/([\w.-]+)", url, re.I)
    if m and source in ("hf", "huggingface"):
        keys.add(f"hf:{m.group(1)}".lower())
        keys.add(f"hffam:{m.group(1)}/{m.group(2).split('-')[0]}".lower())

    m = re.match(r"^X · @(\w+)", label, re.I)
    if m:
        keys.add(f"x:@{m.group(1)}".lower())
    elif not is_design and author and (
        source in ("news", "x", "") or item_id.startswith("x:") or "x.com/" in url or "twitter.com/" in url
    ):
        if re.match(r"^[\w.]{1,40}$", author) and (
            "x.com/" in url or "twitter.com/" in url or item_id.startswith("x:") or source in ("news", "x")
        ):
            keys.add(f"x:@{author}".lower())

    m = re.match(r"^r/(\w+)", label, re.I)
    if m:
        keys.add(f"sub:{m.group(1)}".lower())
    elif source in ("reddit",) and topic and re.match(r"^[\w]+$", topic):
        keys.add(f"sub:{topic}".lower())
    elif item_id.startswith("reddit:") or "reddit.com/r/" in url:
        m = re.search(r"reddit\.com/r/([\w]+)", url, re.I)
        if m:
            keys.add(f"sub:{m.group(1)}".lower())

    if source in ("rss", "blog", "ai") and (label or author):
        feed_name = label or author
        keys.add(f"feed:{feed_name.strip().lower()}")

    if source in ("hn", "rss", "linuxdo", "blog", "ai", "news") and url:
        try:
            h = (urlparse(url).hostname or "").lower()
            h = h[4:] if h.startswith("www.") else h
            if h and h not in GENERIC_HOSTS:
                keys.add(f"site:{h}")
        except ValueError:
            pass

    kws = list(card.get("keywords") or []) + list(card.get("entities") or [])
    tags = card.get("tags") or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = []
    for t in tags:
        t = str(t).strip()
        if not t:
            continue
        if t.startswith("topic:"):
            kws.append(t[6:])
        elif t.startswith("elem:"):
            if is_design:
                keys.add(f"design_tag:{t[5:].lower()}")
        elif t.startswith(("format:", "lang:", "src:", "pick:", "item_id:", "slot:", "design", "comment")):
            continue
        elif ":" in t:
            continue
        else:
            if is_design:
                ds = _norm_design_slug(t)
                if ds and len(ds) >= 2:
                    keys.add(f"design_tag:{ds}")
            else:
                kws.append(t)

    if topic and not topic.startswith(("design:", "page:")):
        kws.append(topic)

    for k in kws:
        nk = _norm_kw(k)
        if nk:
            keys.add("kw:" + nk)

    return sorted(keys)


def strengths(events: list[dict], overrides: dict, now_ms: float, gate: bool = False) -> dict:
    """计算钥匙衰减强度。

    支持：
    - event["ungated_keys"]：特定钥匙集合免门控（例如 author_mute / not_interested 单次即生效）
    - event["require_gate_keys"]：强制要求 ≥2 门控（例如 quick_skip 防误伤）
    - event["key_weights"]：对特定钥匙使用原因分级权重
    """
    out: dict[str, float] = {}
    seen: dict[str, set] = {}
    if gate:
        for n, e in enumerate(events):
            if (now_ms - e["at"]) / 864e5 <= HALF_LIFE_DAYS:
                for k in e.get("keys") or []:
                    if not (overrides.get(k) and e["at"] <= overrides[k]):
                        seen.setdefault(k, set()).add(e.get("id") or n)

    for e in events:
        ungated_keys = set(e.get("ungated_keys") or ())
        req_gate_keys = set(e.get("require_gate_keys") or ())
        kw_map = e.get("key_weights") or {}
        decay = 0.5 ** (max(0.0, (now_ms - e["at"]) / 864e5) / HALF_LIFE_DAYS)
        for k in e.get("keys") or []:
            if overrides.get(k) and e["at"] <= overrides[k]:
                continue
            if gate:
                if k.startswith("kw:") and is_brand(k[3:]):
                    continue
                need_gate = (k in req_gate_keys) or (gated(k) and k not in ungated_keys)
                if need_gate and len(seen.get(k, ())) < 2:
                    continue
            w = float(kw_map.get(k, e.get("weight", 1.0)))
            out[k] = out.get(k, 0.0) + w * decay
    return {k: min(KEY_CAP, v) for k, v in out.items()}


class Feedback:
    def __init__(self, data: dict | None, now_ms: float):
        data = data or {}
        ov = data.get("overrides") or {}
        self.trashed_ids = {e["id"] for e in data.get("trashed") or []}
        neg = (data.get("trashed") or []) + (data.get("disliked") or [])
        self.penalty = strengths(neg, ov, now_ms, gate=True)
        self.boost = strengths(
            data.get("liked") or [],
            {k[1:]: v for k, v in ov.items() if k.startswith("+")},
            now_ms,
        )
        self.overrides = ov
        self.now_ms = now_ms

    @classmethod
    def from_events(cls, liked, disliked, trashed, overrides, now_ms):
        return cls({"liked": liked, "disliked": disliked, "trashed": trashed, "overrides": overrides}, now_ms)

    def factor(self, keys: list[str]) -> float:
        p = sum(self.penalty.get(k, 0) for k in keys)
        b = sum(self.boost.get(k, 0) for k in keys)
        return round(max(PENALTY_FLOOR, 1 - PENALTY_PER * p) * (1 + min(BOOST_CAP, BOOST_PER * b)), 4)

    def why(self, keys: list[str], n: int = 2) -> list[str]:
        b = sorted((k for k in keys if self.boost.get(k)), key=lambda k: -self.boost[k])
        p = sorted((k for k in keys if self.penalty.get(k)), key=lambda k: -self.penalty[k])
        return (b or p)[:n]


def _ts_ms(v) -> float:
    if v is None:
        return datetime.now(timezone.utc).timestamp() * 1000
    if isinstance(v, (int, float)):
        return float(v) if v > 1e12 else float(v) * 1000
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp() * 1000


def signal_to_card(row) -> dict:
    """sqlite Row / dict → item_keys 用的卡片。"""
    r = dict(row)
    tags = r.get("tags") or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = []
    meta = _parse_meta(r)
    st = (r.get("source_type") or "").lower()
    author = r.get("author") or ""
    url = r.get("item_url") or r.get("url") or ""
    topic = r.get("topic") or ""
    label = ""
    if st == "news" or (url and ("x.com/" in url or "twitter.com/" in url)):
        if author:
            label = f"X · @{author}"
    elif st == "reddit":
        sub = topic if topic and re.match(r"^[\w]+$", topic) else ""
        if not sub:
            for t in tags:
                if str(t).startswith("topic:") and re.match(r"^[\w]+$", str(t)[6:]):
                    sub = str(t)[6:]
                    break
        if sub:
            label = f"r/{sub}"
    elif st in ("blog", "ai") and author:
        label = author

    source = {
        "news": "news", "github": "github", "hf": "hf", "hn": "hn",
        "reddit": "reddit", "linuxdo": "linuxdo", "design": "design",
        "blog": "blog", "ai": "ai",
    }.get(st, st)

    return {
        "url": url,
        "item_url": url,
        "item_id": r.get("item_id") or r.get("id") or "",
        "id": r.get("item_id") or r.get("id") or "",
        "source": source,
        "source_type": st,
        "source_label": label,
        "author": author,
        "handle": author,
        "topic": topic,
        "tags": tags,
        "title": r.get("title") or "",
        "kind": meta.get("kind") or r.get("kind") or "",
        "focus": meta.get("focus") or r.get("focus") or "",
        "category": meta.get("category") or r.get("category") or "",
        "entities": meta.get("entities") or r.get("entities") or [],
        "keywords": [],
    }


def _parse_meta(r: dict) -> dict:
    meta = r.get("meta") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            return {}
    return meta if isinstance(meta, dict) else {}


def bounded_metric(value, maximum: int) -> int | float | None:
    """浏览器上报和历史信号共用。缺失或非法数值不等同于实测 0。"""
    if type(value) not in (int, float) or (isinstance(value, float) and not math.isfinite(value)):
        return None
    return max(0, min(maximum, value))


def _implicit_weight(action: str, meta: dict) -> float:
    """单个隐式信号的原始权重，方向由 ACTION_SIDE 决定。"""
    if action == "dwell":
        ms = bounded_metric(meta.get("dwell_ms"), MAX_DURATION_MS)
        if ms is None:
            return ACTION_SIDE[action][1]
        if ms < 4000:
            weight = 0.15
        elif ms < 8000:
            weight = 0.25 + 0.13 * (ms - 4000) / 4000
        elif ms < 18000:
            weight = 0.38 + 0.20 * (ms - 8000) / 10000
        elif ms < 45000:
            weight = 0.58 + 0.20 * (ms - 18000) / 27000
        else:
            weight = 0.78
        if (bounded_metric(meta.get("scroll_depth"), 1) or 0) >= 0.5:
            weight += 0.08
        return min(0.82, weight)
    if action == "open":
        ms = bounded_metric(meta.get("external_ms"), MAX_DURATION_MS)
        if ms is not None and ms >= 8000:
            return 0.62 + 0.18 * min(1, (ms - 8000) / 52000)
    if action == "interact":
        tool = meta.get("tool")
        if tool in ("expand_summary", "expand_note", "zoom_image", "card_scroll", "detail_click"):
            return 0.32
        if tool in ("copy_ai", "palette_copy"):
            return 0.82
    return ACTION_SIDE[action][1]


def _apply_reasons(side: str, keys: list[str], base_weight: float, reasons: list[str]) -> tuple[dict[str, float], set[str]]:
    """根据结构化 reasons 细化每个钥匙权重，并标记免门控钥匙。"""
    key_weights: dict[str, float] = {k: base_weight for k in keys}
    ungated: set[str] = set()
    if not reasons:
        return key_weights, ungated

    author_keys = [k for k in keys if k.startswith(AUTHOR_PREFIXES)]
    topic_keys = [k for k in keys if k.startswith(TOPIC_PREFIXES)]
    design_style_keys = [k for k in keys if k.startswith(("design_site:", "design_tag:", "design_kind:", "design_focus:", "design_category:"))]

    if side in ("disliked", "trashed"):
        for r in reasons:
            if r == "author_mute":
                for k in author_keys:
                    key_weights[k] = max(key_weights.get(k, base_weight), 2.5)
                    ungated.add(k)
            elif r == "not_interested":
                for k in topic_keys:
                    key_weights[k] = max(key_weights.get(k, base_weight), 1.5)
                    ungated.add(k)
            elif r == "no_info_gap":
                for k in author_keys:
                    key_weights[k] = max(key_weights.get(k, base_weight), 1.0)
            elif r == "low_quality":
                for k in author_keys:
                    key_weights[k] = max(key_weights.get(k, base_weight), 1.2)
            elif r in ("generic", "too_flashy", "weak_ux", "style_mismatch"):
                for k in design_style_keys:
                    key_weights[k] = max(key_weights.get(k, base_weight), 1.2)
                    ungated.add(k)
    elif side == "liked":
        for r in reasons:
            if r in LIKE_REASONS:
                for k in keys:
                    key_weights[k] = key_weights.get(k, base_weight) + 0.4
    return key_weights, ungated


def collapse_vote_signals(rows) -> list[dict]:
    """归并按时间排序的原始 signals：
    - like/dislike/unvote 按 item_id 仅保留最新；如果最新是 unvote，清除该 item_id 的投票（及其 vote_reasons）
    - 改票方向（like <-> dislike）或 meta 显式传 "reasons"（含 []）时直接覆盖/清空 vote_reasons
    - rate 与 vote_reasons 彻底分离（独立维护 rate_reasons_by_item）
    - comment 纳入归并：若同 item_id 已有 like/dislike/unvote 记录，则 comment 不再产生独立赞踩权重
    - fav/unfav 按 item_id 仅保留最新。正互动取消之前的 quick_skip
    - 隐式正向按 (item_id, action) 留最新一条，显式票优先，其余按单条上限分配权重
    """
    raw = [dict(r) for r in rows]
    latest_vote_idx: dict[str, int] = {}
    latest_vote_action: dict[str, str] = {}
    prev_vote_action: dict[str, str] = {}
    active_vote: dict[str, str | None] = {}
    latest_fav_idx: dict[str, int] = {}
    latest_rate_idx: dict[str, int] = {}
    prev_rate_pol: dict[str, str] = {}
    latest_comment_vote_idx: dict[str, int] = {}
    latest_positive: dict[str, dict[str, int]] = {}
    latest_skip: dict[str, int] = {}
    vote_reasons_by_item: dict[str, list[str]] = {}
    rate_reasons_by_item: dict[str, list[str]] = {}

    for idx, r in enumerate(raw):
        meta = _parse_meta(r)
        if meta.get("test"):
            continue
        iid = r.get("item_id")
        act = r.get("action")
        if act in IMPLICIT_ACTIONS:
            r["meta"] = meta  # 同一行后续归并、计分和生成简报时复用解析结果
        if not iid:
            continue
        if act in IMPLICIT_POSITIVE or act in ("like", "fav") or (act == "rate" and (r.get("value") or 0) >= 4):
            latest_skip.pop(iid, None)
        if act in ("like", "dislike", "unvote"):
            if act == "unvote":
                t_all = meta.get("target") == "all"
                clear_vote = t_all or meta.get("target") != "rate"
                if t_all or meta.get("target") == "rate" or not active_vote.get(iid):
                    latest_rate_idx.pop(iid, None)
                    rate_reasons_by_item.pop(iid, None)
                    prev_rate_pol.pop(iid, None)
                if clear_vote:
                    latest_vote_idx[iid] = idx
                    latest_vote_action[iid] = act
                    vote_reasons_by_item.pop(iid, None)
                    active_vote[iid] = None
                    prev_vote_action[iid] = "unvote"
            else:
                latest_vote_idx[iid] = idx
                latest_vote_action[iid] = act
                if prev_vote_action.get(iid) and prev_vote_action[iid] != act:
                    vote_reasons_by_item.pop(iid, None)
                if "reasons" in meta:
                    vote_reasons_by_item[iid] = [
                        str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()
                    ]
                active_vote[iid] = act
                prev_vote_action[iid] = act
        elif act in ("fav", "unfav"):
            latest_fav_idx[iid] = idx
        elif act == "rate":
            latest_rate_idx[iid] = idx
            val = r.get("value")
            pol = "neg" if (val is not None and val <= 2) else ("pos" if (val is not None and val >= 4) else "neu")
            if prev_rate_pol.get(iid) and prev_rate_pol[iid] != pol:
                rate_reasons_by_item.pop(iid, None)
            prev_rate_pol[iid] = pol
            if "reasons" in meta:
                rate_reasons_by_item[iid] = [
                    str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()
                ]
        elif act == "comment":
            if meta.get("vote") in ("like", "dislike") or meta.get("reasons"):
                latest_comment_vote_idx[iid] = idx
        elif act in IMPLICIT_POSITIVE:
            latest_positive.setdefault(iid, {})[act] = idx
        elif act == "quick_skip":
            latest_skip[iid] = idx

    # 等撤票和改票全部处理完再决定是否计分。权重只放在内存行上，不信任客户端 meta。
    implicit_weights: dict[int, float] = {}
    for iid, indices in latest_positive.items():
        fav_idx = latest_fav_idx.get(iid)
        if active_vote.get(iid) or prev_rate_pol.get(iid) in ("neg", "pos"):
            continue
        if fav_idx is not None and raw[fav_idx]["action"] == "fav":
            continue
        weighted = [(_implicit_weight(act, raw[i]["meta"]), i) for act, i in indices.items()]
        remaining = IMPLICIT_ITEM_CAP
        for rank, (weight, i) in enumerate(sorted(weighted, reverse=True)):
            implicit_weights[i] = min(remaining, weight if rank == 0 else 0.4 * weight)
            remaining -= implicit_weights[i]

    kept: list[dict] = []
    for idx, r in enumerate(raw):
        meta = _parse_meta(r)
        if meta.get("test"):
            continue
        iid = r.get("item_id")
        act = r.get("action")
        if iid:
            if act in ("like", "dislike", "unvote"):
                if latest_vote_idx.get(iid) != idx or act == "unvote":
                    continue
                if "reasons" not in meta and vote_reasons_by_item.get(iid):
                    r["meta"] = {**meta, "reasons": list(vote_reasons_by_item[iid])}
            elif act in ("fav", "unfav") and latest_fav_idx.get(iid) != idx:
                continue
            elif act == "rate":
                if latest_rate_idx.get(iid) != idx:
                    continue
                if "reasons" not in meta and rate_reasons_by_item.get(iid):
                    r["meta"] = {**meta, "reasons": list(rate_reasons_by_item[iid])}
            elif act == "comment":
                if iid in latest_vote_idx:
                    new_meta = {k: v for k, v in meta.items() if k != "reasons"}
                    new_meta["_vote_superseded"] = True
                    final_vote = latest_vote_action.get(iid)
                    new_meta["vote"] = final_vote if final_vote in ("like", "dislike") else None
                    r["meta"] = new_meta
                elif latest_comment_vote_idx.get(iid) is not None and latest_comment_vote_idx[iid] != idx:
                    new_meta = {k: v for k, v in meta.items() if k != "reasons"}
                    new_meta["_vote_superseded"] = True
                    r["meta"] = new_meta
            elif act in IMPLICIT_POSITIVE:
                if idx not in implicit_weights:
                    continue
                r["_implicit_weight"] = implicit_weights[idx]
            elif act == "quick_skip" and latest_skip.get(iid) != idx:
                continue
        kept.append(r)
    return kept


def signal_event(row) -> tuple[str, dict] | None:
    """一条信号 → ('liked'|'disliked'|'trashed', event) 或 None（不参与学习）。"""
    r = dict(row)
    action = r.get("action")
    meta = _parse_meta(r)
    if meta.get("test") or meta.get("_vote_superseded"):
        return None

    side_w = ACTION_SIDE.get(action, None)
    weight = None
    side = None
    # 原因加权只用于显式反馈，避免历史记录中的原因绕过隐式信号上限。
    reasons = [] if action in IMPLICIT_ACTIONS else [
        str(x).strip() for x in (meta.get("reasons") or []) if str(x).strip()
    ]
    # 仅标记「复刻失真」时只隐藏该卡片，绝不降权原站点/标签/品类偏好
    if action == "dislike" and reasons and set(reasons) == {"poor_repro"}:
        return None
    if action == "comment" and meta.get("vote") != "like" and reasons and set(reasons) == {"poor_repro"}:
        return None

    if action == "rate":
        val = r.get("value")
        if val is None:
            return None
        if val <= 2:
            side, weight = "disliked", DISLIKE_WEIGHT
        elif val >= 4:
            side, weight = "liked", LIKE_WEIGHT
        else:
            return None
    elif action == "comment":
        vote = meta.get("vote")
        if vote == "dislike":
            side, weight = "disliked", DISLIKE_WEIGHT
        elif vote == "like":
            side, weight = "liked", LIKE_WEIGHT
        elif reasons:
            # 允许仅传 reasons 的补充注释
            if any(x in DISLIKE_REASONS for x in reasons):
                side, weight = "disliked", DISLIKE_WEIGHT
            elif any(x in LIKE_REASONS for x in reasons):
                side, weight = "liked", LIKE_WEIGHT
            else:
                return None
        else:
            return None
    elif side_w is None:
        return None
    else:
        side_name, weight = side_w
        side = {"penalty": "disliked", "boost": "liked"}[side_name]
        if action == "unfav":
            side = "trashed"
        elif action in IMPLICIT_ACTIONS:
            weight = r["_implicit_weight"] if "_implicit_weight" in r else _implicit_weight(action, meta)
            if not weight:
                return None

    card = signal_to_card(r)
    keys = item_keys(card)
    if not keys:
        return None

    key_weights, ungated = _apply_reasons(side, keys, float(weight), reasons)
    require_gate = set(keys) if action == "quick_skip" else set()
    eid = r.get("item_id") or f"sig:{r.get('id')}"
    at = _ts_ms(r.get("occurred_at") or r.get("ts"))
    return side, {
        "id": eid,
        "at": at,
        "keys": keys,
        "weight": weight,
        "key_weights": key_weights,
        "ungated_keys": sorted(ungated),
        "require_gate_keys": sorted(require_gate),
        "reasons": reasons,
        "action": action,
        "signal_id": r.get("id"),
    }


def card_markers_hit(card: dict, markers: tuple[str, ...]) -> bool:
    blob = " ".join([
        str(card.get("topic") or ""),
        str(card.get("title") or ""),
        str(card.get("summary") or ""),
        " ".join(str(t) for t in (card.get("tags") or [])),
    ]).lower()
    return any(m.lower() in blob for m in markers)
