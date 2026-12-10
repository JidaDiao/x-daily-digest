#!/usr/bin/env python3
"""每日设计灵感页构建器 v4（2026-12-10 起启用 10 条自由配比新规）。

用法:
  python3 build.py 2026-12-10 [--allow-short] [--blocks DIR] [--out FILE] [--export-feed FILE] [--check]

规则分层（向后兼容旧日期页面）：
- date < 2026-11-01：旧 4 条规则（Web>=2, App>=2）
- 2026-11-01 <= date < 2026-12-10：8 条规则（Web=4, App=4，交互>=4，界面>=3）
- date >= 2026-12-10（设计灵感 2.0）：
  * 固定 10 条，支持 kind in ("Web", "macOS", "App")，具体各品类数量不做约束；
  * focus in ("交互", "界面", "兼具")（兼具 <= 2），要求 交互 >= 4、界面 >= 3；
  * Web / macOS 为可交互 live demo（推荐带 knobs 与 <!--code-->）；
  * App 为 Mobbin 原图/原视频（支持外置 .mp4 data-src 与兼容旧 data-b64）；
  * 30 天站点冷却 + 元素去重（design-history.json + recommended.md）。
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import glob
import json
import os
import re
import subprocess
import sys
from urllib.parse import urlparse

sys.stdout.reconfigure(line_buffering=True)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

ap = argparse.ArgumentParser()
ap.add_argument("date", nargs="?", default="2026-10-13")
ap.add_argument("--allow-short", action="store_true")
ap.add_argument("--blocks", default=None)
ap.add_argument("--out")
ap.add_argument("--export-feed", help="同时导出供 POST /api/feed/ingest 使用的 JSON 载荷")
ap.add_argument("--record-history", action="store_true", help="将本期站点与元素写入冷却历史 design-history.json")
ap.add_argument("--check", action="store_true")
ap.add_argument("--recommended", default="/workspace/inspo/recommended.md")
ap.add_argument("--history", default=None)
A = ap.parse_args()

# chdir 前先把调用方传入的 CLI 路径用 os.path.abspath 规范化
A.blocks = os.path.abspath(A.blocks) if A.blocks is not None else os.path.join(SCRIPT_DIR, "blocks")
A.out = os.path.abspath(A.out) if A.out else None
A.export_feed = os.path.abspath(A.export_feed) if A.export_feed else None
A.recommended = os.path.abspath(A.recommended) if A.recommended else os.path.join(SCRIPT_DIR, "recommended.md")
A.history = os.path.abspath(A.history) if A.history is not None else os.path.join(SCRIPT_DIR, "design-history.json")

os.chdir(SCRIPT_DIR)

date = A.date
IS_V3 = "2026-11-01" <= date < "2026-12-10"
IS_V4 = date >= "2026-12-10"
TARGET_COUNT = 10 if IS_V4 else (8 if IS_V3 else 4)
COOLDOWN_DAYS = 30 if IS_V4 else 1

ERR: list[str] = []
WARN: list[str] = []
LAYOUTS = ("magazine", "workbench", "wall", "timeline", "deck", "index")
OPENINGS = ("collage", "fold", "strip")
DIM_KEYS = ("carrier", "nav", "axis", "chrome")
DIFF_KEYS = ("style", "motion", "ui", "ux", "card")
USED_PATH = "design-used-layouts.json"


def load_used():
    if not os.path.exists(USED_PATH):
        return {"entries": []}
    try:
        return json.load(open(USED_PATH))
    except Exception:
        return {"entries": []}


def save_used(data):
    tmp = f"{USED_PATH}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as uf:
        uf.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, USED_PATH)


def append_used(entry):
    data = load_used()
    ents = [e for e in data.setdefault("entries", []) if e.get("date") != entry.get("date")]
    ents.append(entry)
    ents.sort(key=lambda e: e.get("date") or "")
    data["entries"] = ents
    save_used(data)


def load_layout(blocks_dir):
    lp = os.path.join(blocks_dir, "_layout.json")
    if not os.path.exists(lp):
        return None
    try:
        L = json.load(open(lp))
    except Exception as e:
        ERR.append(f"{lp}: JSON 无效：{e}")
        return None
    lay = L.get("layout")
    if lay not in LAYOUTS:
        ERR.append(f"{lp}: layout 若填写必须是 {list(LAYOUTS)} 之一，现在是 {lay!r}")
        return None
    return L


def b64(p):
    return "data:image/webp;base64," + base64.b64encode(open(p, "rb").read()).decode()


def part(s, tag):
    m = re.search(r"<!--%s-->(.*?)<!--/%s-->" % (tag, tag), s, re.S)
    return m.group(1).strip() if m else ""


def site_of(name, url):
    if "mobbin.com" in (url or ""):
        return name.split(" · ")[0].strip().lower()
    p = urlparse(url or "")
    h = p.netloc.lower()
    h = h[4:] if h.startswith("www.") else h
    seg = (p.path or "/").strip("/").split("/")[0]
    if h and seg:
        return f"{h}/{seg}"
    return h or name.split(" · ")[0].strip().lower()


def die():
    print("[build] 不生成页面，校验未通过：")
    for e in ERR:
        print("  ✗", e)
    sys.exit(2)


files = sorted(f for f in glob.glob(os.path.join(A.blocks, "*.html")))
blocks = []
for f in files:
    s = open(f, encoding="utf-8").read()
    m = re.search(r"<!--meta (.*?)-->", s, re.S)
    if not m:
        sys.exit(f"[build] {f}: 缺 <!--meta {{...}}-->")
    try:
        meta = json.loads(m.group(1))
    except Exception as e:
        sys.exit(f"[build] {f}: meta 不是合法 JSON：{e}")
    blocks.append((f, s, meta))

LAYOUT = load_layout(A.blocks)
try:
    opening = OPENINGS[_dt.date.fromisoformat(date).toordinal() % len(OPENINGS)]
except Exception:
    opening = "collage"

valid_kinds = ("Web", "macOS", "App") if IS_V4 else ("Web", "App")
kinds = []
for f, s, m in blocks:
    k = m.get("kind")
    if k not in valid_kinds:
        ERR.append(f"{f}: meta.kind 必须是 {'/'.join(valid_kinds)} 之一，现在是 {k!r}")
    kinds.append(k)

w, mac, a = kinds.count("Web"), kinds.count("macOS"), kinds.count("App")

if not IS_V3 and not IS_V4:
    if w < 2 or a < 2:
        ERR.append(f"本期 Web={w}、App={a}，旧规则需要 Web≥2 且 App≥2")
    if ERR:
        die()
    print(f"[build] 旧规则（<2026-11-01）kind 校验通过：Web={w} App={a}")
else:
    short = None
    for f, s, m in blocks:
        if m.get("short_reason"):
            short = m["short_reason"]
    if os.path.exists(os.path.join(A.blocks, "_short.json")):
        short = json.load(open(os.path.join(A.blocks, "_short.json"))).get("short_reason") or short

    if IS_V4:
        total_n = len(blocks)
        if total_n > 10:
            ERR.append(f"本期共 {total_n} 条，设计灵感 2.0 固定 10 条（Web/macOS/App 比例不限），多出来的移走")
        elif total_n < 10:
            msg = f"本期 {total_n}/10 条（Web={w} macOS={mac} App={a}），设计灵感 2.0 固定 10 条"
            if not A.allow_short:
                ERR.append(msg + "；确实不够请加 --allow-short 并写 short_reason")
            elif not short:
                ERR.append(msg + "；用了 --allow-short 但没写 short_reason")
            else:
                WARN.append(f"条数不足放行：{msg}；原因：{short}")
    else:
        if w > 4 or a > 4:
            ERR.append(f"Web={w}、App={a}，v3 规则固定 Web 4 + App 4")
        if w < 4 or a < 4:
            msg = f"Web={w}、App={a}，需要 Web 4 + App 4"
            if not A.allow_short:
                ERR.append(msg + "；加 --allow-short 并写 short_reason")
            elif not short:
                ERR.append(msg + "；用了 --allow-short 但没写 short_reason")
            else:
                WARN.append(f"条数不足放行：{msg}；原因：{short}")

    # focus 校验
    FOC = ("交互", "界面", "兼具")
    ix = ui = both = 0
    for f, s, m in blocks:
        fo = m.get("focus")
        if fo not in FOC:
            ERR.append(f"{f}: meta.focus 必须是 交互/界面/兼具 之一，现在是 {fo!r}")
            continue
        if fo in ("交互", "兼具"):
            ix += 1
            for fld, lab in (("how", "怎么操作"), ("fresh", "为什么新鲜")):
                if len((m.get(fld) or "").strip()) < 8:
                    ERR.append(f"{f}: 交互类要写 meta.{fld}（「{lab}」一句话，≥8 字）")
        if fo in ("界面", "兼具"):
            ui += 1
        if fo == "兼具":
            both += 1
    max_both = 2 if IS_V4 else 1
    if both > max_both:
        ERR.append(f"兼具 {both} 条，最多允许 {max_both} 条")
    need = []
    if ix < 4:
        need.append(f"交互 {ix}/4")
    if ui < 3:
        need.append(f"界面 {ui}/3")
    if need and not (A.allow_short and short):
        ERR.append("focus 覆盖不够：" + "；".join(need))
    elif need:
        WARN.append("focus 不足已放行：" + "；".join(need))

    # 素材校验：Web 与 macOS 为可交互 live demo；App 为 Mobbin 原图/原视频（支持外置 data-src 或 data-b64）
    for f, s, m in blocks:
        d = part(s, "demo")
        k = m.get("kind")
        if k in ("Web", "macOS"):
            if len(d) < 120 or not re.search(r"<script|:hover|:active|animation|transition|@keyframes", d):
                ERR.append(f"{f}: {k} 条目要有可交互的 live demo（HTML+CSS 动效/JS）")
        else:
            refs = re.findall(r'(?:data-src|data-b64|src|poster)="(?:inline:)?([^"]+)"', d)
            local = [r for r in refs if not r.startswith(("http", "data:", "blob:"))]
            if not local and not re.search(r"<img|<video", d):
                ERR.append(f"{f}: App 条目要有本地视频或图片素材（assets/{date}/…）")
            for r in local:
                if not os.path.exists(r):
                    ERR.append(f"{f}: 素材文件不存在：{r}")
            for v in re.findall(r"<video[^>]*>", d):
                for att in ("muted", "loop", "playsinline"):
                    if not re.search(r"\b%s\b" % att, v):
                        ERR.append(f"{f}: <video> 缺 {att}")
                if 'preload="metadata"' not in v and 'preload="none"' not in v:
                    ERR.append(f"{f}: <video> 要 preload=\"metadata\"（懒加载）")

    # 30 天（v4）/ 上一期（v3）去重
    psites, pel = set(), set()
    if os.path.exists(A.history):
        try:
            hist = json.load(open(A.history, encoding="utf-8"))
            d0 = _dt.date.fromisoformat(date)
            cutoff = (d0 - _dt.timedelta(days=COOLDOWN_DAYS)).isoformat()
            ents = [row for row in (hist.get("entries") or []) if row.get("date") and cutoff <= row["date"] < date]
            if not IS_V4 and ents:
                ents = [max(ents, key=lambda r: r["date"])]
            for row in ents:
                psites |= {str(x).lower() for x in (row.get("sites") or [])}
                pel |= {str(x).lower() for x in (row.get("elements") or [])}
        except Exception:
            pass
    # 兼容旧 recommended.md + blocks/_archive/（v4 按 30 天窗口读取）
    rec = open(A.recommended, encoding="utf-8").read() if os.path.exists(A.recommended) else ""
    rows = re.findall(r"^\|\s*(\d{4}-\d\d-\d\d)\s*\|\s*([^|]+?)\s*\|\s*(\S+)\s*\|", rec, re.M)
    prev_dates = [os.path.basename(p) for p in glob.glob("blocks/_archive/*") if os.path.basename(p) < date]
    prev_dates += [d for d, _, _ in rows if d < date]
    if prev_dates:
        try:
            d0 = _dt.date.fromisoformat(date)
            cutoff = (d0 - _dt.timedelta(days=COOLDOWN_DAYS)).isoformat()
        except ValueError:
            cutoff = ""
        if IS_V4 and cutoff:
            target_dates = {d for d in prev_dates if cutoff <= d < date}
        else:
            target_dates = {max(prev_dates)}
        for d, n, u in rows:
            if d in target_dates:
                psites.add(site_of(n, u))
        for pd in sorted(target_dates):
            for pf in glob.glob(f"blocks/_archive/{pd}/*.html"):
                mm = re.search(r"<!--meta (.*?)-->", open(pf, encoding="utf-8").read(), re.S)
                if mm:
                    pm = json.loads(mm.group(1))
                    psites.add(site_of(pm.get("name", ""), pm.get("url", "")))
                    pel |= {str(x).lower() for x in (pm.get("elements", []) + [pm.get("key")]) if x}

    for f, s, m in blocks:
        st = site_of(m.get("name", ""), m.get("url", ""))
        if st in psites:
            ERR.append(f"{f}: 站点/App「{st}」在冷却期（{COOLDOWN_DAYS} 天）内刚用过，换一个")
        cur_els = {str(x).lower() for x in (m.get("elements", []) + [m.get("key")]) if x}
        dup = cur_els & pel
        if dup:
            ERR.append(f"{f}: 元素 {sorted(dup)} 在冷却期内用过")

    ss = [site_of(m.get("name", ""), m.get("url", "")) for _, _, m in blocks]
    for x in set(ss):
        if ss.count(x) > 1:
            ERR.append(f"本期站点「{x}」出现 {ss.count(x)} 次，每站只上 1 条")
    if ERR:
        die()
    print(f"[build] 规则校验通过：共 {len(blocks)} 条（Web={w} macOS={mac} App={a}；交互={ix} 界面={ui} 兼具={both}）")


# ---- 渲染 ----
def esc_txt(x):
    return (str(x) if x is not None else "").replace("<", "‹").replace(">", "›").replace('"', "″")


def safe_url(u):
    s = (str(u) if u is not None else "").strip()
    return s if re.match(r"^https?://", s, re.I) else ""


def safe_css_val(v, fallback=""):
    s = (str(v) if v is not None else "").strip()
    if not s or re.search(r'[;"<>\\{}]|url\s*\(', s, re.I):
        return fallback
    return s


def render_knobs(meta):
    knobs = meta.get("knobs") or []
    if not knobs:
        return ""
    bits = []
    for k in knobs:
        var = str(k.get("var") or k.get("name") or "").strip()
        if not var:
            continue
        if not var.startswith("--"):
            var = "--" + var
        if not re.fullmatch(r"--[a-zA-Z0-9_-]+", var):
            continue
        label = esc_txt(k.get("label") or var)
        typ = k.get("type", "range")
        unit = esc_txt(k.get("unit", ""))
        val = k.get("value", k.get("default", ""))
        val_e = esc_txt(val)
        if typ == "range":
            mn = esc_txt(k.get("min", 0))
            mx = esc_txt(k.get("max", 100))
            st = esc_txt(k.get("step", 1))
            bits.append(f'<label><strong>{label}</strong><input type="range" data-var="{var}" data-unit="{unit}" min="{mn}" max="{mx}" step="{st}" value="{val_e}"><span class="kv">{val_e}{unit}</span></label>')
        elif typ == "color":
            cval = esc_txt(val or "#888888")
            bits.append(f'<label><strong>{label}</strong><input type="color" data-var="{var}" value="{cval}"><span class="kv">{val_e}</span></label>')
        elif typ == "select":
            opts = "".join(f'<option value="{esc_txt(o)}"{" selected" if str(o) == str(val) else ""}>{esc_txt(o)}</option>' for o in k.get("options", []))
            bits.append(f'<label><strong>{label}</strong><select data-var="{var}" data-unit="{unit}">{opts}</select><span class="kv">{val_e}{unit}</span></label>')
        else:
            bits.append(f'<label><strong>{label}</strong><input data-var="{var}" data-unit="{unit}" value="{val_e}"><span class="kv">{val_e}{unit}</span></label>')
    return f'<details><summary>可调参数</summary><div class="knobs" aria-label="可调参数">{"".join(bits)}</div></details>' if bits else ""


def render_collage(path, variant="collage"):
    if not os.path.exists(path):
        return ""
    c = json.load(open(path))
    stance = esc_txt(c.get("stance") or "")
    why = esc_txt(c.get("why") or "")
    bg = safe_css_val(c.get("bg"), "#0c0c0b")
    fg = safe_css_val(c.get("fg"), "#f3f1ea")
    bits = []
    for i, b in enumerate(c.get("bits") or []):
        cls = "bit"
        if b.get("kind") == "favorite" or b.get("favorite"):
            cls += " fav"
        if b.get("kind") == "own" or b.get("own"):
            cls += " own"
        r = b.get("rotate", ((i % 5) - 2) * 3)
        try:
            r = float(r)
        except (TypeError, ValueError):
            r = 0
        title = esc_txt(b.get("title") or b.get("id") or "元素")
        src = esc_txt(b.get("source") or b.get("from") or "")
        note = esc_txt(b.get("note") or "")
        bits.append({"cls": cls, "r": r, "title": title, "src": src, "note": note})
    tags = "".join(f"<span>{esc_txt(t)}</span>" for t in (c.get("tags") or []))
    note = esc_txt(c.get("note") or "收藏元素虚线绿框 · 自创虚线橙框")
    if not stance or not bits:
        return ""
    bits_html = "".join(f'<div class="{b["cls"]}" style="--r:{b["r"]}deg"><b>{b["title"]}</b><span class="src">{b["src"]}</span>{("<div>" + b["note"] + "</div>") if b["note"] else ""}</div>' for b in bits)
    tags_html = f'<div class="c-tags">{tags}</div>' if tags else ""
    if variant == "strip":
        chips_parts = []
        for b in bits:
            extra = (" fav" if " fav" in b["cls"] else "") + (" own" if " own" in b["cls"] else "")
            src_span = f'<span class="src">{b["src"]}</span>' if b["src"] else ""
            chips_parts.append(f'<span class="c-chip{extra}"><b>{b["title"]}</b>{src_span}</span>')
        chips = "".join(chips_parts)
        return f'<section class="collage strip in" style="animation-delay:.18s" aria-label="今日拼接"><div class="c-eye">今日拼接</div><p class="c-stance">{stance}</p><div class="c-strip" data-scroll-x>{chips}</div>{tags_html}<p class="c-why">{why}</p></section>'
    if variant == "fold":
        return f'<details class="collage fold in" style="animation-delay:.18s" aria-label="今日拼接"><summary><span class="c-eye">今日拼接</span><span class="c-stance">{stance}</span></summary><div class="c-body"><p class="c-why">{why}</p><div class="c-stage" style="--c-bg:{bg};--c-fg:{fg}"><div class="c-bits">{bits_html}</div></div>{tags_html}<p class="c-note">{note}</p></div></details>'
    return f'<section class="collage in" style="animation-delay:.18s" aria-label="今日拼接"><div class="c-eye">今日拼接</div><p class="c-stance">{stance}</p><p class="c-why">{why}</p><div class="c-stage" style="--c-bg:{bg};--c-fg:{fg}"><div class="c-bits">{bits_html}</div></div>{tags_html}<p class="c-note">{note}</p></section>'


cards, nav, seen_assets = [], [], set()
total_asset_bytes = 0
for f, s, meta in blocks:
    code = part(s, "code")
    if re.search(r"</textarea", code, re.I):
        ERR.append(f"{f}: code 不允许包含 </textarea")
        die()
    k = re.sub(r"[^A-Za-z0-9_-]", "-", str(meta["key"]))
    kind = meta.get("kind", "Web")
    fo = meta.get("focus")
    name_e = esc_txt(meta["name"])
    meta_url = safe_url(meta.get("url"))
    url_e = esc_txt(meta_url)
    params = "".join(f"<li>{esc_txt(p)}</li>" for p in meta.get("params", []))
    tags_html = "".join(f'<span class="tag">{esc_txt(t)}</span>' for t in meta.get("tags", []))
    thumb = f'<img class="thumb" src="{b64(meta["thumb"])}" alt="{name_e} 原站截图（对照）" loading="lazy">' if meta.get("thumb") else ""
    fo_cls = {"交互": "ix", "界面": "ui", "兼具": "both"}.get(fo or "", "")
    focus = f'<span class="focus f-{fo_cls}">{esc_txt(fo)}</span>' if fo else ""
    howfresh = ""
    if fo in ("交互", "兼具"):
        howfresh = f'<details><summary>怎么操作 · 为什么新鲜</summary><dl class="hf"><dt>怎么操作</dt><dd>{esc_txt(meta.get("how", ""))}</dd><dt>为什么新鲜</dt><dd>{esc_txt(meta.get("fresh", ""))}</dd></dl></details>'
    knobs = render_knobs(meta) if kind in ("Web", "macOS") else ""
    code_block = ""
    if code:
        rows_cnt = min(18, code.count(chr(10)) + 2)
        code_block = f'''<details><summary>关键代码 · 可复制给 AI</summary>
<textarea class="code" id="code-{k}" readonly spellcheck="false" rows="{rows_cnt}">{code}</textarea>
<div class="code-bar"><button type="button" class="pri" data-copy="#code-{k}">复制代码</button><button type="button" data-copy="#code-{k}" data-mode="ai">复制给 AI</button></div>
</details>'''
    cls_chip = " app" if kind == "App" else (" macos" if kind == "macOS" else "")
    nav.append(f'<a href="#b-{k}" class="chip{cls_chip}">{esc_txt(meta["name"].split(" · ")[0])}</a>')
    sig_id = esc_txt(f"design:{date}:{k}")
    tags_attr = esc_txt(",".join(str(x) for x in (meta.get("tags") or [])))
    ref_txt = esc_txt(meta.get("ref", "原站"))
    ref_link = f'<a href="{url_e}" target="_blank" rel="noopener">{ref_txt} ↗</a>' if url_e else f'<span>{ref_txt}</span>'
    cards.append(f'''<article class="block design in" id="b-{k}" data-sig-id="{sig_id}" data-site="{name_e}" data-url="{url_e}" data-kind="{esc_txt(kind)}" data-focus="{esc_txt(fo or '')}" data-tags="{tags_attr}">
<header class="bh"><span class="kind {esc_txt(kind.lower())}">{esc_txt(kind)}</span>{focus}<h2>{name_e}</h2><span class="sub">{esc_txt(meta.get("subtitle", ""))}</span></header>
<div class="demo d-{k}">{part(s, "demo")}</div>
<div class="bb"><p class="why">{esc_txt(meta.get("why", ""))}</p><div class="tags">{tags_html}</div>
<div class="ref">{thumb}<div class="links">{ref_link}<span class="note">{esc_txt(meta.get("note", ""))}</span></div></div>
<div class="act"><span class="df-stars" aria-label="评分"></span><button class="df-fav" type="button"></button></div>
{howfresh}
<details><summary>关键参数</summary><ul class="params">{params}</ul></details>
{knobs}
{code_block}
</div></article>''')
    for r in re.findall(r'(?:data-src|data-b64|src|poster)="(?:inline:)?([^"]+)"', part(s, "demo")) + ([meta["thumb"]] if meta.get("thumb") else []):
        if r not in seen_assets and os.path.exists(r):
            seen_assets.add(r)
            total_asset_bytes += os.path.getsize(r)

cards = [re.sub(r'poster="inline:([^"]+)"', lambda m: 'poster="' + b64(m.group(1)) + '"', c) for c in cards]
shortnote = ""
if (IS_V3 or IS_V4) and len(blocks) < TARGET_COUNT:
    rs = [m.get("short_reason") for _, _, m in blocks if m.get("short_reason")]
    if os.path.exists(os.path.join(A.blocks, "_short.json")):
        rs.append(json.load(open(os.path.join(A.blocks, "_short.json"))).get("short_reason"))
    shortnote = f'<p class="short in">本期 {len(blocks)} 条（目标 {TARGET_COUNT} 条）：{esc_txt(rs[-1])}</p>'

collage = render_collage(os.path.join(A.blocks, "_collage.json"), opening)
lay = (LAYOUT or {}).get("layout") or "list"
dims = (LAYOUT or {}).get("dims") or {}
diffs = (LAYOUT or {}).get("diffs") or {}
blocks_html = shortnote + "\n".join(cards)
diffs_attr = "|".join(f"{k}:{esc_txt(diffs.get(k, ''))}" for k in DIFF_KEYS)

t = open("template.html", encoding="utf-8").read()
t = (
    t.replace("{{DATE}}", date)
    .replace("{{NAV}}", "".join(nav))
    .replace("{{BLOCKS}}", blocks_html)
    .replace("{{COUNT}}", str(len(blocks)))
    .replace("{{COLLAGE}}", collage)
    .replace("{{LAYOUT}}", lay)
    .replace("{{INDEX_WALL}}", "")
    .replace("{{DECK_DOTS}}", "")
    .replace("{{DIFFS_ATTR}}", diffs_attr)
    .replace("{{OPENING}}", opening)
)

bad = re.findall(r"&(?:amp|lt|gt|quot|apos|nbsp|#\d+|#x[0-9a-f]+);", t, re.I)
assert not bad, f"HTML 实体会被连接器还原: {set(bad)}"
out = A.out or os.path.abspath(f"{date}.html")
out_tmp = f"{out}.tmp.{os.getpid()}"
with open(out_tmp, "w", encoding="utf-8") as of:
    of.write(t)
os.replace(out_tmp, out)

mb = (total_asset_bytes + len(t.encode())) / 1e6
print(f"[build] {out} {len(t)} bytes, {len(blocks)} blocks；html+外置素材合计约 {mb:.2f}MB")
for x in WARN:
    print("  ⚠", x)

# 记录冷却历史（正式输出、--record-history 或 --export-feed 时记录）
should_record = A.record_history or bool(A.export_feed) or (os.path.abspath(out) == os.path.abspath(f"{date}.html"))
if should_record and not ERR:
    hist_data = {"entries": []}
    if os.path.exists(A.history):
        try:
            with open(A.history, encoding="utf-8") as hf:
                hist_data = json.load(hf)
        except Exception:
            pass
    ents = [e for e in hist_data.get("entries", []) if e.get("date") != date]
    ents.append({
        "date": date,
        "sites": [site_of(m.get("name", ""), m.get("url", "")) for _, _, m in blocks],
        "elements": sorted({str(x).lower() for _, _, m in blocks for x in (m.get("elements", []) + [m.get("key")]) if x}),
    })
    ents.sort(key=lambda e: e.get("date") or "")
    htmp = f"{A.history}.tmp.{os.getpid()}"
    with open(htmp, "w", encoding="utf-8") as hf:
        hf.write(json.dumps({"entries": ents[-60:]}, ensure_ascii=False, indent=2) + "\n")
    os.replace(htmp, A.history)

if A.export_feed:
    feed_items = []
    for f, s, m in blocks:
        demo_html = part(s, "demo")
        code = part(s, "code")
        k = re.sub(r"[^A-Za-z0-9_-]", "-", str(m["key"]))
        kind = m.get("kind", "Web")
        payload = {
            "how": m.get("how"),
            "fresh": m.get("fresh"),
            "params": m.get("params") or [],
            "knobs": m.get("knobs") or [],
            "code": code,
            "ref": m.get("ref") or "原站",
        }
        # 向后兼容透传 Design Vault 可选检索语义字段与原子拆解
        for opt_k in (
            "category", "patterns", "use_cases", "aesthetic",
            "motion_level", "surface_tone", "design_principle",
            "retrieval_queries", "adapt_notes", "avoid_when", "atoms",
        ):
            if m.get(opt_k) is not None:
                payload[opt_k] = m[opt_k]
        if kind in ("Web", "macOS"):
            payload["demo_html"] = demo_html
        else:
            ms_src = re.search(r'data-src="([^"]+)"', demo_html)
            ms_b64 = re.search(r'data-b64="([^"]+)"', demo_html)
            ms_pos = re.search(r'poster="(?:inline:)?([^"]+)"', demo_html)
            ms_img = re.search(r'<img[^>]*\ssrc="([^"]+)"', demo_html)
            if ms_src:
                payload["video_src"] = "/design/" + ms_src.group(1).lstrip("/")
            if ms_b64:
                payload["video_b64"] = "/design/" + ms_b64.group(1).lstrip("/")
            if ms_pos:
                payload["poster"] = "/design/" + ms_pos.group(1).lstrip("/")
            elif ms_img:
                payload["poster"] = "/design/" + ms_img.group(1).lstrip("/")
        feed_items.append({
            "item_id": f"design:{date}:{k}",
            "channel": "design",
            "source": "design",
            "kind": kind,
            "focus": m.get("focus") or "交互",
            "title": m["name"],
            "summary": m.get("why") or m.get("subtitle") or "",
            "url": safe_url(m.get("url")),
            "author": m["name"].split(" · ")[0].strip(),
            "topic": f"design:{kind.lower()}",
            "tags": m.get("tags") or [],
            "entities": m.get("elements") or [],
            "base_score": 68.0,
            "payload": payload,
            "date": date,
        })
    ftmp = f"{A.export_feed}.tmp.{os.getpid()}"
    with open(ftmp, "w", encoding="utf-8") as ff:
        ff.write(json.dumps({"items": feed_items}, ensure_ascii=False, indent=2))
    os.replace(ftmp, A.export_feed)
    print(f"[build] 已导出 feed 载荷 → {A.export_feed} ({len(feed_items)} 条)")

if A.check:
    r = subprocess.run([sys.executable, "tools/check.py", out])
    sys.exit(r.returncode)
