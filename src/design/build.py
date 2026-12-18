#!/usr/bin/env python3
"""每日设计灵感页构建器 v5（支持历史 v3/v4 归档）。

用法:
  python3 build.py 2026-12-10 [--allow-short] [--blocks DIR] [--out FILE] [--export-feed FILE] [--check]

规则分层（向后兼容旧日期页面）：
- --batch am/pm：v5 早晚独立构建，每批 5–8 条，兼具 ≤2；
- 2026-12-19 起按 sources.yaml 校验平台，6–8 条交互/界面各 ≥3，5 条各 ≥2；
- date < 2026-11-01：旧 4 条规则（Web>=2, App>=2）
- 2026-11-01 <= date < 2026-12-10：8 条规则（Web=4, App=4，交互>=4，界面>=3）
- date >= 2026-12-10（设计灵感 2.0）：
  * 旧无批次模式固定 10 条，支持 kind in ("Web", "macOS", "App")；
  * focus in ("交互", "界面", "兼具")（兼具 <= 2），要求 交互 >= 4、界面 >= 3；
  * Web / macOS 为可交互 live demo（推荐带 knobs 与 <!--code-->）；
  * App 为原图/原视频（支持外置 .mp4 data-src 与兼容旧 data-b64）；
  * v5 从 2026-12-12 起，目录按具体作品去重，产品按站点冷却。
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import fcntl
import glob
import json
import mimetypes
import os
import re
import subprocess
import sys
from urllib.parse import urlparse

sys.stdout.reconfigure(line_buffering=True)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

ap = argparse.ArgumentParser()
ap.add_argument("date", nargs="?", default="2026-10-13")
ap.add_argument("--batch", help="批次标识，如 am 或 pm")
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
IS_V5_2 = date >= "2026-12-19"
if A.batch is not None or IS_V5_2:
    if A.batch is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", A.batch):
        ap.error("batch 必须是 1–32 位字母、数字、下划线或短横线")
    try:
        if _dt.date.fromisoformat(date).isoformat() != date:
            raise ValueError
    except ValueError:
        ap.error("date 必须为 YYYY-MM-DD")
    import yaml
    with open("sources.yaml", encoding="utf-8") as cfg_file:
        config = yaml.safe_load(cfg_file)
    category_quota = config["category_quota"]
    if A.batch:
        A.allow_short = False
DEFAULT_OUT = f"{date}-{A.batch}.html" if A.batch else f"{date}.html"
IS_V3 = "2026-11-01" <= date < "2026-12-10"
IS_V4 = bool(A.batch) or date >= "2026-12-10"
IS_V5 = bool(A.batch) or date >= "2026-12-12"
if IS_V5:
    sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
    from dd_common.paths import portal_bin_dir
    sys.path.insert(0, str(portal_bin_dir()))
    import prefs
TARGET_COUNT = 10 if IS_V4 else (8 if IS_V3 else 4)
COOLDOWN_DAYS = 30 if IS_V4 else 1
VALID_CATEGORIES = ("motion", "interaction", "card", "color_surface", "typography", "layout", "navigation", "component")
VALID_PRESENTATIONS = ("hybrid", "demo", "media")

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


_VIDEO_EXTS = (".mp4", ".webm", ".mov")
_ENTITY_RE = re.compile(r"&(?:amp|lt|gt|quot|apos|nbsp|#\d+|#x[0-9a-f]+);", re.I)


def b64(p):
    mime = mimetypes.guess_type(p)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(open(p, "rb").read()).decode()


def _is_remote_or_vault_media(u):
    s = str(u or "").strip()
    if not s or ".." in s or "\x00" in s:
        return False
    return s.startswith(("http://", "https://", "/api/vault/media/", "/api/vault/media-file/", "/design/"))


def _is_external_ref(u):
    s = str(u or "").strip()
    return s.startswith(("data:", "blob:")) or _is_remote_or_vault_media(s)


def _effective_presentation(meta, demo_html):
    pres = str(meta.get("presentation") or "").strip().lower()
    if pres:
        return pres
    if meta.get("kind") == "App":
        return "media"
    has_ref = bool(meta.get("thumb") or meta.get("ref_media") or meta.get("poster") or meta.get("video_src"))
    if has_ref and demo_html:
        return "hybrid"
    if has_ref:
        return "media"
    return "demo"


def _check_video_attrs(fname, html_frag):
    for v in re.findall(r"<video[^>]*>", html_frag):
        for att in ("muted", "loop", "playsinline"):
            if not re.search(r"\b%s\b" % att, v):
                ERR.append(f"{fname}: <video> 缺 {att}")
        if 'preload="metadata"' not in v and 'preload="none"' not in v:
            ERR.append(f"{fname}: <video> 要 preload=\"metadata\"（懒加载）")


def part(s, tag):
    m = re.search(r"<!--%s-->(.*?)<!--/%s-->" % (tag, tag), s, re.S)
    return m.group(1).strip() if m else ""


def site_of(name, url):
    if IS_V5:
        host, path = prefs.design_url_parts(url)
        if host:
            return host + path if prefs.directory_host(url, v52=IS_V5_2) else host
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
    # 历史和 feed 共用同一子题名，空白值不计入配额。
    if isinstance(meta.get("subtopic"), str):
        meta["subtopic"] = meta["subtopic"].strip().lower() or None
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
        if A.batch:
            low, high = config["batch_min"], config["batch_max"]
            if not low <= total_n <= high:
                ERR.append(f"批次 {A.batch} 共 {total_n} 条，需要 {low}–{high} 条")
        elif IS_V5_2:
            low, high = 2 * config["batch_min"], 2 * config["batch_max"]
            if not low <= total_n <= high and not (total_n < low and A.allow_short and short):
                ERR.append(f"全天共 {total_n} 条，需要 {low}–{high} 条")
        elif total_n > 10:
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

    min_ix, min_ui = (2, 2) if A.batch else (4, 3)
    max_both = 2 if IS_V4 else 1
    if IS_V5_2:
        limits, focus = prefs.design_quotas(config, A.batch, len(blocks))
        min_ix, min_ui, max_both = focus["min_ix"], focus["min_ui"], focus["max_both"]
        for kind, rule in limits.items():
            count = kinds.count(kind)
            # 无批次构建仅约束 App/macOS 下限和 Web 上限，保留旧的 10 条入口。
            if (A.batch or kind != "Web") and count < rule["min"]:
                ERR.append(f"平台配额不足：{kind}={count}，要求 {kind}≥{rule['min']}")
            if (A.batch or kind == "Web") and count > rule["max"]:
                ERR.append(f"平台配额超限：{kind}={count}，要求 {kind}≤{rule['max']}")

        brands = set()
        for f, _, m in blocks:
            if prefs.design_url_parts(m.get("url"))[0] != "mobbin.com":
                continue
            brand = str(m.get("name") or "").split(" · ")[0].strip().casefold()
            if not brand or brand in brands:
                ERR.append(f"{f}: Mobbin 同批 App 品牌缺失或重复：{brand}")
            brands.add(brand)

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
                if not isinstance(m.get(fld), str) or len(m[fld].strip()) < 8:
                    ERR.append(f"{f}: 交互类要写 meta.{fld}（「{lab}」一句话，≥8 字）")
        if fo in ("界面", "兼具"):
            ui += 1
        if fo == "兼具":
            both += 1
    if both > max_both:
        ERR.append(f"兼具 {both} 条，最多允许 {max_both} 条")
    need = []
    if ix < min_ix:
        need.append(f"交互 {ix}/{min_ix}")
    if ui < min_ui:
        need.append(f"界面 {ui}/{min_ui}")
    if need and (IS_V5_2 or not (A.allow_short and short)):
        ERR.append("focus 覆盖不够：" + "；".join(need))
    elif need:
        WARN.append("focus 不足已放行：" + "；".join(need))

    # 素材校验：v5 允许 Web/macOS 走 media（原站高清实拍）或 token 舞台（palette/type_scale），不再硬逼盲搓 demo
    strict_v5_mode = IS_V5_2 or (IS_V5 and not (A.allow_short and short))
    cat_hist: dict[str, int] = {}
    for f, s, m in blocks:
        d = part(s, "demo")
        code_txt = part(s, "code")
        k = m.get("kind")
        cat = str(m.get("category") or "").strip().lower()
        if IS_V5:
            if cat in VALID_CATEGORIES:
                cat_hist[cat] = cat_hist.get(cat, 0) + 1
            elif strict_v5_mode:
                ERR.append(f"{f}: v5 要求 meta.category 必填且为 {list(VALID_CATEGORIES)} 之一，现在是 {m.get('category')!r}")
            else:
                WARN.append(f"{f}: 缺少 v5 meta.category（--allow-short 暂放行）")

        pres = _effective_presentation(m, d)
        if IS_V5:
            # App 的 demo 区块是原始图像/录像外壳，不导出为 demo_html。
            demo = d if k in ("Web", "macOS") and pres != "media" else ""
            issues = prefs.design_quality_issues(
                m.get("url"), {**m, "category": cat, "demo_html": demo, "code": code_txt}, date=date
            )
            if issues:
                (ERR if strict_v5_mode else WARN).append(f"{f}: {', '.join(issues)}")
                m.update(fidelity="sketch", fidelity_issues=issues, default_view="media")
        has_token_stage = bool(m.get("palette") or m.get("type_scale"))
        if pres not in VALID_PRESENTATIONS:
            ERR.append(f"{f}: meta.presentation 必须是 {list(VALID_PRESENTATIONS)} 之一，现在是 {pres!r}")

        if IS_V5 and "knobs" in m and m.get("knobs") is not None:
            raw_knobs = m.get("knobs")
            if not isinstance(raw_knobs, list):
                ERR.append(f"{f}: meta.knobs 必须是对象数组")
            else:
                for ki, ko in enumerate(raw_knobs):
                    if not isinstance(ko, dict):
                        ERR.append(f"{f}: meta.knobs[{ki}] 必须是包含 var 与 label 的对象，禁止字符串草稿")
                        continue
                    raw_kv = str(ko.get("var") or ko.get("name") or "").strip().lstrip("-")
                    kv = "--" + raw_kv if raw_kv else ""
                    if not re.fullmatch(r"--[a-zA-Z0-9_-]+", kv) or not str(ko.get("label") or "").strip():
                        ERR.append(f"{f}: meta.knobs[{ki}] 缺少合法 var(--name) 或 label")
                    elif d and not re.search(rf"var\s*\(\s*{re.escape(kv)}(?=\s*[,)])", d, re.I):
                        ERR.append(f"{f}: meta.knobs[{ki}] 变量 {kv} 未在 <!--demo--> 中通过 var({kv}) 引用")

        if k in ("Web", "macOS"):
            if IS_V5 and (pres == "media" or (pres == "demo" and has_token_stage and not d)):
                if pres == "media":
                    mrefs = [x for x in (m.get("ref_media"), m.get("thumb"), m.get("poster"), m.get("video_src")) if x]
                    mrefs += re.findall(r'(?:data-src|data-b64|src|poster)="(?:inline:)?([^"]+)"', d)
                    if not mrefs:
                        ERR.append(f"{f}: {k} presentation=media 条目必须提供原站截图或录屏路径")
                    for mr in mrefs:
                        if not _is_external_ref(mr) and not os.path.exists(mr):
                            ERR.append(f"{f}: 对照素材文件不存在：{mr}")
                    _check_video_attrs(f, d)
            else:
                if len(d) < 120 or not re.search(r"<script|:hover|:active|animation|transition|@keyframes", d):
                    ERR.append(f"{f}: {k} 条目要有可交互的 live demo（HTML+CSS 动效/JS）")
                elif IS_V5:
                    if not re.search(r"<style\b", d, re.I):
                        ERR.append(f"{f}: v5 交互 demo 必须包含独立 <style> 块，禁止单行内联线框")
                    if strict_v5_mode and len(d) < 320:
                        ERR.append(f"{f}: v5 交互 demo 过短（{len(d)} < 320 字符），若不适合复刻请改为 presentation=\"media\" 展示原站实拍")
                    if strict_v5_mode and code_txt and "\n" not in code_txt and "<" not in code_txt and "{" not in code_txt:
                        ERR.append(f"{f}: <!--code--> 不能是单行伪代码描述，须提供真实可运行片段")
                    if pres == "hybrid":
                        hrefs = [x for x in (m.get("ref_media"), m.get("thumb"), m.get("poster"), m.get("video_src")) if x]
                        if not hrefs:
                            ERR.append(f"{f}: presentation=hybrid 必须提供原站对照截图或录屏（ref_media/thumb/poster/video_src）")
                        for hr in hrefs:
                            if not _is_external_ref(hr) and not os.path.exists(hr):
                                ERR.append(f"{f}: hybrid 对照素材文件不存在：{hr}")
        else:
            refs = re.findall(r'(?:data-src|data-b64|src|poster)="(?:inline:)?([^"]+)"', d)
            local = [r for r in refs if not _is_external_ref(r)]
            if not local and not re.search(r"<img|<video", d):
                ERR.append(f"{f}: App 条目要有本地视频或图片素材（assets/{date}/…）")
            for r in local:
                if not os.path.exists(r):
                    ERR.append(f"{f}: 素材文件不存在：{r}")
            _check_video_attrs(f, d)

    if IS_V5 and cat_hist:
        c_errs = []
        distinct = category_quota["batch_min_distinct"] if A.batch else 5
        cap = category_quota["batch_max_per_category"] if A.batch else 3
        if len(cat_hist) < distinct:
            c_errs.append(f"仅覆盖 {len(cat_hist)}/{distinct} 个不同 category（当前：{sorted(cat_hist.keys())}）")
        over = {ck: cv for ck, cv in cat_hist.items() if cv > cap}
        if over:
            c_errs.append(f"单个 category 超过 {cap} 条上限：{over}")
        if c_errs:
            if strict_v5_mode:
                ERR.append("v5 品类均衡未通过：" + "；".join(c_errs))
            else:
                WARN.append("v5 品类均衡暂放行（--allow-short）：" + "；".join(c_errs))

    # 历史校验与写回共用目录锁。即使早晚批同时构建，也不会读到同一份旧快照。
    history_fd = os.open(os.path.dirname(A.history), os.O_RDONLY)
    fcntl.flock(history_fd, fcntl.LOCK_EX)
    # 30 天（v4）/ 上一期（v3）去重
    psites, pel = set(), set()
    if os.path.exists(A.history):
        try:
            hist = json.load(open(A.history, encoding="utf-8"))
            d0 = _dt.date.fromisoformat(date)
            cutoff = (d0 - _dt.timedelta(days=COOLDOWN_DAYS)).isoformat()
            ents = [
                row for row in hist.get("entries") or []
                if row.get("date") and (cutoff <= row["date"] < date or
                                        (row["date"] == date and (row.get("batch") or None) != A.batch))
            ]
            if not IS_V4 and ents:
                ents = [max(ents, key=lambda r: r["date"])]
            for row in ents:
                for x in row.get("sites") or []:
                    site = str(x).lower()
                    if IS_V5 and "." in site:
                        site = site_of(site, site if "://" in site else "https://" + site)
                    psites.add(site)
                pel |= {str(x).strip().lower() for x in (row.get("elements") or [])}
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            ERR.append(f"冷却历史读取失败，保留原文件：{exc}")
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
        cur_els = {str(x).strip().lower() for x in (m.get("elements", []) + [m.get("key")]) if x}
        dup = cur_els & pel
        if dup:
            ERR.append(f"{f}: 元素 {sorted(dup)} 在冷却期内用过")
        if A.batch:
            pel.update(cur_els)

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
    thumb_raw = str(meta.get("thumb") or "").strip()
    if thumb_raw:
        if _is_remote_or_vault_media(thumb_raw):
            thumb = f'<img class="thumb" src="{esc_txt(thumb_raw)}" alt="{name_e} 原站截图（对照）" loading="lazy">'
        elif os.path.exists(thumb_raw):
            thumb = f'<img class="thumb" src="{b64(thumb_raw)}" alt="{name_e} 原站截图（对照）" loading="lazy">'
        else:
            ERR.append(f"{f}: meta.thumb 文件不存在：{thumb_raw}")
            thumb = ""
    else:
        thumb = ""
    demo_inner = part(s, "demo")
    eff_pres = _effective_presentation(meta, demo_inner)
    if not demo_inner and eff_pres == "media":
        raw_v = str(meta.get("video_src") or "").strip()
        raw_ref = str(meta.get("ref_media") or meta.get("poster") or meta.get("thumb") or "").strip()
        if not raw_v and raw_ref and urlparse(raw_ref).path.lower().endswith(_VIDEO_EXTS):
            raw_v = raw_ref
            raw_ref = str(meta.get("poster") or meta.get("thumb") or "").strip()
        if raw_v:
            post_attr = f' poster="{esc_txt(raw_ref)}"' if raw_ref else ""
            demo_inner = f'<video muted loop playsinline preload="metadata" data-src="{esc_txt(raw_v)}"{post_attr}></video>'
        elif raw_ref:
            demo_inner = f'<img src="{esc_txt(raw_ref)}" alt="{name_e}" loading="lazy">'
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
    card_html = f'''<article class="block design in" id="b-{k}" data-sig-id="{sig_id}" data-site="{name_e}" data-url="{url_e}" data-kind="{esc_txt(kind)}" data-focus="{esc_txt(fo or '')}" data-tags="{tags_attr}">
<header class="bh"><span class="kind {esc_txt(kind.lower())}">{esc_txt(kind)}</span>{focus}<h2>{name_e}</h2><span class="sub">{esc_txt(meta.get("subtitle", ""))}</span></header>
<div class="demo d-{k}">{demo_inner}</div>
<div class="bb"><p class="why">{esc_txt(meta.get("why", ""))}</p><div class="tags">{tags_html}</div>
<div class="ref">{thumb}<div class="links">{ref_link}<span class="note">{esc_txt(meta.get("note", ""))}</span></div></div>
<div class="act"><span class="df-stars" aria-label="评分"></span><button class="df-fav" type="button"></button></div>
{howfresh}
<details><summary>关键参数</summary><ul class="params">{params}</ul></details>
{knobs}
{code_block}
</div></article>'''
    bad_ent = _ENTITY_RE.findall(card_html)
    if bad_ent:
        ERR.append(f"{f}: 含 HTML 实体（会被连接器还原）：{sorted(set(bad_ent))}")
    cards.append(card_html)
    # 排除已 base64 内联进 HTML 的 meta.thumb 与 poster="inline:..."，避免重复计入体积
    for r in re.findall(r'(?:data-src|data-b64|src|poster)="(?!inline:)([^"]+)"', demo_inner):
        if r not in seen_assets and not _is_external_ref(r) and os.path.exists(r):
            seen_assets.add(r)
            total_asset_bytes += os.path.getsize(r)

if ERR:
    die()

cards = [re.sub(r'poster="inline:([^"]+)"', lambda m: 'poster="' + b64(m.group(1)) + '"', c) for c in cards]
shortnote = ""
if not A.batch and (IS_V3 or IS_V4) and len(blocks) < TARGET_COUNT:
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

bad = _ENTITY_RE.findall(t)
if bad:
    ERR.append(f"渲染产物含 HTML 实体（会被连接器还原）：{sorted(set(bad))}")
    die()
out = A.out or os.path.abspath(DEFAULT_OUT)
out_tmp = f"{out}.tmp.{os.getpid()}"
with open(out_tmp, "w", encoding="utf-8") as of:
    of.write(t)
os.replace(out_tmp, out)

mb = (total_asset_bytes + len(t.encode())) / 1e6
print(f"[build] {out} {len(t)} bytes, {len(blocks)} blocks；html+外置素材合计约 {mb:.2f}MB")
for x in WARN:
    print("  ⚠", x)

if A.check:
    check = subprocess.run([sys.executable, "tools/check.py", out])
    if check.returncode:
        sys.exit(check.returncode)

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
        if A.batch:
            payload["batch"] = A.batch
        # 向后兼容透传 Design Vault 检索语义、展示保真配置与双模型溯源字段
        for opt_k in (
            "category", "subtopic", "patterns", "use_cases", "aesthetic",
            "motion_level", "surface_tone", "design_principle",
            "retrieval_queries", "adapt_notes", "avoid_when", "atoms",
            "presentation", "default_view", "stage_bg", "demo_scale",
            "design_width", "palette", "type_scale", "fidelity", "fidelity_issues", "craft_meta", "enriched_by",
            "hard_pass", "hard_failures", "platform",
        ):
            if m.get(opt_k) is not None:
                payload[opt_k] = m[opt_k]

        def _norm_asset_url(raw_u: str | None) -> str:
            sv = str(raw_u or "").strip()
            if not sv:
                return ""
            if _is_remote_or_vault_media(sv) or sv.startswith("/favorites/"):
                return sv
            return "/design/" + sv.lstrip("/")

        eff_pres = _effective_presentation(m, demo_html)
        ms_src = re.search(r'data-src="([^"]+)"', demo_html)
        ms_b64 = re.search(r'data-b64="([^"]+)"', demo_html)
        ms_pos = re.search(r'poster="(?:inline:)?([^"]+)"', demo_html)
        ms_img = re.search(r'<img[^>]*\ssrc="([^"]+)"', demo_html)
        v_src = m.get("video_src") or (ms_src.group(1) if ms_src else None)
        ref_raw = m.get("ref_media")
        if ref_raw and urlparse(str(ref_raw)).path.lower().endswith(_VIDEO_EXTS):
            if not v_src:
                v_src = ref_raw
            ref_raw = None
        p_src = ref_raw or m.get("poster") or m.get("thumb") or (ms_pos.group(1) if ms_pos else None) or (ms_img.group(1) if ((kind == "App" or eff_pres == "media") and ms_img) else None)
        if v_src:
            payload["video_src"] = _norm_asset_url(v_src)
        if ms_b64:
            payload["video_b64"] = _norm_asset_url(ms_b64.group(1))
        if p_src:
            payload["poster"] = _norm_asset_url(p_src)
        if kind in ("Web", "macOS") and demo_html and eff_pres != "media":
            payload["demo_html"] = demo_html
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

# 构建或检查失败不消耗配额，重跑仅替换原日期、批次。
should_record = A.record_history or bool(A.export_feed) or os.path.abspath(out) == os.path.abspath(DEFAULT_OUT)
if should_record and not ERR:
    hist_data = {"entries": []}
    if os.path.exists(A.history):
        with open(A.history, encoding="utf-8") as hf:
            hist_data = json.load(hf)
    ents = [e for e in hist_data.get("entries", [])
            if (e.get("date"), e.get("batch") or None) != (date, A.batch)]
    ents.append({
        "date": date, "batch": A.batch,
        "sites": [site_of(m.get("name", ""), m.get("url", "")) for _, _, m in blocks],
        "elements": sorted({str(x).strip().lower() for _, _, m in blocks for x in (m.get("elements", []) + [m.get("key")]) if x}),
        "categories": [str(m.get("category")).strip().lower() for _, _, m in blocks if m.get("category")],
        "kinds": kinds,
        "subtopics": [m["subtopic"] for _, _, m in blocks if m.get("subtopic")],
    })
    ents.sort(key=lambda e: (e.get("date") or "", e.get("batch") or ""))
    htmp = f"{A.history}.tmp.{os.getpid()}"
    with open(htmp, "w", encoding="utf-8") as hf:
        hf.write(json.dumps({"entries": ents[-120:]}, ensure_ascii=False, indent=2) + "\n")
    os.replace(htmp, A.history)

if IS_V3 or IS_V4:
    os.close(history_fd)
