#!/usr/bin/env python3
"""设计灵感 v5 选题助手：结合多维度 sources.yaml、30 天冷却历史与近 7 天品类分布输出均衡槽位建议。"""
from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
DESIGN_ROOT = HERE.parent
_SRC_ROOT = DESIGN_ROOT.parent
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
from dd_common.paths import portal_bin_dir  # noqa: E402

CATEGORIES = (
    "motion",
    "interaction",
    "card",
    "color_surface",
    "typography",
    "layout",
    "navigation",
    "component",
)
WEB_GROUPS = (
    "web_curated",
    "design_engineers",
    "color_and_surface",
    "typography_editorial",
    "cards_layouts_nav",
    "icons_and_dataviz",
)


_AGGREGATOR_HOSTS = {
    "mobbin.com", "godly.website", "awwwards.com", "layers.to", "siteinspire.com",
    "minimal.gallery", "curated.design", "refero.design", "screenlane.com",
    "component.gallery", "uiverse.io", "dribbble.com", "behance.net", "codepen.io",
    "github.com", "x.com", "twitter.com",
}


def _host_of(url: str) -> str:
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _site_of(name: str, url: str) -> str:
    """与 build.py 的 site_of(name, url) 保持完全一致。"""
    if "mobbin.com" in (url or ""):
        return (name or "").split(" · ")[0].strip().lower()
    p = urlparse(url or "")
    h = p.netloc.lower()
    h = h[4:] if h.startswith("www.") else h
    seg = (p.path or "/").strip("/").split("/")[0]
    if h and seg:
        return f"{h}/{seg}"
    return h or (name or "").split(" · ")[0].strip().lower()


def _norm_slug(s: str) -> str:
    pdir = str(portal_bin_dir())
    if pdir not in sys.path:
        sys.path.insert(0, pdir)
    try:
        import learning  # noqa
        return learning._norm_design_slug(s)
    except Exception:
        return re.sub(r"[^a-z0-9\u4e00-\u9fff._-]+", "-", (s or "").strip().lower()).strip("-")[:60]


def _load_yaml(p: Path) -> dict:
    try:
        import yaml
        return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as e:
        sys.stderr.write(f"[fetch_pool] failed to load {p}: {e}\n")
        return {}


def _load_history(history_path: Path, today: str, days: int = 30, cat_days: int = 7) -> tuple[set[str], dict[str, int]]:
    cat_counts = {c: 0 for c in CATEGORIES}
    if not history_path.is_file():
        return set(), cat_counts
    try:
        d0 = datetime.date.fromisoformat(today)
        cutoff = (d0 - datetime.timedelta(days=days)).isoformat()
        cat_cutoff = (d0 - datetime.timedelta(days=cat_days)).isoformat()
        data = json.loads(history_path.read_text(encoding="utf-8"))
        out = set()
        for row in data.get("entries") or []:
            dt = str(row.get("date") or "")[:10]
            if cutoff <= dt < today:
                for s in row.get("sites") or []:
                    out.add(str(s).lower())
            if cat_cutoff <= dt < today:
                cats = row.get("categories")
                if isinstance(cats, dict):
                    for k, v in cats.items():
                        if k in cat_counts:
                            cat_counts[k] += int(v or 0)
                elif isinstance(cats, list):
                    for k in cats:
                        if k in cat_counts:
                            cat_counts[k] += 1
        return out, cat_counts
    except Exception:
        return set(), cat_counts


