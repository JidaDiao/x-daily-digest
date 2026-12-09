#!/usr/bin/env python3
"""设计灵感 2.0 选题助手：结合 sources.yaml、30 天冷却历史与 prefs.db 设计画像输出可用候选池。"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
DESIGN_ROOT = HERE.parent
_SRC_ROOT = DESIGN_ROOT.parent
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
from dd_common.paths import portal_bin_dir  # noqa: E402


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
    except Exception:
        return {}


def _load_cooldown_sites(history_path: Path, today: str, days: int = 30) -> set[str]:
    if not history_path.is_file():
        return set()
    try:
        d0 = datetime.date.fromisoformat(today)
        cutoff = (d0 - datetime.timedelta(days=days)).isoformat()
        data = json.loads(history_path.read_text(encoding="utf-8"))
        out = set()
        for row in data.get("entries") or []:
            dt = str(row.get("date") or "")[:10]
            if cutoff <= dt < today:
                for s in row.get("sites") or []:
                    out.add(str(s).lower())
        return out
    except Exception:
        return set()


def recommend_candidates(
    date: str,
    prefs_db: str | None = None,
    history_path: Path | None = None,
    sources_path: Path | None = None,
) -> dict:
    cfg = _load_yaml(sources_path or (DESIGN_ROOT / "sources.yaml"))
    cd_days = int(cfg.get("cooldown_days") or 30)
    cool = _load_cooldown_sites(history_path or (DESIGN_ROOT / "design-history.json"), date, days=cd_days)

    avoided_sites: set[str] = set()
    liked_sites: set[str] = set()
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
            finally:
                c.close()
        except Exception:
            pass

    srcs = cfg.get("sources") or {}
    avail_web = []
    for group in ("web_curated", "design_engineers"):
        for s in (srcs.get(group) or {}).get("sites") or []:
            name = str(s.get("name") or "")
            url = str(s.get("url") or "")
            st = _site_of(name, url)
            slug = _norm_slug(name)
            if st in cool or slug in cool or slug in avoided_sites:
                continue
            avail_web.append({**s, "liked_boost": slug in liked_sites})

    avail_mac = []
    for s in (srcs.get("macos_apps") or {}).get("apps") or []:
        name = str(s.get("name") or "")
        url = str(s.get("url") or "")
        st = _site_of(name, url)
        slug = _norm_slug(name)
        if st in cool or slug in cool or slug in avoided_sites:
            continue
        avail_mac.append({**s, "liked_boost": slug in liked_sites})

    return {
        "date": date,
        "daily_target": int(cfg.get("daily_target") or 10),
        "cooldown_days": cd_days,
        "cooldown_count": len(cool),
        "mobbin_queries": (srcs.get("mobbin") or {}).get("queries") or [],
        "prefer_mobbin_collections": bool((srcs.get("mobbin") or {}).get("prefer_collections", True)),
        "web_candidates": avail_web,
        "macos_candidates": avail_mac,
    }


def main():
    ap = argparse.ArgumentParser(description="设计灵感 2.0 候选池")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    ap.add_argument("--prefs-db", default=os.environ.get("PREFS_DB"))
    args = ap.parse_args()
    print(json.dumps(recommend_candidates(args.date, args.prefs_db), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
