#!/usr/bin/env python3
"""复刻候选 HTML 客观视觉、布局与交互验真器（Playwright + 离屏 Canvas，零额外图像依赖）。

用法：
  python3 src/design/tools/render_diff.py --demo-html cand.html --out-dir out/ \
    [--ref crop.png] [--tokens tokens.json] [--knobs knobs.json] [--kind Web] [--category interaction] [--stage-bg "#fff"]

输出 metrics.json（可直接写入 design_collab.py 的 metrics 阶段）与 side_by_side.png（左原站 | 右复刻）。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import html as _html
import json
from pathlib import Path
import re
import sys

_SRC_ROOT = Path(__file__).resolve().parents[2]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
from dd_common.paths import find_chrome_executable  # noqa: E402

DYNAMIC_CATS = {"motion", "interaction", "component"}
COMPARE_JS = r"""async ({ refUri, renderUri, frameUris, tokenColors }) => {
  const loadImg = (src) => new Promise((res, rej) => {
    const img = new Image();
    img.onload = () => res(img);
    img.onerror = rej;
    img.src = src;
  });
  const toGrid = (img, w = 160, h = 120) => {
    const cv = document.createElement('canvas');
    cv.width = w; cv.height = h;
    const ctx = cv.getContext('2d');
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    const scale = Math.min(w / img.width, h / img.height);
    const dw = img.width * scale, dh = img.height * scale;
    ctx.drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh);
    return ctx.getImageData(0, 0, w, h).data;
  };
  const statsOf = (data, w = 160, h = 120) => {
    let lsum = 0, edge = 0;
    const n = w * h;
    const gray = new Float32Array(n);
    const hist = new Float32Array(64);
    for (let i = 0; i < n; i++) {
      const r = data[i * 4], g = data[i * 4 + 1], b = data[i * 4 + 2];
      const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
      gray[i] = y;
      lsum += y;
      const bin = ((r >> 6) << 4) | ((g >> 6) << 2) | (b >> 6);
      hist[bin] += 1;
    }
    for (let i = 0; i < 64; i++) hist[i] /= n;
    for (let py = 1; py < h - 1; py++) {
      for (let px = 1; px < w - 1; px++) {
        const k = py * w + px;
        const gx = Math.abs(gray[k + 1] - gray[k - 1]);
        const gy = Math.abs(gray[k + w] - gray[k - w]);
        if (gx + gy > 24) edge += 1;
      }
    }
    return { meanLuma: lsum / n, edgeRatio: edge / n, gray, hist };
  };
  const renderImg = await loadImg(renderUri);
  const rGrid = toGrid(renderImg);
  const rStat = statsOf(rGrid);
  const out = { render_luma: Math.round(rStat.meanLuma * 10) / 10, render_edge_ratio: Math.round(rStat.edgeRatio * 10000) / 10000 };
  if (tokenColors.length) {
    // 只统计实际渲染的像素，排除 toGrid 为保持比例而填充的白边。
    const cv = document.createElement('canvas');
    cv.width = 240; cv.height = 240;
    const ctx = cv.getContext('2d');
    ctx.drawImage(renderImg, 0, 0, cv.width, cv.height);
    const pixels = ctx.getImageData(0, 0, cv.width, cv.height).data;
    const hits = tokenColors.filter(hex => {
      const rgb = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
      let count = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        if (Math.abs(pixels[i] - rgb[0]) <= 12 && Math.abs(pixels[i + 1] - rgb[1]) <= 12 &&
            Math.abs(pixels[i + 2] - rgb[2]) <= 12 && ++count >= 6) return true;
      }
      return false;
    });
    out.token_color_score = Math.round(100 * hits.length / tokenColors.length);
    out.token_hits = hits;
  }

  if (frameUris && frameUris.length >= 2) {
    const f0 = toGrid(await loadImg(frameUris[0]), 96, 72);
    let maxDiff = 0;
    for (let i = 1; i < frameUris.length; i++) {
      const fi = toGrid(await loadImg(frameUris[i]), 96, 72);
      let changed = 0;
      for (let p = 0; p < f0.length; p += 4) {
        const d = Math.abs(f0[p] - fi[p]) + Math.abs(f0[p + 1] - fi[p + 1]) + Math.abs(f0[p + 2] - fi[p + 2]);
        if (d > 24) changed += 1;
      }
      maxDiff = Math.max(maxDiff, changed / (96 * 72));
    }
    out.motion_change_ratio = Math.round(maxDiff * 10000) / 10000;
  }

  if (refUri) {
    const refImg = await loadImg(refUri);
    const sGrid = toGrid(refImg);
    const sStat = statsOf(sGrid);
    const lumaDiff = Math.abs(sStat.meanLuma - rStat.meanLuma);
    const toneScore = Math.max(0, 1 - lumaDiff / 180);
    let histInter = 0;
    for (let i = 0; i < 64; i++) histInter += Math.min(sStat.hist[i], rStat.hist[i]);
    let mae = 0;
    for (let i = 0; i < sStat.gray.length; i++) mae += Math.abs(sStat.gray[i] - rStat.gray[i]);
    const structScore = Math.max(0, 1 - (mae / sStat.gray.length) / 140);
    const er = sStat.edgeRatio > 0.005 ? Math.min(rStat.edgeRatio / sStat.edgeRatio, sStat.edgeRatio / Math.max(rStat.edgeRatio, 0.0001)) : 1;
    out.ref_luma = Math.round(sStat.meanLuma * 10) / 10;
    out.ref_edge_ratio = Math.round(sStat.edgeRatio * 10000) / 10000;
    out.tone_score = Math.round(toneScore * 100);
    out.palette_overlap = Math.round(histInter * 100);
    out.structure_score = Math.round(structScore * 100);
    out.edge_balance = Math.round(Math.min(1, er) * 100);

    // 合成左右对照图（左：原站实拍 | 右：复刻渲染）
    const pad = 16, head = 34, cellW = 400, cellH = 380;
    const cv = document.createElement('canvas');
    cv.width = cellW * 2 + pad * 3;
    cv.height = cellH + head + pad * 2;
    const ctx = cv.getContext('2d');
    ctx.fillStyle = '#141416';
    ctx.fillRect(0, 0, cv.width, cv.height);
    const drawPane = (img, x, label) => {
      ctx.fillStyle = '#e5e5e7';
      ctx.font = '600 13px -apple-system, BlinkMacSystemFont, sans-serif';
      ctx.fillText(label, x, pad + 20);
      ctx.fillStyle = '#222226';
      ctx.fillRect(x, pad + head, cellW, cellH);
      const sc = Math.min(cellW / img.width, cellH / img.height);
      const dw = img.width * sc, dh = img.height * sc;
      ctx.drawImage(img, x + (cellW - dw) / 2, pad + head + (cellH - dh) / 2, dw, dh);
    };
    drawPane(refImg, pad, 'ORIGINAL (REF)');
    drawPane(renderImg, pad * 2 + cellW, 'CANDIDATE RENDER');
    out.side_by_side_b64 = cv.toDataURL('image/png').split(',')[1];
  }
  return out;
}"""


_TIMING_KNOB_RE = re.compile(r"(?:dur|duration|delay|ease|timing|speed|stagger|spring)", re.I)


def _safe_bg(val: str | None) -> str:
    s = str(val or "").strip()
    if not s or re.search(r'[;"<>\\{}]|/\*|(?:url|image-set|cross-fade)\s*\(|</style', s, re.I):
        return "#f5f6f8"
    return s


def build_stage_html(
    demo_html: str,
    kind: str = "Web",
    title: str = "Preview",
    stage_bg: str | None = None,
    design_width: int = 0,
    demo_scale: float = 0.0,
) -> str:
    is_mac = kind.strip().lower() == "macos"
    is_full = bool(re.search(r'data-stage\s*=\s*["\']full["\']', demo_html, re.I))
    has_shell = (
        is_full
        or bool(re.search(r"\bmac-win\b", demo_html, re.I))
        or bool(re.search(r"border-radius\s*:\s*(?:1[0-9]|2[0-9])\s*px", demo_html, re.I))
    )
    body_html = (
        f'<div class="mac-win"><div class="mac-bar"><i></i><i></i><i></i><span>{_html.escape(title)}</span></div><div class="mac-body">{demo_html}</div></div>'
        if (is_mac and not has_shell)
        else demo_html
    )
    bg = _safe_bg(stage_bg)
    dw = int(design_width) if 260 <= int(design_width or 0) <= 960 else 0
    fscale = float(demo_scale) if 0.35 <= float(demo_scale or 0.0) <= 1.2 else 0.0
    pad = "0" if is_full else "14px"
    pad_px = 0 if is_full else 28
    host_w = f"{dw}px" if dw else "100%"
    host_max_w = "none" if dw else "100%"
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{{box-sizing:border-box}}html,body{{margin:0;width:100%;height:100%;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Noto Sans SC",sans-serif;background:{bg};color:#151514;-webkit-font-smoothing:antialiased}}
body{{min-height:100%;display:grid;place-items:center;padding:{pad};overflow:auto}}
.ds-scale-host{{width:{host_w};max-width:{host_max_w};display:grid;place-items:center;transform-origin:center center}}
.mac-win{{width:min(100%,420px);border-radius:14px;background:rgba(255,255,255,.94);border:1px solid rgba(0,0,0,.09);box-shadow:0 2px 6px rgba(0,0,0,.05),0 16px 36px -20px rgba(0,0,0,.28);overflow:hidden}}
.mac-bar{{height:30px;padding:0 12px;display:flex;align-items:center;gap:6px;background:rgba(244,244,246,.92);border-bottom:1px solid rgba(0,0,0,.07);font-size:11.5px;color:#52525b}}
.mac-bar i{{width:10px;height:10px;border-radius:999px;display:inline-block;background:#ff5f57}}
.mac-bar i:nth-child(2){{background:#febc2e}}.mac-bar i:nth-child(3){{background:#28c840}}
.mac-bar span{{margin-left:6px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.mac-body{{padding:14px}}
.replay{{position:fixed;right:10px;bottom:10px;z-index:20;border:1px solid rgba(24,23,21,.16);background:rgba(255,255,255,.88);color:#181715;border-radius:999px;padding:6px 12px;font:500 12px/1 inherit;cursor:pointer;-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px)}}
</style></head><body><div class="ds-scale-host" id="ds-host">{body_html}</div>
<script>
const DESIGN_W={dw};
const FIXED_SCALE={fscale};
function fitHost(){{
  const host=document.getElementById("ds-host");
  if(!host)return;
  host.style.transform="";
  const aw=Math.max(120,window.innerWidth-{pad_px});
  let sc=FIXED_SCALE||1;
  if(DESIGN_W&&aw<DESIGN_W)sc=Math.min(sc,aw/DESIGN_W);
  if(sc<0.99)host.style.transform="scale("+sc.toFixed(3)+")";
}}
window.addEventListener("load",fitHost);setTimeout(fitHost,40);
window.addEventListener("message", e => {{
  if (!e.data || e.data.type !== "knob") return;
  const r = document.querySelector(".demo") || document.body;
  Object.entries(e.data.vars || {{}}).forEach(([k, v]) => {{
    if (/^--[a-zA-Z0-9_-]+$/.test(k)) r.style.setProperty(k, String(v));
  }});
  r.dispatchEvent(new CustomEvent("knob", {{ bubbles: true }}));
}});
document.querySelectorAll(".replay").forEach(b => b.addEventListener("click", () => {{
  const r = document.querySelector("[data-replay]") || document.body;
  r.classList.remove("play"); void r.offsetWidth; r.classList.add("play");
  r.dispatchEvent(new Event("replay"));
}}));
setTimeout(() => {{
  const r = document.querySelector("[data-replay]");
  if (r) {{ r.classList.add("play"); r.dispatchEvent(new Event("replay")); }}
}}, 120);
</script></body></html>"""


