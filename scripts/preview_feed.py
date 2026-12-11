#!/usr/bin/env python3
"""DiaoDaily Feed v2.0 本地一键预览脚本（零配置、使用临时 SQLite，绝不碰生产库）。

用法：
  python3 scripts/preview_feed.py --port 8787
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORTAL_BIN = ROOT / "src" / "daily-portal" / "bin"
THEMES_DIR = ROOT / "src" / "daily-portal" / "web" / "themes"


def _sample_items(today: str | None = None) -> list[dict]:
    now = datetime.datetime.now(datetime.timezone.utc)
    iso = lambda h: (now - datetime.timedelta(hours=h)).isoformat()
    today = today or (now + datetime.timedelta(hours=8)).date().isoformat()
    items: list[dict] = []

    # 1) 优先加载 local-data 中的真实近期 X / public 样本（若有）
    x_sample = ROOT / "local-data" / "vps-inbox-samples" / "items-2026-12-08.json"
    if x_sample.is_file():
        doc = json.loads(x_sample.read_text(encoding="utf-8"))
        for idx, it in enumerate(doc.get("items") or []):
            items.append({
                "item_id": f"x:{it['id']}",
                "channel": "news",
                "source": "x",
                "title": it["title"],
                "summary": it.get("summary") or "",
                "url": it.get("url") or "",
                "author": it.get("handle") or "",
                "topic": it.get("topic") or "AI",
                "tags": [it.get("cat") or "实测"],
                "base_score": 76.0 - idx * 2,
                "muse_scores": {"info_gap": 8.8, "actionability": 8.2, "relevance": 9.0, "slop_risk": 1.0, "fit_reason": "一手实测与避坑信息差"},
                "published_at": iso(idx + 1),
                "date": today,
            })
    else:
        items.append({
            "item_id": "x:demo-1", "channel": "news", "source": "x",
            "title": "搬瓦工 Reality 节点被刷 190G 流量排障",
            "summary": "8443 端口把 SNI 设为微软官网（Akamai CDN）被当跳板跑满 30MB/s；换同地区小众 TLS 1.3 站后流量立即归零。",
            "url": "https://x.com/InfiCheesy/status/2129861594402398326", "author": "InfiCheesy",
            "tags": ["vps", "reality"], "base_score": 78.0, "published_at": iso(2), "date": today,
        })

    pub_sample = ROOT / "local-data" / "vps-inbox-samples" / "items-public-2026-12-03.json"
    if pub_sample.is_file():
        doc = json.loads(pub_sample.read_text(encoding="utf-8"))
        blog_added = False
        for idx, it in enumerate(doc.get("items") or []):
            if it.get("source") == "blog":
                if blog_added or "读书会" in it.get("title", ""):
                    continue
                blog_added = True
                items.append({
                    "item_id": it["id"], "channel": "blog", "source": "blog",
                    "title": it["title"], "summary": it.get("summary_zh") or it.get("summary") or "",
                    "url": it["url"], "author": it.get("author") or it.get("site") or "",
                    "tags": it.get("tags") or ["engineering"], "base_score": 72.0,
                    "published_at": iso(5), "date": today,
                })
            elif idx < 5:
                items.append({
                    "item_id": it["id"], "channel": "news", "source": it.get("source") or "github",
                    "title": it["title"], "summary": it.get("summary_zh") or it.get("summary") or "",
                    "url": it["url"], "author": it.get("author") or "",
                    "tags": it.get("tags") or [], "base_score": 66.0,
                    "published_at": iso(idx + 3), "date": today,
                })

    # 2) 内置 10 条设计灵感 2.0 示例（Web + macOS Live Demo + App，自由配比）
    demo_specs = [
        ("Web", "交互", "dub-blur-pill", "Dub · 模糊缩放标签切换", "https://dub.co", "blur(3px)+scale(.96) 过渡让徽标切换几乎无闪烁感。",
         """<div class="demo" data-replay style="text-align:center"><style>.pill{display:inline-flex;gap:8px;padding:10px 16px;border-radius:999px;background:#111;color:#fff;font-weight:600;cursor:pointer;transition:transform .22s cubic-bezier(.16,1,.3,1),filter var(--dur,280ms) ease}.pill:active{transform:scale(.95)}.swap{display:inline-block;transition:filter var(--dur,280ms) ease,opacity var(--dur,280ms) ease}.swap.out{filter:blur(4px);opacity:0}</style><button class="pill" id="pbtn"><span class="swap" id="ptxt">Dub.co · 点击切换</span></button><button class="replay">重播</button><script>const labels=["Dub.co · 短链分析","Linear · 键盘命令流","Paper · 无限画布"];let i=0;const b=document.getElementById("pbtn"),t=document.getElementById("ptxt");b.onclick=()=>{t.classList.add("out");setTimeout(()=>{i=(i+1)%labels.length;t.textContent=labels[i];t.classList.remove("out")},180)};</script></div>""",
         [{"var": "--dur", "label": "模糊过渡 ms", "type": "range", "min": 120, "max": 700, "step": 20, "value": 280, "unit": "ms"}]),
        ("macOS", "交互", "raycast-kbd", "Raycast · macOS 快捷键命令面板", "https://www.raycast.com", "原生毛玻璃面板 + 快捷键按压回弹 + 实时命令过滤。",
         """<div class="demo" data-replay><style>.rc-inp{width:100%;padding:10px 12px;border:0;border-bottom:1px solid rgba(0,0,0,.08);font-size:14px;outline:none;background:transparent}.rc-row{display:flex;justify-content:space-between;padding:8px 12px;border-radius:8px;font-size:13px;cursor:pointer}.rc-row:hover,.rc-row.on{background:rgba(0,0,0,.06)}.kbd{font:600 11px ui-monospace,monospace;padding:2px 6px;border-radius:5px;border:1px solid rgba(0,0,0,.15);background:#fff}</style><input class="rc-inp" placeholder="输入命令过滤，如 clip / window..." oninput="f(this.value)"><div id="rcl"><div class="rc-row on"><span>剪贴板历史</span><span class="kbd">⌘ ⇧ V</span></div><div class="rc-row"><span>窗口左半屏</span><span class="kbd">⌃ ⌥ ←</span></div><div class="rc-row"><span>截图并标注</span><span class="kbd">⌘ ⇧ 4</span></div></div><script>function f(q){document.querySelectorAll("#rcl .rc-row").forEach(r=>{r.style.display=r.textContent.toLowerCase().includes(q.toLowerCase())?"flex":"none"})}</script></div>""",
         []),
        ("macOS", "界面", "things-soft-card", "Things 3 · 三层柔影任务卡", "https://culturedcode.com/things", "用极低不透明度的三层叠加阴影做出纸张浮起质感。",
         """<div class="demo"><style>.tc{padding:14px 16px;border-radius:12px;background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.04),0 6px 16px rgba(0,0,0,.06),0 18px 32px -12px rgba(0,0,0,.08);display:flex;align-items:center;gap:10px}.ck{width:18px;height:18px;border-radius:5px;border:1.5px solid #cbd5e1;cursor:pointer;display:grid;place-items:center}.ck.on{background:#2563eb;border-color:#2563eb;color:#fff}</style><div class="tc"><div class="ck" onclick="this.classList.toggle('on');this.textContent=this.classList.contains('on')?'✓':''"></div><div><b>上线 DiaoDaily v2.0 信息流</b><div style="font-size:12px;color:#64748b">三层柔影 + 零打卡体验</div></div></div></div>""",
         []),
        ("Web", "兼具", "emil-drawer", "Emil Kowalski · 弹性抽屉手感", "https://emilkowal.ski", "按压回弹弹簧曲线 + 背景轻缩放，手机端单手最顺滑的弹层手感。",
         """<div class="demo"><style>.dr-btn{padding:10px 18px;border-radius:999px;border:0;background:#18181b;color:#fff;font-weight:600;cursor:pointer}.sheet{margin-top:12px;padding:12px;border-radius:14px;background:#fff;border:1px solid #e4e4e7;transform:translateY(14px) scale(.97);opacity:0;transition:all .35s cubic-bezier(.32,.72,0,1)}.sheet.open{transform:none;opacity:1}</style><button class="dr-btn" onclick="document.getElementById('sh').classList.toggle('open')">展开 / 收起抽屉</button><div class="sheet open" id="sh"><b>Vaul Drawer Feel</b><p style="font-size:12.5px;color:#52525b;margin:4px 0 0">cubic-bezier(.32, .72, 0, 1)</p></div></div>""",
         []),
        ("macOS", "交互", "alcove-notch", "Alcove · 刘海灵动岛展开胶囊", "https://tryalcove.com", "悬停或点击刘海区域弹性展开音频播放与快捷控制条。",
         """<div class="demo" style="text-align:center"><style>.notch{margin:0 auto;width:var(--nw,160px);padding:10px 16px;border-radius:20px;background:#09090b;color:#fff;cursor:pointer;transition:width .38s cubic-bezier(.22,1,.36,1),padding .38s}.notch.open{width:290px;padding:14px 18px}.ndet{display:none;margin-top:8px;font-size:12px;color:#a1a1aa}.notch.open .ndet{display:block}</style><div class="notch" onclick="this.classList.toggle('open')"><b>● 正在播放 · Ambient Focus</b><div class="ndet">轻点收起 · 模拟 macOS 灵动刘海</div></div></div>""",
         []),
        ("Web", "界面", "linear-list", "Linear · 高密度键盘状态列表", "https://linear.app", "1px 细线 + 状态徽标 + 极窄行距，信息密度极高却毫不杂乱。",
         """<div class="demo" style="width:min(100%,340px)"><style>.ln{display:grid;gap:6px}.ln-r{display:flex;align-items:center;justify-content:space-between;padding:8px 10px;border-radius:8px;background:#fff;border:1px solid #e4e4e7;font-size:13px}.dot{width:8px;height:8px;border-radius:999px;background:#10b981;display:inline-block;margin-right:6px}</style><div class="ln"><div class="ln-r"><span><i class="dot"></i>DIA-201 Feed Ranker</span><span style="color:#71717a">Done</span></div><div class="ln-r"><span><i class="dot" style="background:#f59e0b"></i>DIA-202 Weekly Skins</span><span style="color:#71717a">Active</span></div></div></div>""",
         []),
        ("Web", "交互", "apple-pill-tab", "Segmented Pill · 滑动指示器页签", "https://minimal.gallery", "指示器使用布局坐标动态追踪，切换时弹性平滑滑移。",
         """<div class="demo"><style>.seg{position:relative;display:inline-flex;padding:4px;border-radius:999px;background:#e4e4e7}.seg button{position:relative;z-index:1;border:0;background:transparent;padding:7px 14px;font-size:13px;font-weight:600;cursor:pointer}.ind{position:absolute;top:4px;bottom:4px;left:4px;border-radius:999px;background:#fff;box-shadow:0 2px 6px rgba(0,0,0,.1);transition:transform .3s cubic-bezier(.22,1,.36,1),width .3s}</style><div class="seg" id="sg"><span class="ind" id="sgi"></span><button onclick="mv(0)">全部</button><button onclick="mv(1)">交互</button><button onclick="mv(2)">界面</button></div><script>function mv(k){const bs=document.querySelectorAll("#sg button"),i=document.getElementById("sgi"),b=bs[k];i.style.width=b.offsetWidth+"px";i.style.transform=`translateX(${b.offsetLeft-4}px)`}setTimeout(()=>mv(0),30)</script></div>""",
         []),
        ("Web", "界面", "vercel-status", "Vercel · 部署脉冲状态卡", "https://vercel.com", "极简 8px 绿色呼吸灯 + 等宽时间戳，清晰传达实时构建健康度。",
         """<div class="demo"><style>.vc{padding:14px 16px;border-radius:12px;background:#fff;border:1px solid #eaeaea;display:flex;align-items:center;gap:12px}.pulse{width:10px;height:10px;border-radius:999px;background:#0070f3;box-shadow:0 0 0 0 rgba(0,112,243,.5);animation:ps 1.8s infinite}@keyframes ps{70%{box-shadow:0 0 0 10px rgba(0,112,243,0)}100%{box-shadow:0 0 0 0 rgba(0,112,243,0)}}</style><div class="vc"><span class="pulse"></span><div><b>Production · Ready</b><div style="font:12px ui-monospace,monospace;color:#666">feed-v2 · 18ms p95</div></div></div></div>""",
         []),
        ("macOS", "交互", "cleanshot-bar", "CleanShot X · 悬浮标注工具条", "https://cleanshot.com", "深色半透明胶囊工具栏 + 一键高亮选中反馈。",
         """<div class="demo"><style>.cs{display:inline-flex;gap:6px;padding:6px 10px;border-radius:999px;background:#18181b;color:#f4f4f5}.cs button{border:0;background:transparent;color:inherit;padding:6px 10px;border-radius:999px;font-size:12px;cursor:pointer}.cs button.on{background:#3f3f46}</style><div class="cs"><button class="on" onclick="sel(this)">箭头</button><button onclick="sel(this)">马赛克</button><button onclick="sel(this)">高亮</button><button onclick="sel(this)">复制</button></div><script>function sel(b){b.parentElement.querySelectorAll("button").forEach(x=>x.classList.remove("on"));b.classList.add("on")}</script></div>""",
         []),
        ("Web", "界面", "craft-card", "Craft · 极简文档封面卡", "https://www.craft.do", "超柔和圆角 + 轻磨砂标签 + 克制留白，卡片本身即视觉焦点。",
         """<div class="demo"><style>.cc{width:240px;padding:18px;border-radius:18px;background:linear-gradient(155deg,#ffffff,#f3f4f8);border:1px solid rgba(0,0,0,.07);box-shadow:0 14px 30px -18px rgba(0,0,0,.22)}.ctag{display:inline-block;font-size:11px;padding:2px 8px;border-radius:999px;background:#eef2ff;color:#4f46e5;font-weight:600}</style><div class="cc"><span class="ctag">Design Spec</span><h4 style="margin:10px 0 4px;font-size:16px">2026 Feed Architecture</h4><p style="margin:0;font-size:12px;color:#6b7280">Clean · Tactile · Restraint</p></div></div>""",
         []),
    ]
    cat_by_key = {
        "dub-blur-pill": ("motion", {"mode": "dual_bakeoff", "spec_by": "grok", "winner": "grok", "scores": {"muse": 74, "grok": 88, "objective": 86, "final": 87}, "rounds": 2}),
        "raycast-kbd": ("navigation", {"mode": "dual_critic", "spec_by": "grok", "winner": "grok", "scores": {"muse": 71, "grok": 84, "objective": 82, "final": 83}, "rounds": 2}),
        "things-soft-card": ("card", {"mode": "dual_critic", "spec_by": "grok", "winner": "muse", "scores": {"muse": 85, "objective": 84, "final": 85}, "rounds": 1}),
        "emil-drawer": ("interaction", {"mode": "dual_bakeoff", "spec_by": "grok", "winner": "merged", "scores": {"muse": 80, "grok": 83, "merged": 89, "objective": 87, "final": 88}, "rounds": 2}),
        "alcove-notch": ("motion", {"mode": "dual_critic", "spec_by": "grok", "winner": "grok", "scores": {"muse": 69, "grok": 85, "objective": 84, "final": 85}, "rounds": 2}),
        "linear-list": ("layout", {"mode": "muse_only", "degraded_reason": "grok_quota_exhausted", "spec_by": "muse", "winner": "muse", "scores": {"muse": 76, "objective": 79, "final": 77}, "rounds": 1}),
        "apple-pill-tab": ("component", {"mode": "dual_critic", "spec_by": "grok", "winner": "muse", "scores": {"muse": 82, "objective": 85, "final": 83}, "rounds": 1}),
        "vercel-status": ("component", {"mode": "dual_critic", "spec_by": "grok", "winner": "grok", "scores": {"muse": 75, "grok": 86, "objective": 88, "final": 87}, "rounds": 2}),
        "cleanshot-bar": ("interaction", {"mode": "dual_critic", "spec_by": "grok", "winner": "grok", "scores": {"muse": 72, "grok": 84, "objective": 83, "final": 84}, "rounds": 2}),
        "craft-card": ("card", {"mode": "dual_critic", "spec_by": "grok", "winner": "muse", "scores": {"muse": 81, "objective": 82, "final": 81}, "rounds": 1}),
    }
    for idx, (kind, focus, key, name, url, why, demo_html, knobs) in enumerate(demo_specs):
        cat, cmeta = cat_by_key.get(key, ("component", {}))
        payload = {
            "category": cat,
            "demo_html": demo_html,
            "knobs": knobs,
            "code": f"/* {name} */\n{demo_html}",
            "how": "直接在卡片内点击或切换体验交互",
            "fresh": why,
            "craft_meta": cmeta,
            "stage_bg": "#111215" if key in ("alcove-notch", "cleanshot-bar") else "#f4f4f6",
        }
        if key in ("linear-list", "craft-card"):
            payload["presentation"] = "hybrid"
            payload["poster"] = f"/api/vault/media-file/{today}/linear-ref-00000001.png"
        items.append({
            "item_id": f"design:{today}:{key}",
            "channel": "design",
            "source": "design",
            "kind": kind,
            "focus": focus,
            "category": cat,
            "title": name,
            "summary": why,
            "url": url,
            "author": name.split("·")[0].strip(),
            "topic": f"design:{kind.lower()}",
            "tags": ["design", kind.lower(), focus, cat],
            "base_score": 74.0 - idx,
            "payload": payload,
            "published_at": iso(idx + 1),
            "date": today,
        })

    # 补充配色材质（palette）与字体排版（type_scale）原生展示卡
    items.append({
        "item_id": f"design:{today}:radix-editorial-palette",
        "channel": "design",
        "source": "design",
        "kind": "Web",
        "focus": "界面",
        "category": "color_surface",
        "title": "Warm Stone · 编辑纸本语义色板",
        "summary": "低饱和暖石中性底配合高对比墨黑正文与克制赤陶强调色，轻点任意色块即可复制 HEX。",
        "url": "https://www.radix-ui.com/colors",
        "author": "Radix Colors",
        "topic": "design:web",
        "tags": ["palette", "editorial", "light"],
        "base_score": 76.0,
        "payload": {
            "category": "color_surface",
            "presentation": "demo",
            "surface_tone": "light",
            "motion_level": "none",
            "design_principle": "用同一色相微偏移的 3 阶中性灰建立层级，仅把高饱和强调色保留给唯一主操作。",
            "palette": [
                {"name": "Canvas", "role": "bg", "hex": "#F5F1E8"},
                {"name": "Paper", "role": "surface", "hex": "#FBF9F4"},
                {"name": "Ink", "role": "fg", "hex": "#181715"},
                {"name": "Slate", "role": "muted", "hex": "#5F5A52"},
                {"name": "Vermilion", "role": "accent", "hex": "#B93822"},
            ],
            "params": ["正文对比度 15.8:1", "辅文对比度 6.2:1"],
            "craft_meta": {"mode": "dual_review", "winner": "dual", "scores": {"final": 90}},
        },
        "published_at": iso(0.5),
        "date": today,
    })
    items.append({
        "item_id": f"design:{today}:typewolf-scale",
        "channel": "design",
        "source": "design",
        "kind": "Web",
        "focus": "界面",
        "category": "typography",
        "title": "Typewolf · 紧凑标题与等宽数据字阶",
        "summary": "通过负字距加粗标题、舒适 1.6 行高正文与 tabular-nums 等宽注脚拉开三层清晰节奏。",
        "url": "https://www.typewolf.com",
        "author": "Typewolf",
        "topic": "design:web",
        "tags": ["typography", "scale", "hierarchy"],
        "base_score": 75.0,
        "payload": {
            "category": "typography",
            "presentation": "demo",
            "surface_tone": "light",
            "motion_level": "none",
            "design_principle": "字号跨度配合字重与 tracking 同步收紧，避免仅靠加大字号制造生硬层次。",
            "type_scale": [
                {"label": "Display", "font": "SF Pro Display", "size": "28px", "weight": 700, "tracking": "-0.03em", "line_height": "1.15", "sample": "克制而锋利的层级"},
                {"label": "Body", "font": "PingFang SC", "size": "15px", "weight": 400, "tracking": "0em", "line_height": "1.6", "sample": "正文保持 65ch 左右舒适栏宽，让视觉焦点停留在作品与数据本身。"},
                {"label": "Caption", "font": "SF Mono", "size": "12px", "weight": 500, "tracking": "0.01em", "line_height": "1.3", "sample": "2026-12-12 · 280ms · 15.8:1"},
            ],
            "params": ["标题字距 -0.03em", "正文行高 1.6"],
            "craft_meta": {"mode": "dual_review", "winner": "dual", "scores": {"final": 88}},
        },
        "published_at": iso(0.8),
        "date": today,
    })
    return items


