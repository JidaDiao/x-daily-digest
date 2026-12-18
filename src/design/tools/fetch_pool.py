#!/usr/bin/env python3
"""设计灵感 v5 选题助手：读取历史与只读偏好快照，生成可复现的每日建议。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit

import yaml

DESIGN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESIGN_ROOT.parent))
from dd_common.paths import portal_bin_dir  # noqa: E402

sys.path.insert(0, str(portal_bin_dir()))
import learning  # noqa: E402
import prefs  # noqa: E402

CATEGORIES = (
    "motion", "interaction", "card", "color_surface",
    "typography", "layout", "navigation", "component",
)


def _candidates(groups: dict) -> list[dict]:
    """自动覆盖所有 sites/apps 组及带独立入口的 Mobbin。"""
    candidates = []
    seen = set()
    for group, meta in groups.items():
        sites = meta.get("sites") or meta.get("apps") or ([meta] if meta.get("url") else [])
        for site in sites:
            name = str(site.get("name") or "").strip()
            url = str(site.get("url") or "").strip()
            host, path = prefs.design_url_parts(url)
            if not name or not host or urlsplit(url).scheme not in ("http", "https") or (host, path) in seen:
                continue
            seen.add((host, path))
            source_type = site.get("source_type", "direct")
            mode = site.get("capture_mode") or meta.get("capture_mode", "hybrid")
            kind = site.get("kind") or meta.get("kind") or ("macOS" if "apps" in meta else "Web")
            if kind not in ("App", "macOS", "Web"):
                raise ValueError(f"非法平台：{name}")
            if source_type not in ("directory", "direct", "tool") or mode not in ("media", "hybrid", "demo"):
                raise ValueError(f"非法来源或取样模式：{name}")
            candidates.append({
                **site, "name": name, "url": url, "host": host, "group": group,
                "kind": kind,
                "source_type": source_type, "capture_mode": mode, "repro_required": mode != "media",
                "categories": [c for c in site.get("categories", []) if c in CATEGORIES] or ["interaction"],
            })
    return candidates


def _history(path, db, start, today):
    rows = []
    if path.is_file():
        rows = json.loads(path.read_text(encoding="utf-8")).get("entries") or []
    brief = {}
    if db and os.path.isfile(db):
        # 不调用 prefs.connect，避免在选题时意外初始化、迁移或写回偏好库。
        with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            asof = datetime.datetime.combine(today, datetime.time(23, 59, 59), tzinfo=prefs.SH)
            brief = prefs.preference_brief(conn, days=30, asof=asof, for_pool=True)
            dates = defaultdict(lambda: defaultdict(list))
            for row in conn.execute(
                "SELECT date,url,author,kind,payload FROM feed_items WHERE channel='design' AND status='active' "
                "AND date BETWEEN ? AND ?", (start.isoformat(), today.isoformat())
            ):
                entry = dates[row["date"]]
                entry["sites"].append(row["url"] or row["author"] or "")
                payload = json.loads(row["payload"] or "{}")
                entry["categories"].append(payload.get("category"))
                entry["kinds"].append(row["kind"] or payload.get("kind"))
                entry["subtopics"].append(payload.get("subtopic"))
            rows.extend({"date": day, "_db_total": True, **entry} for day, entry in dates.items())
    return rows, brief


def _usage(rows, candidates, today, cat_days):
    aliases = {learning._norm_design_slug(c["name"]): c["host"] for c in candidates}
    daily = defaultdict(Counter)
    counts = {key: defaultdict(Counter) for key in ("categories", "kinds", "subtopics")}
    # history 重跑时同 (date, batch) 最后一条有效。DB 行已是整日汇总，不参与分批求和。
    batches, db = {}, {}
    for row in rows:
        day = row["date"][:10]
        if row.get("_db_total"):
            db[day] = row
        else:
            batches[day, row.get("batch") or ""] = row
    for row in [*batches.values(), *db.values()]:
        age = (today - datetime.date.fromisoformat(row["date"][:10])).days
        if age < 0:
            continue
        sites = Counter()
        for raw in row.get("sites") or []:
            key = str(raw).strip().lower()
            if key:
                host, _ = prefs.design_url_parts(key if "://" in key else "https://" + key)
                sites[aliases.get(learning._norm_design_slug(key), host)] += 1
        if row.get("_db_total"):
            daily[age] |= sites
        else:
            daily[age] += sites
        if age <= cat_days:
            for key, metric in counts.items():
                values = Counter(v for v in row.get(key) or [] if isinstance(v, str) and v)
                if row.get("_db_total"):
                    metric[age] |= values
                else:
                    metric[age] += values
    current = {k: metric.pop(0, Counter()) for k, metric in counts.items()}
    recent = {k: sum(metric.values(), Counter()) for k, metric in counts.items()}
    return daily, current, recent


def _preferences(brief, cfg):
    weights = Counter()
    profile = brief.get("design_profile") or {}
    for side, sign in (("liked", 1), ("avoided", -1)):
        for row in profile.get(side, []):
            key = row["key"].lower().replace("design_cat:", "design_category:")
            weights[key] += sign * float(row.get("strength", 1))
    blocked = {str(x).lower().removeprefix("design_site:") for x in cfg.get("blacklist", [])}
    for rule in brief.get("manual_rules") or []:
        key = str(rule.get("key") or "").lower()
        if rule.get("polarity") == "avoid" and rule.get("scope") in ("design", "all", "global", None):
            blocked.add(key.removeprefix("design_site:").removeprefix("site:"))
    return weights, blocked


def _quota(cand, cfg, daily, weights, blocked, cooldown, *, v52=True):
    host, name = cand["host"], cand["name"]
    slug = learning._norm_design_slug(name)
    keys = {slug, host}
    # 同一信号可同时带作者与目录域名，用强度较高者，避免一票双计。
    scores = [weights["design_site:" + key] for key in keys]
    site = min(scores) if min(scores) < 0 else max(scores)
    tags = [*cand.get("tags", []), cand.get("subtopic"), *cand["categories"]]
    tag = max((weights["design_tag:" + learning._norm_design_slug(t)] for t in tags if t), key=abs, default=0)
    cat = sum(weights["design_category:" + c] for c in cand["categories"]) / len(cand["categories"])
    score = round(site + max(-0.4, min(0.4, 0.2 * cat + 0.2 * tag)), 3)
    directory = cand["source_type"] == "directory"
    week = sum(counts[host] for age, counts in daily.items() if age < cfg.get("window_days", 7))
    day = daily[0][host]
    age = min((a for a, counts in daily.items() if counts[host]), default=None)
    weekly = cfg.get("direct_weekly", 1)
    limit = cfg.get("daily", 1)
    if directory:
        weekly = cfg.get("directory_weekly", 3)
        if score >= 1.8:
            weekly = cfg.get("max_weekly", 6)
            limit = min(cfg.get("favorite_daily", 3), cand.get("favorite_daily", limit))
        elif score >= 0.5:
            weekly += 1
    weekly = min(cfg.get("max_weekly", 6), weekly)
    if v52:
        weekly = cand.get("weekly_limit", weekly)
        limit = cand.get("daily_limit", limit)
    batch_limit = cand.get("batch_limit", limit) if v52 else limit
    if site < 0 or score < 0:
        weekly = min(weekly, 1)
    reason = None
    if keys.intersection(blocked) or name.lower() in blocked or site <= -1.5:
        reason, weekly = "avoided", 0
    elif not directory and age is not None and age <= cooldown:
        reason = "cooldown"
    elif batch_limit <= 0:
        reason = "batch_limit"
    elif day >= limit:
        reason = "daily_limit"
    elif week >= weekly:
        reason = "weekly_limit"
    return {
        "host": host, "source_type": cand["source_type"], "preference_score": score,
        "weekly_used": week, "weekly_limit": weekly, "daily_used": day, "daily_limit": limit,
        "batch_limit": batch_limit, "days_since_last": age,
        "exploration": False, "selected": 0, "excluded_reason": reason,
    }


def _kind_goals(target, limits, daily, used):
    """先预留各平台下限，再依次补全天欠账和目标。目标是软约束，上限不可突破。"""
    caps = {k: max(0, min(rule["max"], daily[k]["max"] - used[k])) for k, rule in limits.items()}
    goals = Counter()

    def priority(k):
        day_count = used[k] + goals[k]
        remaining = daily[k]["target"] - day_count if used else limits[k]["target"] - goals[k]
        return (goals[k] < limits[k]["min"], bool(used) and day_count < daily[k]["min"],
                remaining, k == "Web")

    for _ in range(target):
        options = [k for k in limits if goals[k] < caps[k]]
        if not options:
            break
        goals[max(options, key=priority)] += 1
    return goals, caps


def _plan_slots(target, quota, cfg, by_cat, cat_counts, quotas, today_categories, *,
                kind_limits, daily_limits, subtopic_quota, today):
    group_counts, site_counts, picked = Counter(), Counter(), Counter()
    kinds, subtopics = Counter(), Counter()
    batch = today_categories is not None
    goals, caps = _kind_goals(target, kind_limits, daily_limits, today["kinds"] if batch else Counter())
    group_cap = cfg.get("max_per_group", 3)
    explore_days = cfg.get("exploration_days", 21)
    reserve_after = explore_days - cfg.get("window_days", 7)
    explore_target = min(target, cfg.get("exploration_slots", 2))
    repro_target = cfg.get("min_reproductions", 3) if batch else cfg.get("daily_min_reproductions", 6)
    min_repro = min(target, repro_target if kind_limits else 4)
    visual = subtopic_quota.get("priority_categories", ())
    icon_min = subtopic_quota.get("iconography_per_day", 1)
    bakeoff_left = quota.get("bakeoff_per_day", 2)
    slots = []
    covered = today_categories or Counter()
    explore_count = repro_count = 0

    def available(cand):
        q = quotas[cand["name"]]
        used = site_counts[cand["host"]]
        return (used + q["daily_used"] < q["daily_limit"]
                and used + q["weekly_used"] < q["weekly_limit"]
                and (not batch or used < q["batch_limit"])
                and (not kind_limits or kinds[cand["kind"]] < caps[cand["kind"]])
                and group_counts[cand["group"]] < group_cap)

    def cold(cand):
        age = quotas[cand["name"]]["days_since_last"]
        return not site_counts[cand["host"]] and (age is None or age > explore_days)

    def priority(option):
        cat, cand = option
        kind = cand["kind"]
        q = quotas[cand["name"]]
        icon = cand.get("subtopic") == "iconography"
        # 每日保底优先，其次每批各取一件图标、卡片与配色，避免不断重复同一子题。
        first_icon = icon and not subtopics["iconography"]
        visual_rank = 1 if cat in visual or first_icon else 2
        if icon and need_icon:
            visual_rank = 0
        fresh = cold(cand) and cand["preference_score"] >= 0
        # 同分沿用 by_cat 的偏好与日期轮换顺序。
        return (
            kinds[kind] >= goals[kind],
            need_demo and kind != "App" and not cand["repro_required"],
            kinds[kind] >= kind_limits[kind]["min"],
            bool(site_counts[cand["host"]] or q["daily_used"]),
            explore_count < explore_target and not fresh,
            bool(picked[cat]),
            visual_rank,
            icon and subtopics["iconography"] >= icon_min,
            cat not in ("motion", "interaction"),
            # 探索达标后先复用允许轮换的目录，避免提前耗尽 30 天冷却站。
            -cand["preference_score"], explore_count >= explore_target and fresh,
            covered[cat], cat_counts[cat],
            # 同等条件下留出未来一周即将重新具备探索资格的目录。
            not fresh and (q["days_since_last"] or 0) > reserve_after,
        )

    for idx in range(1, target + 1):
        # 优先补足稀缺品类，在候选耗尽时改选其他品类，绝不输出空槽或穿透站点上限。
        cats = sorted(CATEGORIES, key=lambda c: (picked[c] > 0, covered[c], cat_counts[c] + picked[c], c))
        options = [(cat, c) for cat in cats if picked[cat] < quota.get("max_per_category", 3)
                   if covered[cat] + picked[cat] < quota["daily_max_per_category"]
                   for c in by_cat[cat] if available(c)]
        if not options:
            break
        if kind_limits:
            # App 只用原素材，先给还缺的 App 预留位置，再限制其他 media。
            app_left = max(0, goals["App"] - kinds["App"])
            need_demo = target - len(slots) - app_left <= min_repro - repro_count
            need_icon = today["subtopics"]["iconography"] + subtopics["iconography"] < icon_min
            cat, lead = min(options, key=priority)
            exploring = explore_count < explore_target and cold(lead) and lead["preference_score"] >= 0
        else:
            # 历史选题保留原来的复刻优先级和探索顺序。
            if target - len(slots) <= min_repro - repro_count:
                options = [(cat, c) for cat, c in options if c["repro_required"]]
                if not options:
                    break
            if batch:
                unused = [(cat, c) for cat, c in options if not quotas[c["name"]]["daily_used"]]
                options = unused or options
            exploring = explore_count < explore_target
            if exploring:
                fresh = [(cat, c) for cat, c in options if cold(c) and c["preference_score"] >= 0]
                exploring = bool(fresh)
                options = fresh or options
            cat, lead = options[0]
        alternatives = [c for k, c in options if k == cat and c["host"] != lead["host"]
                        and c["kind"] == lead["kind"] and c.get("subtopic") == lead.get("subtopic")
                        and c["capture_mode"] == lead["capture_mode"]][:2]
        mode = lead["capture_mode"]
        strategy = "dual_review"
        if mode == "hybrid":
            if bakeoff_left > 0 and cat in ("motion", "interaction", "component", "card"):
                strategy = "dual_bakeoff"
                bakeoff_left -= 1
            else:
                strategy = "dual_critic"
        q = quotas[lead["name"]]
        q["selected"] += 1
        q["exploration"] |= exploring
        site_counts[lead["host"]] += 1
        group_counts[lead["group"]] += 1
        picked[cat] += 1
        kinds[lead["kind"]] += 1
        if lead.get("subtopic"):
            subtopics[lead["subtopic"]] += 1
        explore_count += int(exploring)
        repro_count += int(lead["repro_required"])
        keys = ("name", "kind", "url", "capture_mode", "source_type", "group", "repro_required",
                "subtopic", "target_ui")
        slots.append({
            "slot": idx, "category": cat,
            "focus_hint": "交互" if cat in ("motion", "interaction") else "界面",
            "capture_mode": mode, "collab_strategy": strategy, "source_type": lead["source_type"],
            "repro_required": lead["repro_required"], "exploration": exploring,
            "sample_sources": [{k: c[k] for k in keys if k in c} for c in [lead, *alternatives]],
        })
    warnings = []
    if len(slots) < target:
        warnings.append("insufficient_sources")
    if explore_count < explore_target:
        warnings.append("insufficient_exploration")
    if repro_count < min_repro:
        warnings.append("insufficient_reproductions")
    if len(picked) < min(target, quota.get("min_distinct", 5)):
        warnings.append("insufficient_categories")
    if kind_limits:
        if kinds["App"] < kind_limits["App"]["min"]:
            warnings.append("insufficient_app_sources")
        if kinds["macOS"] < kind_limits["macOS"]["min"]:
            warnings.append("insufficient_macos_sources")
        if kinds["Web"] * target > len(slots) * kind_limits["Web"]["max"]:
            warnings.append("web_ratio_exceeded")
    return slots, warnings


def recommend_candidates(
    date: str,
    prefs_db: str | None = None,
    history_path: Path | None = None,
    sources_path: Path | None = None,
    batch: str | None = None,
    target: int | None = None,
) -> dict:
    today = datetime.date.fromisoformat(date)
    cfg = yaml.safe_load((sources_path or DESIGN_ROOT / "sources.yaml").read_text(encoding="utf-8"))
    srcs = cfg["sources"]
    cd_days = int(cfg.get("cooldown_days", 30))
    daily_target = int(cfg.get("daily_target", 14))
    if target is None:
        target = int(cfg.get("batch_target", 7)) if batch else daily_target
    if target < 1:
        raise ValueError("target must be positive")
    quota = dict(cfg.get("category_quota") or {})
    quota["daily_max_per_category"] = quota.get("max_per_category", 3)
    if batch:
        quota.update(min_distinct=quota.get("batch_min_distinct", 4),
                     max_per_category=quota.get("batch_max_per_category", 2),
                     bakeoff_per_day=quota.get("bakeoff_per_batch", 1))
    win_days = int(quota.get("window_days", 7))
    limits = cfg.get("source_quota") or {}
    days = max(cd_days, win_days, limits.get("exploration_days", 21), limits.get("window_days", 7))
    candidates = _candidates(srcs)
    rows, brief = _history(history_path or DESIGN_ROOT / "design-history.json",
                           prefs_db, today - datetime.timedelta(days=days), today)
    daily, current, recent = _usage(rows, candidates, today, win_days)
    today_categories = current["categories"] if batch else Counter()
    cat_counts = {c: recent["categories"][c] for c in CATEGORIES}
    v52 = date >= prefs.DESIGN_V52_DATE
    kind_limits = {}
    focus = {"min_ix": 2 if batch else 4, "min_ui": 2 if batch else 3, "max_both": 2}
    if v52:
        kind_limits, focus = prefs.design_quotas(cfg, batch, target)
    weights, blocked = _preferences(brief, limits)
    poor_repro = (brief.get("design_quality_issues") or {}).get("items") or []
    quotas, available = {}, []
    by_cat = {cat: [] for cat in CATEGORIES}
    for cand in candidates:
        q = _quota(cand, limits, daily, weights, blocked, cd_days, v52=v52)
        quotas[cand["name"]] = q
        if q["excluded_reason"]:
            continue
        cand.update(liked_boost=q["preference_score"] > 0, preference_score=q["preference_score"])
        available.append(cand)
        for category in cand["categories"]:
            by_cat[category].append(cand)
    for cat, group in by_cat.items():
        # 同分时按日期确定性轮换，避免字母表前几站长期占据探索位。
        group.sort(key=lambda c: (
            -c["preference_score"], quotas[c["name"]]["weekly_used"],
            hashlib.sha256(f"{date}/{cat}/{c['name']}".encode()).digest(),
        ))
    underrep = sorted(CATEGORIES, key=lambda c: (today_categories[c], cat_counts[c], c))
    suggested_slots, warnings = _plan_slots(
        target, quota, limits, by_cat, cat_counts, quotas, today_categories if batch else None,
        kind_limits=kind_limits, daily_limits=cfg["kind_quota"]["daily"] if v52 else {},
        subtopic_quota=cfg.get("subtopic_quota", {}), today=current,
    )
    # 与构建器保持一致，兼具同时计入交互和界面。
    min_ix = min(focus["min_ix"], len(suggested_slots))
    min_ui = min(focus["min_ui"], len(suggested_slots))
    ix_cnt = sum(1 for sl in suggested_slots if sl["focus_hint"] in ("交互", "兼具"))
    ui_cnt = sum(1 for sl in suggested_slots if sl["focus_hint"] in ("界面", "兼具"))
    both_cnt = sum(1 for sl in suggested_slots if sl["focus_hint"] == "兼具")
    if ix_cnt < min_ix:
        prio = {"component": 0, "navigation": 1, "card": 2, "layout": 3, "typography": 4, "color_surface": 5}
        candidates = [sl for sl in suggested_slots if sl["focus_hint"] == "界面"]
        candidates.sort(key=lambda sl: (sl["sample_sources"][0].get("subtopic") == "iconography",
                                        prio.get(sl["category"], 9), sl["capture_mode"] != "hybrid", sl["slot"]))
        for sl in candidates:
            if ix_cnt >= min_ix:
                break
            if ui_cnt > min_ui and sl["category"] in ("component", "navigation"):
                sl["focus_hint"] = "交互"
                ix_cnt += 1
                ui_cnt -= 1
            elif both_cnt < focus["max_both"]:
                sl["focus_hint"] = "兼具"
                ix_cnt += 1
                both_cnt += 1
            elif ui_cnt > min_ui:
                sl["focus_hint"] = "交互"
                ix_cnt += 1
                ui_cnt -= 1
    if ui_cnt < min_ui:
        for sl in suggested_slots:
            if ui_cnt >= min_ui or both_cnt >= focus["max_both"]:
                break
            if sl["focus_hint"] == "交互":
                sl["focus_hint"] = "兼具"
                both_cnt += 1
                ui_cnt += 1

    return {
        "date": date,
        "daily_target": daily_target,
        "batch": batch,
        "target": target,
        "today_category_counts": dict(today_categories),
        "kind_quota": kind_limits,
        "today_kind_counts": dict(current["kinds"]),
        "recent_kind_counts": dict(recent["kinds"]),
        "today_subtopic_counts": dict(current["subtopics"]),
        "cooldown_days": cd_days,
        "cooldown_count": len({h for age, counts in daily.items() if age <= cd_days for h in counts}),
        "source_quotas": quotas,
        "warnings": warnings,
        "category_quota": {
            "min_distinct": int(quota.get("min_distinct") or 5),
            "max_per_category": int(quota.get("max_per_category") or 3),
            "window_days": win_days,
        },
        "recent_category_counts": cat_counts,
        "underrepresented_categories": underrep,
        "suggested_slots": suggested_slots,
        "candidates_by_category": by_cat,
        "poor_repro_rework": poor_repro[:10],
        "mobbin_queries": (srcs.get("mobbin") or {}).get("queries") or [],
        "prefer_mobbin_collections": bool((srcs.get("mobbin") or {}).get("prefer_collections", True)),
        "web_candidates": [c for c in available if c["kind"] == "Web"],
        "app_candidates": [c for c in available if c["kind"] == "App"],
        "macos_candidates": [c for c in available if c["kind"] == "macOS"],
    }


def main():
    ap = argparse.ArgumentParser(description="设计灵感 v5 多品类候选池与槽位建议")
    ap.add_argument("--date", default=datetime.datetime.now(prefs.SH).date().isoformat())
    ap.add_argument("--batch", help="例如 am 或 pm")
    ap.add_argument("--target", type=int, help="覆盖本次建议槽位数")
    ap.add_argument("--prefs-db", default=os.environ.get("PREFS_DB"))
    args = ap.parse_args()
    print(json.dumps(recommend_candidates(args.date, args.prefs_db, batch=args.batch, target=args.target), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