def _data_uri(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(ext, "image/png")
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def compute_objective_score(
    hard_pass: bool,
    cmp_stats: dict,
    has_ref: bool,
    is_dynamic: bool,
    knob_total: int,
    knob_active: int,
    ref_scope: str = "component",
) -> float:
    viewport = has_ref and ref_scope == "viewport"
    if has_ref:
        weights = (0.42, 0.44, 0.08, 0.06) if viewport else (0.28, 0.30, 0.24, 0.18)
        keys = ("tone_score", "palette_overlap", "structure_score", "edge_balance")
        base = sum(w * float(cmp_stats.get(k, 50)) for k, w in zip(keys, weights))
        if "token_color_score" in cmp_stats:
            weight = 0.20 if viewport else 0.05
            base = (1 - weight) * base + weight * float(cmp_stats["token_color_score"])
    else:
        edge = float(cmp_stats.get("render_edge_ratio", 0.0))
        base = 55.0 + min(30.0, edge * 420.0)
    if is_dynamic:
        mc = float(cmp_stats.get("motion_change_ratio", 0.0))
        weight = 0.27 if viewport else 0.22
        base = (1 - weight) * base + weight * (100.0 if mc >= 0.015 else (65.0 if mc > 0.002 else 20.0))
    if knob_total > 0:
        ratio = knob_active / knob_total
        weight = 0.16 if viewport else 0.12
        base = (1 - weight) * base + weight * (ratio * 100.0)
    if not hard_pass:
        base = min(45.0, base * 0.5)
    return round(max(0.0, min(100.0, base)), 1)


async def evaluate(args) -> dict:
    from playwright.async_api import async_playwright

    ref_path = None
    if args.ref:
        rp = Path(args.ref)
        if not rp.is_file():
            raise FileNotFoundError(f"reference image not found: {args.ref}")
        ref_path = rp

    demo_html = Path(args.demo_html).read_text(encoding="utf-8")
    demo_no_comments = re.sub(r"/\*[\s\S]*?\*/", "", demo_html)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    knobs = json.loads(Path(args.knobs).read_text(encoding="utf-8")) if args.knobs else []
    tok = json.loads(Path(args.tokens).read_text(encoding="utf-8")) if args.tokens else {}
    stage_bg = args.stage_bg or tok.get("stage_bg")
    scope = getattr(args, "ref_scope", None)
    if not scope:
        # 同一包同时含 shot.png 和 crop.png，按实际传入的文件区分。
        scope = "viewport" if ref_path and ref_path.name == "shot.png" else tok.get("capture_scope", "component")
    token_colors = []
    for entry in (tok.get("top_colors") or [])[:12]:
        color = entry.get("hex") if isinstance(entry, dict) else entry
        if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            token_colors.append(color.lower())

    hard_failures: list[str] = []
    if not re.search(r"<style\b", demo_html, re.I):
        hard_failures.append("missing_style_block")
    if len(demo_html.strip()) < 320:
        hard_failures.append("demo_too_short")

    html_doc = build_stage_html(
        demo_html,
        kind=args.kind,
        title=args.title,
        stage_bg=stage_bg,
        design_width=getattr(args, "design_width", 0),
        demo_scale=getattr(args, "demo_scale", 0.0),
    )
    is_dynamic = args.category.strip().lower() in DYNAMIC_CATS

    async with async_playwright() as p:
        exe = find_chrome_executable()
        kw = {"args": ["--no-sandbox", "--disable-gpu"]}
        if exe:
            kw["executable_path"] = exe
        browser = await p.chromium.launch(**kw)
        try:
            pg = await browser.new_page(viewport={"width": args.w, "height": args.h}, has_touch=True, is_mobile=True, device_scale_factor=2)
            pg.set_default_timeout(20000)
            page_errors: list[str] = []
            pg.on("pageerror", lambda e: page_errors.append(str(e)[:200]))
            await pg.set_content(html_doc, wait_until="load", timeout=15000)
            await pg.wait_for_timeout(200)

            geom = await pg.evaluate(r"""() => {
              const sw = document.documentElement.scrollWidth;
              const cw = document.documentElement.clientWidth;
              const topClip = [];
              for (const el of Array.from(document.body.children)) {
                if (el.tagName === 'SCRIPT' || el.tagName === 'STYLE') continue;
                const r = el.getBoundingClientRect();
                if (r.height > 10 && r.top < -2) topClip.push((el.className || el.tagName) + '@' + Math.round(r.top));
              }
              const box = document.body.firstElementChild ? document.body.firstElementChild.getBoundingClientRect() : { width: 0, height: 0 };
              return { sw, cw, topClip: topClip.slice(0, 6), w: Math.round(box.width), h: Math.round(box.height) };
            }""")
            if page_errors:
                hard_failures.append(f"pageerror:{page_errors[0]}")
            if geom["sw"] > geom["cw"] + 2:
                hard_failures.append(f"horizontal_overflow:{geom['sw']}>{geom['cw']}")
            if geom["topClip"]:
                hard_failures.append("top_clipped:" + ",".join(geom["topClip"]))

            render_path = out_dir / "render.png"
            await pg.screenshot(path=str(render_path), timeout=15000)
            # 局部参考也要对齐候选的取样范围。仍保存整屏 render.png 供溢出与裁切复核。
            comparison_path = render_path
            if ref_path and scope == "component":
                component = pg.locator(".demo").first
                if await component.is_visible():
                    box = await component.bounding_box()
                    if (box and box["width"] > 1 and box["height"] > 1 and box["x"] >= 0 and box["y"] >= 0
                            and box["x"] + box["width"] <= args.w and box["y"] + box["height"] <= args.h):
                        comparison_path = out_dir / "component.png"
                        await pg.screenshot(path=str(comparison_path), clip=box, timeout=15000)

            frame_paths: list[Path] = []
            if is_dynamic:
                f0 = out_dir / "frame_0.png"
                await pg.screenshot(path=str(f0), timeout=15000)
                frame_paths.append(f0)
                await pg.evaluate(r"""() => {
                  const r = document.querySelector('[data-replay]');
                  if (r) { r.classList.remove('play'); void r.offsetWidth; r.classList.add('play'); r.dispatchEvent(new Event('replay')); }
                  const btn = document.querySelector('button:not(.replay), [role="tab"], [onclick], input[type="checkbox"]');
                  if (btn) btn.click();
                }""")
                for t_ms in (150, 400, 700):
                    await pg.wait_for_timeout(t_ms if t_ms == 150 else 250)
                    fp = out_dir / f"frame_{t_ms}.png"
                    await pg.screenshot(path=str(fp), timeout=15000)
                    frame_paths.append(fp)

            knob_total = 0
            knob_active = 0
            knob_css_bound = 0
            knob_timing_bound = 0
            knob_non_timing = 0
            for k in knobs if isinstance(knobs, list) else []:
                if not isinstance(k, dict):
                    continue
                raw_v = str(k.get("var") or k.get("name") or "").strip().lstrip("-")
                if not raw_v:
                    continue
                vname = "--" + raw_v
                if not re.fullmatch(r"--[a-zA-Z0-9_-]+", vname):
                    continue
                knob_total += 1
                css_bound = bool(re.search(rf"var\s*\(\s*{re.escape(vname)}(?=\s*[,)])", demo_no_comments, re.I))
                if css_bound:
                    knob_css_bound += 1
                is_timing = bool(_TIMING_KNOB_RE.search(vname))
                if is_timing:
                    if css_bound:
                        knob_timing_bound += 1
                else:
                    knob_non_timing += 1
                unit = str(k.get("unit") or "")
                ktype = k.get("type")
                if ktype == "select" and isinstance(k.get("options"), list) and len(k["options"]) >= 2:
                    v_min = f"{k['options'][0]}{unit}"
                    v_max = f"{k['options'][-1]}{unit}"
                elif ktype == "color":
                    v_min = "#111111"
                    v_max = "#e11d48"
                else:
                    v_min = f"{k.get('min', 0)}{unit}"
                    v_max = f"{k.get('max', 100)}{unit}"
                await pg.evaluate("([k,v]) => window.postMessage({type:'knob', vars:{[k]:v}}, '*')", [vname, v_min])
                await pg.wait_for_timeout(40)
                s1 = await pg.screenshot(timeout=10000)
                await pg.evaluate("([k,v]) => window.postMessage({type:'knob', vars:{[k]:v}}, '*')", [vname, v_max])
                await pg.wait_for_timeout(40)
                s2 = await pg.screenshot(timeout=10000)
                if s1 != s2:
                    knob_active += 1
            if knob_total > 0 and knob_active == 0 and not (knob_non_timing == 0 and knob_timing_bound > 0):
                hard_failures.append("all_knobs_inactive")

            cmp_pg = await browser.new_page()
            cmp_pg.set_default_timeout(20000)
            cmp_stats = await cmp_pg.evaluate(
                COMPARE_JS,
                {
                    "refUri": _data_uri(ref_path) if ref_path else None,
                    "renderUri": _data_uri(comparison_path),
                    "frameUris": [_data_uri(fp) for fp in frame_paths],
                    "tokenColors": token_colors,
                },
            )
            sbs_b64 = cmp_stats.pop("side_by_side_b64", None)
            sbs_path = None
            if sbs_b64:
                sbs_path = out_dir / "side_by_side.png"
                sbs_path.write_bytes(base64.b64decode(sbs_b64))
        finally:
            await browser.close()

    if float(cmp_stats.get("render_edge_ratio", 0.0)) < 0.002:
        hard_failures.append("blank_or_flat_render")
    hard_pass = len(hard_failures) == 0
    scored_knob_total = knob_non_timing if (knob_non_timing > 0) else (0 if knob_timing_bound > 0 else knob_total)
    obj_score = compute_objective_score(hard_pass, cmp_stats, bool(ref_path), is_dynamic,
                                        scored_knob_total, min(knob_active, scored_knob_total), scope)
    report = {
        "ref_scope": scope,
        "hard_pass": hard_pass,
        "hard_failures": hard_failures,
        "objective_score": obj_score,
        "geometry": geom,
        "knobs": {
            "total": knob_total,
            "active": knob_active,
            "css_bound": knob_css_bound,
            "timing_bound": knob_timing_bound,
        },
        "breakdown": cmp_stats,
        "files": {
            "render": str(render_path),
            "comparison": str(comparison_path),
            "side_by_side": str(sbs_path) if sbs_path else None,
            "frames": [str(fp) for fp in frame_paths],
        },
    }
    if getattr(args, "candidate", None):
        report["candidate"] = str(args.candidate).strip()
    (out_dir / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="复刻候选客观渲染与视觉对比验真")
    ap.add_argument("--demo-html", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--ref", default=None, help="原站裁剪对照图路径")
    ap.add_argument("--ref-scope", choices=("component", "viewport"), help="覆盖 tokens.json 的 capture_scope")
    ap.add_argument("--tokens", default=None, help="inspect_site.py 产出的 tokens.json")
    ap.add_argument("--knobs", default=None, help="knobs JSON 文件路径")
    ap.add_argument("--kind", default="Web")
    ap.add_argument("--category", default="interaction")
    ap.add_argument("--title", default="Preview")
    ap.add_argument("--stage-bg", default=None)
    ap.add_argument("--w", type=int, default=390)
    ap.add_argument("--h", type=int, default=380)
    ap.add_argument("--design-width", type=int, default=0)
    ap.add_argument("--demo-scale", type=float, default=0.0)
    ap.add_argument("--candidate", default=None, help="候选标识（如 muse / grok / merged）")
    args = ap.parse_args()
    try:
        rep = asyncio.run(evaluate(args))
        print(json.dumps({
            "ok": True,
            "hard_pass": rep["hard_pass"],
            "objective_score": rep["objective_score"],
            "hard_failures": rep["hard_failures"],
            "side_by_side": rep["files"]["side_by_side"],
        }, ensure_ascii=False))
        return 0 if rep["hard_pass"] else 2
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
