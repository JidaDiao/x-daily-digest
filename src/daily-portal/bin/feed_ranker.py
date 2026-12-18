#!/usr/bin/env python3
"""DiaoDaily Feed 实时在线推荐与打散引擎（毫秒级、零 LLM 消耗）。

职责：
1. 从 prefs.db.feed_items 优先召回未刷（seen_count=0）条目，耗尽时支持高分遗珠平滑续流；
2. 结合 Muse 离线语义分 / base_score × 平滑时效衰减 × learning.py v2 实时钥匙因子；
3. 已经点过 dislike 的条目彻底不再推荐；
4. 滑动窗口多样性打散（作者/事件聚类冷却 + 全频道资讯/设计/博客节奏编排 + 15% 探索位）。
"""
from __future__ import annotations

import datetime
import json
import math
import os
import sys
from collections import Counter, deque

try:
    import design_synonyms
    import prefs
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import design_synonyms
    import prefs

SH = datetime.timezone(datetime.timedelta(hours=8))
HALF_LIFE_HOURS = {"news": 36.0, "blog": 168.0, "design": 336.0}


def _parse_iso(v: str | None) -> datetime.datetime | None:
    if not v:
        return None
    try:
        d = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=SH)
    except ValueError:
        return None


def _safe_float(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (ValueError, TypeError):
        return None
    return f if math.isfinite(f) else None


def _single_composite(ms: dict) -> float | None:
    if not isinstance(ms, dict) or not ms:
        return None
    if "composite" in ms:
        comp = _safe_float(ms.get("composite"))
        if comp is not None:
            return round(max(0.0, min(100.0, comp)), 2)
    ig = _safe_float(ms.get("info_gap"))
    ac = _safe_float(ms.get("actionability"))
    rl = _safe_float(ms.get("relevance"))
    if ig is None and ac is None and rl is None:
        return None
    val = 0.38 * (5.0 if ig is None else ig) + 0.34 * (5.0 if ac is None else ac) + 0.28 * (5.0 if rl is None else rl)
    return round(max(0.0, min(100.0, val * 10.0)), 2)


def _muse_composite(ms: dict) -> float | None:
    if not isinstance(ms, dict) or not ms:
        return None
    m_val = _single_composite(ms)
    g_raw = _safe_float(ms.get("grok_composite"))
    g_val = round(max(0.0, min(100.0, g_raw)), 2) if g_raw is not None else _single_composite(ms.get("grok_scores") or {})
    if m_val is not None and g_val is not None:
        return round(0.5 * m_val + 0.5 * g_val, 2)
    return m_val if m_val is not None else g_val


def _design_category(r, tags: list[str], payload: dict) -> str | None:
    if r["channel"] != "design":
        return None
    return design_synonyms.normalize_category(
        payload.get("category"),
        f"{r['title']} {r['summary'] or ''} {' '.join(str(t) for t in tags)}",
    )


def _row_to_item(r, state: dict, kf_info: dict, final_score: float, explore: bool = False, seen_replay: bool = False) -> dict:
    tags = json.loads(r["tags"] or "[]")
    entities = json.loads(r["entities"] or "[]")
    ms = json.loads(r["muse_scores"] or "{}")
    payload = json.loads(r["payload"] or "{}")
    cat = _design_category(r, tags, payload)
    item = {
        "item_id": r["item_id"],
        "channel": r["channel"],
        "source": r["source"],
        "kind": r["kind"],
        "focus": r["focus"],
        "title": r["title"],
        "summary": r["summary"] or "",
        "url": r["url"] or "",
        "author": r["author"] or "",
        "topic": r["topic"] or "",
        "tags": tags,
        "entities": entities,
        "event_cluster": r["event_cluster"],
        "base_score": r["base_score"],
        "muse_scores": ms,
        "payload": payload,
        "published_at": r["published_at"],
        "ingested_at": r["ingested_at"],
        "date": r["date"],
        "seen_count": int(r["seen_count"] or 0),
        "max_dwell_ms": int(r["max_dwell_ms"] or 0),
        "score": round(final_score, 2),
        "key_factor": kf_info["factor"],
        "key_why": kf_info["why"],
        "explore": explore,
        "seen_replay": seen_replay,
        "state": state,
    }
    if cat:
        item["category"] = cat
    return item


def _score_row(r, c, fb, now_utc: datetime.datetime, rules, category, tags) -> tuple[float, dict, bool]:
    entities = json.loads(r["entities"] or "[]")
    ms = json.loads(r["muse_scores"] or "{}")
    card = {
        "item_id": r["item_id"],
        "id": r["item_id"],
        "url": r["url"] or "",
        "source": r["source"],
        "source_type": "news" if r["channel"] == "news" else r["channel"],
        "author": r["author"] or "",
        "handle": r["author"] or "",
        "topic": r["topic"] or "",
        "tags": tags,
        "entities": entities,
        "title": r["title"],
        "summary": r["summary"] or "",
        "kind": r["kind"] or "",
        "focus": r["focus"] or "",
        "category": category or "",
    }
    kf = prefs.item_factor(c, card, fb=fb, rules=rules)
    muse_s = _muse_composite(ms)
    base = (0.7 * muse_s + 0.3 * float(r["base_score"])) if muse_s is not None else float(r["base_score"])
    pub = _parse_iso(r["published_at"]) or _parse_iso(r["ingested_at"]) or now_utc
    age_h = max(0.0, (now_utc - pub.astimezone(datetime.timezone.utc)).total_seconds() / 3600.0)
    hl = HALF_LIFE_HOURS.get(r["channel"], 48.0)
    fresh = 0.35 + 0.65 * (0.5 ** (age_h / hl))

    # 轻量探索候选：此前未被偏好明显定性（factor 接近 1）且本身底分过关
    is_explore = (0.95 <= kf["factor"] <= 1.05) and base >= 50.0 and age_h <= hl * 2
    final = base * fresh * kf["factor"]
    return final, kf, is_explore


def _design_sources(item: dict) -> set[str]:
    if item.get("channel") != "design":
        return set()
    host, _ = prefs.design_url_parts(item.get("url"))
    source = (item.get("source") or "").strip().lower()
    author = (item.get("author") or "").strip().lower()
    return {key for key in (host, author, source if source != "design" else "") if key}


def _interleave_and_diversify(candidates: list[dict], channel: str, limit: int, previous=()) -> list[dict]:
    """滑动窗口多样性打散 + all 频道节奏编排（每 2~3 条资讯穿插 1 条设计，穿插精选博客）。"""
    if not candidates or limit <= 0:
        return []

    pool = sorted(candidates, key=lambda x: -x["score"])
    picked: list[dict] = []
    recent_authors: deque[str] = deque(maxlen=3)
    recent_clusters: deque[str] = deque(maxlen=4)
    recent_categories: deque[str] = deque(maxlen=2)
    recent_design_kinds: deque[str] = deque(maxlen=2)

    def design_kind(it):
        return (it.get("kind") or "").strip().lower()

    for it in previous:
        if it.get("channel") == "design":
            recent_design_kinds.append(design_kind(it))
    design_counts = Counter(key for it in previous for key in _design_sources(it))
    last_sources = _design_sources(previous[-1]) if previous else set()

    def within_source_cap(it):
        keys = _design_sources(it)
        return not (keys & last_sources) and all(design_counts[key] < 2 for key in keys)

    def can_take(it: dict, check_cat: bool = True, check_kind: bool = True) -> bool:
        a = (it.get("author") or "").strip().lower()
        cl = (it.get("event_cluster") or "").strip().lower()
        cat = (it.get("category") or "").strip().lower()
        if a and a in recent_authors:
            return False
        if cl and cl in recent_clusters:
            return False
        if it["channel"] == "design":
            if check_cat and cat and cat in recent_categories:
                return False
            if check_kind and len(recent_design_kinds) == 2:
                repeated = recent_design_kinds[0]
                if repeated and repeated == recent_design_kinds[1] == design_kind(it):
                    return False
        return within_source_cap(it)

    def choose(target, explore):
        group = [it for it in pool if it["channel"] == target] if target else pool
        # 同一平台约束下优先探索。先放宽品类，常规候选也无法打散时才放宽平台。
        groups = ([it for it in group if it.get("_explore_cand")], group) if explore else (group,)
        for check_kind in (True, False):
            for options in groups:
                for check_cat in (True, False):
                    for it in options:
                        if can_take(it, check_cat, check_kind):
                            return it
        return None

    def accept(it: dict, *, explore=False):
        nonlocal last_sources, explore_used
        if it["channel"] == "design":
            recent_design_kinds.append(design_kind(it))
        last_sources = _design_sources(it)
        design_counts.update(last_sources)
        pool.remove(it)
        if explore and it.get("_explore_cand"):
            it = {**it, "explore": True}
            explore_used += 1
        picked.append(it)
        a = (it.get("author") or "").strip().lower()
        cl = (it.get("event_cluster") or "").strip().lower()
        cat = (it.get("category") or "").strip().lower()
        if a:
            recent_authors.append(a)
        if cl:
            recent_clusters.append(cl)
        if it.get("channel") == "design" and cat:
            recent_categories.append(cat)

    # 目标节奏（仅 channel == 'all'）：0,1=news/blog, 2=design, 3,4=news/blog, 5=design...
    explore_budget = max(1, round(limit * 0.15)) if limit >= 5 else 0
    explore_used = 0

    for slot in range(limit):
        if not pool:
            break
        want_channel = None
        if channel == "all":
            if slot % 3 == 2:
                want_channel = "design"
            elif slot == 1:
                # 尽早自然穿插 1 篇近期精选博客（若有高分未读）
                if any(x["channel"] == "blog" for x in pool):
                    want_channel = "blog"

        explore = explore_used < explore_budget and slot % 5 == 4
        chosen = choose(want_channel, explore)
        if chosen is None:
            # 目标频道没有合适的卡时，按常规位补齐，不消耗探索预算。
            explore = False
            if want_channel:
                chosen = choose(None, explore)
        if chosen is None:
            # 最后才放宽作者和事件冷却，来源限制始终有效。
            chosen = next((it for it in pool if within_source_cap(it)), None)
        if chosen is None:
            break
        accept(chosen, explore=explore)

    for it in picked:
        it.pop("_explore_cand", None)
    return picked


CHANNEL_LIMITS = {"news": 360, "design": 180, "blog": 120}


def _filters(channel, category):
    ch = channel if channel in CHANNEL_LIMITS else "all"
    if ch != "design" or not category or str(category).strip().lower() in ("", "all"):
        return ch, None
    raw = str(category).strip().lower().replace("-", "_").replace(" ", "_")
    return ch, design_synonyms.TYPE_TO_CATEGORY.get(raw, raw)


def _blocked(state):
    return (state.get("vote") == "dislike"
            or (state.get("rating") is not None and float(state["rating"]) <= 2))


def peek_feed(c, channel="all", exclude_ids=None, category=None, since=None):
    """按入库时间探测未读项。只读取索引、曝光和有效投票，不打分或加载演示内容。"""
    ch, cat = _filters(channel, category)
    result = {"channel": ch, "unseen_count": 0, "latest_ingested_at": None}
    if cat and cat not in design_synonyms.CATEGORIES:
        return result
    fields = "f.item_id, f.ingested_at"
    index = ""
    if cat:
        index = "INDEXED BY fi_design_category"
        fields += f", {prefs.DESIGN_CATEGORY_SQL} AS category, f.channel, f.title, f.summary, f.tags"
    sql = f"""SELECT {fields} FROM feed_items f {index}
              LEFT JOIN user_impressions u ON u.item_id=f.item_id
              WHERE f.status='active' AND coalesce(u.seen_count,0)=0"""
    args = []
    if cat:
        sql += " AND f.channel='design'"
    elif ch != "all":
        sql += " AND f.channel=?"
        args.append(ch)
    else:
        sql += " AND f.channel IN ('news','design','blog')"
    if since:
        dt = _parse_iso(since)
        if not dt:
            raise ValueError("since")
        sql += " AND f.ingested_at>?"
        args.append(dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    excluded = set(exclude_ids or ())
    cursor = c.execute(sql, args)
    while rows := cursor.fetchmany(600):
        candidates = {}
        for r in rows:
            if r["item_id"] in excluded:
                continue
            if cat and r["category"] != cat:
                # 旧数据可能缺少显式分类，复用与排序相同的标题/标签推断。
                if _design_category(r, json.loads(r["tags"] or "[]"), {"category": r["category"]}) != cat:
                    continue
            candidates[r["item_id"]] = r["ingested_at"]
        if not candidates:
            continue
        states = prefs.get_item_states(c, list(candidates), votes_only=True)
        for iid, ts in candidates.items():
            if not _blocked(states.get(iid, {})):
                result["unseen_count"] += 1
                result["latest_ingested_at"] = max(result["latest_ingested_at"] or "", ts)
    return result


def rank_feed(
    c,
    channel: str = "all",
    limit: int = 8,
    exclude_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    include_seen: bool = False,
    category: str | None = None,
    asof: datetime.datetime | None = None,
) -> dict:
    """实时推荐流排序出口。"""
    ch, cat_filter = _filters(channel, category)
    limit = max(1, min(30, int(limit)))
    now_utc = asof or datetime.datetime.now(datetime.timezone.utc)
    if cat_filter and cat_filter not in design_synonyms.CATEGORIES:
        return {"channel": ch, "items": [], "has_more": False, "unseen_remaining": 0, "generated_at": prefs.now()}

    # 在每个分支 LIMIT 之前排除长会话已加载项，避免一个频道占满整个窗口。
    scan_limit = 2000 if cat_filter else 600
    windows = CHANNEL_LIMITS if ch == "all" else {ch: scan_limit}
    # 仅对最终入选的卡片取 payload，避免分类召回时同时驻留上千段 demo 和视频。
    sql = f"""SELECT f.item_id, f.channel, f.source, f.kind, f.focus, f.title, f.summary,
                    f.url, f.author, f.topic, f.tags, f.entities, f.event_cluster, f.base_score,
                    f.muse_scores, f.published_at, f.ingested_at, f.date,
                    CASE WHEN f.channel='design' THEN {prefs.DESIGN_CATEGORY_SQL} END AS category,
                    coalesce(u.seen_count,0) AS seen_count,
                    coalesce(u.max_dwell_ms,0) AS max_dwell_ms
             FROM feed_items f LEFT JOIN user_impressions u ON u.item_id=f.item_id
             WHERE f.channel=? AND f.status='active'"""
    if not include_seen:
        sql += " AND coalesce(u.seen_count,0)=0"
    excluded = json.dumps(list(exclude_ids)) if exclude_ids else None
    if excluded:
        sql += " AND f.item_id NOT IN (SELECT value FROM json_each(?))"
    sql += " ORDER BY f.ingested_at DESC LIMIT ?"
    args = []
    branches = []
    for name, size in windows.items():
        branches.append(f"SELECT * FROM ({sql})")
        args.append(name)
        if excluded:
            args.append(excluded)
        args.append(size)
    rows = c.execute(" UNION ALL ".join(branches), args).fetchall()
    if not rows:
        return {
            "channel": ch,
            "items": [],
            "has_more": False,
            "unseen_remaining": 0,
            "generated_at": prefs.now(),
        }

    fb = prefs.feedback_from_db(c, now_utc)
    rules = prefs.manual_rules(c)
    all_ids = [r["item_id"] for r in rows]
    states = prefs.get_item_states(c, item_ids=all_ids)

    unseen_cands: list[dict] = []
    seen_cands: list[dict] = []

    for r in rows:
        iid = r["item_id"]
        st = states.get(iid) or {"vote": None, "fav": False, "rating": None, "reasons": [], "read": False, "comment": None}
        if _blocked(st):
            continue
        tags = json.loads(r["tags"] or "[]")
        cat = _design_category(r, tags, {"category": r["category"]})
        if cat_filter and cat != cat_filter:
            continue
        is_seen = int(r["seen_count"] or 0) > 0
        final, kf, is_exp = _score_row(r, c, fb, now_utc, rules, cat, tags)
        if is_seen:
            final *= 0.75 if st.get("vote") == "like" else 0.85
        item = {key: r[key] for key in ("item_id", "channel", "source", "kind", "url", "author", "event_cluster")}
        item.update(category=cat, score=round(final, 2), _explore_cand=is_exp and not is_seen,
                    seen_replay=is_seen, state=st, row=r, kf=kf)
        (seen_cands if is_seen else unseen_cands).append(item)

    # exclude 按加载顺序排列。跨页仅接续平台窗口，来源配额从本页重新计算。
    previous = []
    if ch in ("design", "all") and excluded and isinstance(exclude_ids, (list, tuple)):
        tail = c.execute(
            """SELECT f.channel, f.kind FROM json_each(?) x CROSS JOIN feed_items f ON f.item_id=x.value
               WHERE f.channel='design' ORDER BY x.key DESC LIMIT 2""", (excluded,),
        ).fetchall()
        previous = [dict(row) for row in reversed(tail)]
    picked = _interleave_and_diversify(unseen_cands, ch, limit, previous=previous)
    if len(picked) < limit and include_seen and seen_cands:
        need = limit - len(picked)
        picked.extend(_interleave_and_diversify(seen_cands, ch, need, previous=previous + picked))

    seen_picked = sum(x["seen_replay"] for x in picked)
    unseen_after_batch = len(unseen_cands) - (len(picked) - seen_picked)
    seen_after_batch = len(seen_cands) - seen_picked
    payloads = dict(c.execute(
        "SELECT item_id,payload FROM feed_items WHERE item_id IN (SELECT value FROM json_each(?))",
        (json.dumps([item["item_id"] for item in picked]),),
    ))
    picked = [
        _row_to_item({**dict(item["row"]), "payload": payloads[item["item_id"]]}, item["state"],
                     item["kf"], item["score"], item.get("explore", False), item["seen_replay"])
        for item in picked if item["item_id"] in payloads
    ]

    return {
        "channel": ch,
        "items": picked,
        "has_more": unseen_after_batch > 0 or (include_seen and seen_after_batch > 0),
        "unseen_remaining": unseen_after_batch,
        "generated_at": prefs.now(),
    }


def list_favorites(c, channel: str = "all", limit: int = 80) -> list[dict]:
    """返回用户当前所有有效收藏条目（联合 signals 最新 fav 状态 + feed_items/items）。"""
    ch = channel if channel in ("all", "news", "design", "blog") else "all"
    rows = c.execute(
        "SELECT item_id, source_type, item_url, title, topic, tags, author, action, value, meta, coalesce(occurred_at, ts) AS occ "
        "FROM signals WHERE item_id IS NOT NULL AND action IN ('fav','unfav','rate','unvote') "
        "AND coalesce(json_extract(meta,'$.test'),0)=0 ORDER BY occ, id"
    ).fetchall()

    fav_map: dict[str, dict] = {}
    explicit_fav: set[str] = set()
    for r in rows:
        iid = r["item_id"]
        act = r["action"]
        if act == "fav":
            fav_map[iid] = dict(r)
            explicit_fav.add(iid)
        elif act == "unfav":
            fav_map.pop(iid, None)
            explicit_fav.discard(iid)
        elif act == "rate" and r["source_type"] == "design":
            val = float(r["value"] or 0)
            if val >= 4:
                fav_map.setdefault(iid, dict(r))
            elif val < 4 and iid not in explicit_fav:
                fav_map.pop(iid, None)
        elif act == "unvote" and r["source_type"] == "design":
            meta = json.loads(r["meta"] or "{}")
            if (meta.get("target") == "rate" or iid not in explicit_fav) and iid not in explicit_fav:
                fav_map.pop(iid, None)

    if not fav_map:
        return []

    fav_ids = list(fav_map.keys())
    ph = ",".join("?" for _ in fav_ids)
    fi_rows = {
        r["item_id"]: r
        for r in c.execute(f"SELECT * FROM feed_items WHERE item_id IN ({ph})", fav_ids).fetchall()
    }
    states = prefs.get_item_states(c, item_ids=fav_ids)

    out: list[dict] = []
    for iid in reversed(fav_ids):
        sr = fav_map[iid]
        fr = fi_rows.get(iid)
        if fr is not None:
            it_ch = fr["channel"]
            if ch != "all" and it_ch != ch:
                continue
            item = _row_to_item(
                {**dict(fr), "seen_count": 1, "max_dwell_ms": 0},
                states.get(iid, {"fav": True}),
                {"factor": 1.0, "why": []},
                float(fr["base_score"] or 50.0),
            )
            item["fav_at"] = sr["occ"]
            out.append(item)
        else:
            # 历史非 feed_items 收藏兼容
            st = sr["source_type"]
            it_ch = "design" if st == "design" else ("blog" if st == "blog" else "news")
            if ch != "all" and it_ch != ch:
                continue
            meta = json.loads(sr["meta"] or "{}")
            out.append({
                "item_id": iid,
                "channel": it_ch,
                "source": st,
                "kind": meta.get("kind"),
                "focus": meta.get("focus"),
                "title": sr["title"] or iid,
                "summary": "",
                "url": sr["item_url"] or "",
                "author": sr["author"] or "",
                "topic": sr["topic"] or "",
                "tags": json.loads(sr["tags"] or "[]"),
                "entities": [],
                "payload": {},
                "date": meta.get("date") or str(sr["occ"])[:10],
                "fav_at": sr["occ"],
                "state": states.get(iid, {"fav": True}),
            })
        if len(out) >= limit:
            break
    return out