def recommend_candidates(
    date: str,
    prefs_db: str | None = None,
    history_path: Path | None = None,
    sources_path: Path | None = None,
) -> dict:
    cfg = _load_yaml(sources_path or (DESIGN_ROOT / "sources.yaml"))
    cd_days = int(cfg.get("cooldown_days") or 30)
    daily_target = int(cfg.get("daily_target") or 10)
    quota = cfg.get("category_quota") or {}
    win_days = int(quota.get("window_days") or 7)
    bakeoff_budget = int(quota.get("bakeoff_per_day") or 2)
    cool, cat_counts = _load_history(history_path or (DESIGN_ROOT / "design-history.json"), date, days=cd_days, cat_days=win_days)
    cool_hosts = {
        s.split("/", 1)[0]
        for s in cool
        if "." in s.split("/", 1)[0] and s.split("/", 1)[0] not in _AGGREGATOR_HOSTS
    }

    avoided_sites: set[str] = set()
    liked_sites: set[str] = set()
    poor_repro: list[dict] = []
    if prefs_db and os.path.isfile(prefs_db):
        pdir = str(portal_bin_dir())
        if pdir not in sys.path:
            sys.path.insert(0, pdir)
        try:
            import prefs  # noqa
            c = prefs.connect(prefs_db)
            try:
                brief = prefs.preference_brief(c, days=30)
                for row in brief.get("design_profile", {}).get("avoided", []):
                    if row["key"].startswith("design_site:"):
                        avoided_sites.add(row["key"][12:])
                for row in brief.get("design_profile", {}).get("liked", []):
                    if row["key"].startswith("design_site:"):
                        liked_sites.add(row["key"][12:])
                for ck, cv in (brief.get("design_category_recent") or {}).items():
                    if ck in cat_counts:
                        cat_counts[ck] = max(cat_counts[ck], int(cv or 0))
                poor_repro = (brief.get("design_quality_issues") or {}).get("items") or []
            finally:
                c.close()
        except Exception:
            pass

    srcs = cfg.get("sources") or {}
    avail_web: list[dict] = []
    seen_web: set[str] = set()
    for group in WEB_GROUPS:
        for s in (srcs.get(group) or {}).get("sites") or []:
            name = str(s.get("name") or "")
            url = str(s.get("url") or "")
            st = _site_of(name, url)
            host = _host_of(url)
            slug = _norm_slug(name)
            if not name or st in seen_web or st in cool or slug in cool or slug in avoided_sites or (host and host not in _AGGREGATOR_HOSTS and host in cool_hosts):
                continue
            seen_web.add(st)
            cats = [c for c in (s.get("categories") or []) if c in CATEGORIES] or ["interaction"]
            avail_web.append({
                **s,
                "kind": "Web",
                "group": group,
                "categories": cats,
                "capture_mode": s.get("capture_mode") or "hybrid",
                "liked_boost": slug in liked_sites,
            })

    avail_mac: list[dict] = []
    for s in (srcs.get("macos_apps") or {}).get("apps") or []:
        name = str(s.get("name") or "")
        url = str(s.get("url") or "")
        st = _site_of(name, url)
        host = _host_of(url)
        slug = _norm_slug(name)
        if not name or st in cool or slug in cool or slug in avoided_sites or (host and host not in _AGGREGATOR_HOSTS and host in cool_hosts):
            continue
        cats = [c for c in (s.get("categories") or []) if c in CATEGORIES] or ["interaction"]
        avail_mac.append({
            **s,
            "kind": "macOS",
            "group": "macos_apps",
            "categories": cats,
            "capture_mode": s.get("capture_mode") or "media",
            "liked_boost": slug in liked_sites,
        })

    all_cands = avail_web + avail_mac
    by_cat: dict[str, list[dict]] = {cat: [] for cat in CATEGORIES}
    for cand in all_cands:
        for cat in cand["categories"]:
            by_cat[cat].append(cand)
    for cat in CATEGORIES:
        by_cat[cat].sort(key=lambda x: (not x["liked_boost"], x["name"].lower()))

    underrep = sorted(CATEGORIES, key=lambda c: (cat_counts[c], c))
    # 均衡分配当日 10 条槽位：优先补齐近 7 天欠账品类，单品类上限 ≤ 2
    slot_cats: list[str] = []
    temp_counts = dict(cat_counts)
    picked_per_cat = {c: 0 for c in CATEGORIES}
    cap_per_cat = min(2, int(quota.get("max_per_category") or 3))
    while len(slot_cats) < daily_target:
        order = [c for c in sorted(CATEGORIES, key=lambda k: (temp_counts[k], picked_per_cat[k], k)) if picked_per_cat[c] < cap_per_cat]
        if not order:
            order = sorted(CATEGORIES, key=lambda k: (temp_counts[k], k))
        chosen_cat = order[0]
        slot_cats.append(chosen_cat)
        temp_counts[chosen_cat] += 1
        picked_per_cat[chosen_cat] += 1

    suggested_slots: list[dict] = []
    used_names: set[str] = set()
    bakeoff_left = bakeoff_budget
    for idx, cat in enumerate(slot_cats, 1):
        picks = [x for x in by_cat[cat] if x["name"] not in used_names][:3]
        lead = picks[0] if picks else None
        if lead:
            used_names.add(lead["name"])
        cmode = lead["capture_mode"] if lead else "media"
        if cmode == "hybrid":
            if bakeoff_left > 0 and cat in ("motion", "interaction", "component", "card"):
                collab_strategy = "dual_bakeoff"
                bakeoff_left -= 1
            else:
                collab_strategy = "dual_critic"
        else:
            collab_strategy = "dual_review"
        suggested_slots.append({
            "slot": idx,
            "category": cat,
            "focus_hint": "交互" if cat in ("motion", "interaction") else "界面",
            "capture_mode": cmode,
            "collab_strategy": collab_strategy,
            "sample_sources": [{"name": x["name"], "kind": x["kind"], "url": x["url"], "capture_mode": x["capture_mode"]} for x in picks],
        })

    # 对齐 build.py v4/v5 硬门禁：交互(含兼具) ≥ 4、界面(含兼具) ≥ 3、兼具 ≤ 2
    min_ix = min(4, len(suggested_slots))
    min_ui = min(3, len(suggested_slots))
    ix_cnt = sum(1 for sl in suggested_slots if sl["focus_hint"] in ("交互", "兼具"))
    ui_cnt = sum(1 for sl in suggested_slots if sl["focus_hint"] in ("界面", "兼具"))
    both_cnt = sum(1 for sl in suggested_slots if sl["focus_hint"] == "兼具")
    if ix_cnt < min_ix:
        prio = {"component": 0, "navigation": 1, "card": 2, "layout": 3, "typography": 4, "color_surface": 5}
        candidates = [sl for sl in suggested_slots if sl["focus_hint"] == "界面"]
        candidates.sort(key=lambda sl: (0 if sl["capture_mode"] == "hybrid" else 1, prio.get(sl["category"], 9), sl["slot"]))
        for sl in candidates:
            if ix_cnt >= min_ix:
                break
            if ui_cnt > min_ui and sl["category"] in ("component", "navigation"):
                sl["focus_hint"] = "交互"
                ix_cnt += 1
                ui_cnt -= 1
            elif both_cnt < 2:
                sl["focus_hint"] = "兼具"
                ix_cnt += 1
                both_cnt += 1
            elif ui_cnt > min_ui:
                sl["focus_hint"] = "交互"
                ix_cnt += 1
                ui_cnt -= 1

    return {
        "date": date,
        "daily_target": daily_target,
        "cooldown_days": cd_days,
        "cooldown_count": len(cool),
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
        "web_candidates": avail_web,
        "macos_candidates": avail_mac,
    }


def main():
    ap = argparse.ArgumentParser(description="设计灵感 v5 多品类候选池与槽位建议")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    ap.add_argument("--prefs-db", default=os.environ.get("PREFS_DB"))
    args = ap.parse_args()
    print(json.dumps(recommend_candidates(args.date, args.prefs_db), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
