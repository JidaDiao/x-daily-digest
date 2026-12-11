#!/usr/bin/env python3
"""门户静态首页构建器：输出 /srv/daily/www/index.html（抖音式信息流 feed.html + 内置每周皮肤 + 收藏包）。"""
from __future__ import annotations

import datetime
import glob
import html
import json
import os
import re
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FAV, LIB, SITE, STORE, WWW, find_feed_template, find_themes_dir, find_web_asset, load, materialize, qualifies, save, slug  # noqa: E402


def title_of(p):
    try:
        t = re.search(r"<title>([^<]*)", open(p, encoding="utf-8", errors="ignore").read(20000)).group(1)
    except Exception:
        return ""
    parts = [x.strip() for x in html.unescape(t).split("·")]
    return parts[-1] if len(parts) >= 3 else ""


def favorites():
    store = load(STORE, {})
    recs = [r for r in store.values() if qualifies(r)]
    recs += [r for r in load(LIB, []) if qualifies(r)]
    out = []
    for r in recs:
        s = r.get("slug") or slug(r["date"], r["site"])
        mp = os.path.join(FAV, s, "meta.json")
        m = load(mp, None) or materialize(r)
        m["rating"], m["fav"] = r.get("rating"), r.get("fav")
        out.append(m)
    out.sort(key=lambda m: (m.get("library", False), m.get("date") or ""), reverse=True)
    return out


def load_boot_themes() -> list[dict]:
    themes_dir = find_themes_dir(__file__)
    if not themes_dir:
        return []
    out = []
    for p in sorted(glob.glob(os.path.join(themes_dir, "*.json")), reverse=True):
        try:
            with open(p, encoding="utf-8") as tf:
                out.append(json.load(tf))
        except Exception:
            pass
    return out


def main():
    os.makedirs(WWW, exist_ok=True)
    os.makedirs(FAV, exist_ok=True)
    src_themes = find_themes_dir(__file__)
    if src_themes:
        dst_themes = os.path.abspath(os.path.join(WWW, "themes"))
        if os.path.abspath(src_themes) != dst_themes:
            os.makedirs(dst_themes, exist_ok=True)
            for p in glob.glob(os.path.join(src_themes, "*.json")):
                shutil.copy2(p, os.path.join(dst_themes, os.path.basename(p)))

    favs = favorites() if (os.path.exists(STORE) or os.path.exists(LIB)) else []
    save(os.path.join(WWW, "favorites.json"), favs)
    pid = os.getpid()
    zp = os.path.join(WWW, "favorites.zip")
    zp_tmp = f"{zp}.tmp.{pid}"
    with zipfile.ZipFile(zp_tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("favorites.json", json.dumps(favs, ensure_ascii=False, indent=1))
        for m in favs:
            d = os.path.join(FAV, m["slug"])
            if os.path.isdir(d):
                for f in os.listdir(d):
                    z.write(os.path.join(d, f), f"{m['slug']}/{f}")
    os.replace(zp_tmp, zp)

    feed_tpl_path = find_feed_template(__file__)
    if not feed_tpl_path:
        raise FileNotFoundError("feed.html template not found")
    with open(feed_tpl_path, encoding="utf-8") as f:
        tpl = f.read()
    themes = load_boot_themes()
    themes_json = json.dumps(themes, ensure_ascii=False).replace("</", "<\\/")

    def _inject_boot_themes(text: str) -> str:
        # 起止标记保证在 VPS 上对已渲染 HTML 原地重跑构建时仍可幂等更新皮肤
        marked = f"/*THEMES_BOOT:START*/{themes_json}/*THEMES_BOOT:END*/"
        if "/*THEMES_BOOT:START*/" in text and "/*THEMES_BOOT:END*/" in text:
            return re.sub(
                r"/\*THEMES_BOOT:START\*/.*?/\*THEMES_BOOT:END\*/",
                lambda _: marked,
                text,
                count=1,
                flags=re.S,
            )
        return text.replace("/*THEMES_BOOT*/null", marked, 1)

    rendered = _inject_boot_themes(tpl)
    idx_path = os.path.join(WWW, "index.html")
    idx_tmp = f"{idx_path}.tmp.{pid}"
    with open(idx_tmp, "w", encoding="utf-8") as f:
        f.write(rendered)
    os.replace(idx_tmp, idx_path)

    vault_tpl_path = find_web_asset("vault.html", __file__)
    if vault_tpl_path:
        with open(vault_tpl_path, encoding="utf-8") as vf:
            vault_html = _inject_boot_themes(vf.read())
        vp = os.path.join(WWW, "vault.html")
        vp_tmp = f"{vp}.tmp.{pid}"
        with open(vp_tmp, "w", encoding="utf-8") as vf:
            vf.write(vault_html)
        os.replace(vp_tmp, vp)

    stage_js = find_web_asset("design-stage.js", __file__)
    if stage_js:
        dst_js = os.path.abspath(os.path.join(WWW, "design-stage.js"))
        if os.path.abspath(stage_js) != dst_js:
            shutil.copy2(stage_js, dst_js)
    print(f"built feed portal ({len(favs)} favorites, {len(themes)} boot themes)")


if __name__ == "__main__":
    main()