def _write_sample_png(path: Path, width: int = 360, height: int = 240) -> None:
    import struct
    import zlib
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            in_card = 28 <= x <= width - 28 and 34 <= y <= height - 34
            in_bar = in_card and y <= 62
            if in_bar:
                raw.extend((32, 34, 40))
            elif in_card:
                row_band = (y - 78) % 34 < 22 and 46 <= x <= width - 46 and y >= 78 and y <= height - 52
                raw.extend((26, 28, 34) if row_band else (18, 20, 25))
            else:
                raw.extend((12, 13, 17))
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _chunk(b"IEND", b"")
    path.write_bytes(png)


def setup_preview_env(tmp_dir: Path, port: int) -> dict:
    data_dir = tmp_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "prefs.db"

    os.environ["DAILY_ROOT"] = str(tmp_dir)
    os.environ["DAILY_DATA_DIR"] = str(data_dir)
    os.environ["DAILY_SITE_DIR"] = str(tmp_dir / "site")
    os.environ["DAILY_FAV_DIR"] = str(tmp_dir / "favorites")
    os.environ["DAILY_WWW_DIR"] = str(tmp_dir / "www")
    os.environ["PREFS_DB"] = str(db_path)
    os.environ["DAILY_SERVE_STATIC"] = "1"
    os.environ["DAILY_API_HOST"] = "127.0.0.1"
    os.environ["DAILY_API_PORT"] = str(port)
    os.environ["DAILY_API_TOKEN"] = os.environ.get("DAILY_API_TOKEN", "preview-token")

    if str(PORTAL_BIN) not in sys.path:
        sys.path.insert(0, str(PORTAL_BIN))
    import design_collab  # noqa
    import design_vault  # noqa
    import prefs  # noqa

    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    _write_sample_png(data_dir / "design-media" / today / "linear-ref-00000001.png")

    c = prefs.connect(str(db_path))
    try:
        for p in sorted(THEMES_DIR.glob("*.json")):
            prefs.save_weekly_theme(c, json.loads(p.read_text(encoding="utf-8")), strict=False)
        res = prefs.ingest_feed_items(c, _sample_items(today))
        # 预设若干收藏、拆解原子件、poor_repro 待重做与回避样本，方便直接验收 /vault.html
        for slug_k in ("dub-blur-pill", "things-soft-card", "emil-drawer", "radix-editorial-palette", "typewolf-scale"):
            prefs.add_signal(c, {"source_type": "design", "action": "fav", "item_id": f"design:{today}:{slug_k}", "title": slug_k}, commit=False)
        prefs.add_signal(c, {"source_type": "design", "action": "dislike", "item_id": f"design:{today}:linear-list", "title": "Linear", "meta": {"reasons": ["poor_repro"]}}, commit=False)
        prefs.add_signal(c, {"source_type": "design", "action": "dislike", "item_id": f"design:{today}:cleanshot-bar", "title": "CleanShot X", "meta": {"reasons": ["style_mismatch"]}}, commit=False)
        design_vault.apply_enrichment(c, [{
            "element_id": f"design:{today}:things-soft-card",
            "category": "card",
            "design_principle": "用三层递进低透明阴影模拟自然漫反射，无需粗描边即可拉开卡面层次。",
            "retrieval_queries": ["浅色任务卡片柔影层次", "soft layered shadow task card"],
            "adapt_notes": "深色主题下改用 1px 浅色内高光描边替代外投影。",
            "atoms": [
                {"title": "三层低透明叠加柔影", "atom_role": "surface", "category": "color_surface", "design_principle": "接触影 + 漫射影 + 环境影分离控制锐度。", "css": "box-shadow: 0 1px 2px rgba(0,0,0,.04), 0 6px 16px rgba(0,0,0,.06), 0 18px 32px -12px rgba(0,0,0,.08);"},
                {"title": "弹性缓出曲线", "atom_role": "motion", "category": "motion", "design_principle": "快起长收让勾选与展开利落不拖沓。", "css": "transition: transform 240ms cubic-bezier(.22,1,.36,1);"},
            ],
        }], default_by="dual", commit=False)
        prefs.remember(c, "勿用高饱和彩虹筛选胶囊，保持中性克制胶囊（选中反白）。", polarity="avoid", scope="design", key="preview-neutral-pills")
        j = design_collab.create_or_update_job(c, {"task_type": "design_craft", "target_id": f"design:{today}:dub-blur-pill", "requested_strategy": "dual_critic", "evidence": {"category": "motion"}}, commit=False)
        design_collab.submit_stage(c, j["job_id"], "muse_draft", "muse", {"demo_html": "<style></style>"}, commit=False)
        design_collab.submit_stage(c, j["job_id"], "metrics", "system", {"candidate": "muse", "hard_pass": True, "objective_score": 86}, commit=False)
        design_collab.submit_stage(c, j["job_id"], "grok_critic", "grok", {"candidate": "muse", "scores": {k: 8.8 for k in design_collab.RUBRIC_WEIGHTS}}, commit=False)
        design_collab.submit_stage(c, j["job_id"], "finalize", "system", {"category": "motion"}, commit=False)
        c.commit()
    finally:
        c.close()
    return {"db": str(db_path), "ingest": res}


def main():
    ap = argparse.ArgumentParser(description="DiaoDaily Feed v2.0 本地一键预览")
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="diaobao-preview-"))
    info = setup_preview_env(tmp, args.port)
    import api  # noqa
    print(f"预览服务已启动: http://127.0.0.1:{args.port}/")
    print(f"设计收藏馆入口: http://127.0.0.1:{args.port}/vault.html")
    print(f"临时数据库: {info['db']} | 已灌入样本: {info['ingest']}")
    print("按 Ctrl+C 停止并清理临时目录")
    try:
        api.run_server("127.0.0.1", args.port)
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
