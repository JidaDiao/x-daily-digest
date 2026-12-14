#!/usr/bin/env python3
"""原站高保真证据包取样器（Playwright + 可选 ffmpeg）。

用法：
  python3 src/design/tools/inspect_site.py URL OUT_DIR [--selector CSS] [--w 1280 --h 800] [--mobile] [--record-sec 0]

输出：
  - shot.png          视口 2x 高清截图（若指定 --selector 另输出 crop.png）
  - clip.mp4          当 --record-sec > 0 且本机可用 ffmpeg 时输出压制后的循环短录屏
  - dom_excerpt.html  目标区域精简脱敏 DOM（去除 script/noscript/追踪属性，≤ 12 KB）
  - tokens.json       capture_scope、真实 :root CSS 变量、计算样式、高频色值 Top 12、@keyframes 与 cubic-bezier 缓动
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

_SRC_ROOT = Path(__file__).resolve().parents[2]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
from dd_common.paths import find_chrome_executable  # noqa: E402

EXTRACT_JS = r"""(selector) => {
  const rootEl = (selector && document.querySelector(selector)) || document.querySelector('main') || document.body;
  const pickProps = [
    'backgroundColor', 'backgroundImage', 'color', 'fontFamily', 'fontSize',
    'fontWeight', 'letterSpacing', 'lineHeight', 'borderRadius', 'border',
    'boxShadow', 'backdropFilter', 'padding', 'gap', 'transitionTimingFunction',
    'transitionDuration'
  ];
  const _colorCv = document.createElement('canvas');
  _colorCv.width = 1; _colorCv.height = 1;
  const _colorCtx = _colorCv.getContext('2d', { willReadFrequently: true });
  const rgbToHex = (raw) => {
    const s = String(raw || '').trim();
    if (!s || s === 'transparent') return null;
    if (window.CSS && typeof CSS.supports === 'function' && !CSS.supports('color', s)) return null;
    _colorCtx.clearRect(0, 0, 1, 1);
    _colorCtx.fillStyle = s;
    _colorCtx.fillRect(0, 0, 1, 1);
    const d = _colorCtx.getImageData(0, 0, 1, 1).data;
    if (d[3] < 13) return null;
    const h = n => n.toString(16).padStart(2, '0');
    return '#' + h(d[0]) + h(d[1]) + h(d[2]);
  };
  const cssVars = {};
  const keyframes = new Set();
  const easings = new Set();
  const bezRe = /cubic-bezier\([^)]+\)/g;
  for (const sheet of Array.from(document.styleSheets || [])) {
    let rules;
    try { rules = sheet.cssRules; } catch (_) { continue; }
    for (const rule of Array.from(rules || [])) {
      if (rule.type === CSSRule.KEYFRAMES_RULE && rule.name) {
        keyframes.add(rule.name);
      }
      if (rule.type === CSSRule.STYLE_RULE) {
        const sel = rule.selectorText || '';
        if (sel.includes(':root') || sel === 'html' || sel === 'body') {
          for (let i = 0; i < rule.style.length && Object.keys(cssVars).length < 80; i++) {
            const prop = rule.style[i];
            if (prop.startsWith('--')) {
              const val = rule.style.getPropertyValue(prop).trim();
              if (val && val.length <= 160) cssVars[prop] = val;
            }
          }
        }
        const txt = rule.cssText || '';
        const ms = txt.match(bezRe);
        if (ms) ms.forEach(x => { if (easings.size < 20) easings.add(x); });
      }
    }
  }

  const colorCounts = new Map();
  const bumpColor = (raw, weight = 1) => {
    const hx = rgbToHex(raw);
    if (!hx) return;
    colorCounts.set(hx, (colorCounts.get(hx) || 0) + weight);
  };
  const sampleStyle = (el) => {
    if (!el) return {};
    const cs = getComputedStyle(el);
    const out = {};
    for (const p of pickProps) {
      const v = cs[p];
      if (v && v !== 'none' && v !== 'normal' && v !== '0px' && v !== 'rgba(0, 0, 0, 0)') {
        out[p] = v.slice(0, 200);
      }
    }
    const r = el.getBoundingClientRect();
    out._rect = { w: Math.round(r.width), h: Math.round(r.height) };
    out._tag = el.tagName.toLowerCase();
    return out;
  };

  bumpColor(getComputedStyle(document.documentElement).backgroundColor, 5);
  bumpColor(getComputedStyle(document.body).backgroundColor, 5);
  const nodes = [rootEl, ...Array.from(rootEl.querySelectorAll('*')).slice(0, 180)];
  for (const el of nodes) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    bumpColor(cs.backgroundColor, 2);
    bumpColor(cs.color, 1);
    bumpColor(cs.borderTopColor, 0.5);
    const bm = (cs.transitionTimingFunction || '').match(bezRe);
    if (bm) bm.forEach(x => { if (easings.size < 20) easings.add(x); });
  }
  const topColors = Array.from(colorCounts.entries())
    .sort((a, b) => b[1] - a[1])
    .slice(0, 12)
    .map(([hex, score]) => ({ hex, weight: Math.round(score * 10) / 10 }));

  const heading = rootEl.querySelector('h1,h2,h3') || document.querySelector('h1,h2');
  const button = rootEl.querySelector('button,a[role="button"],a[class*="btn"],a[class*="cta"]');
  const clone = rootEl.cloneNode(true);
  clone.querySelectorAll('script,noscript,iframe,template').forEach(n => n.remove());
  clone.querySelectorAll('*').forEach(n => {
    for (const a of Array.from(n.attributes)) {
      if (/^on|^data-(?!state|active|open|selected)/i.test(a.name)) n.removeAttribute(a.name);
      if (a.name === 'src' && a.value.startsWith('data:') && a.value.length > 200) n.setAttribute('src', '[data-uri-omitted]');
    }
  });
  const domExcerpt = clone.outerHTML.replace(/\s{2,}/g, ' ').slice(0, 12000);
  const bg = rgbToHex(getComputedStyle(rootEl).backgroundColor) || rgbToHex(getComputedStyle(document.body).backgroundColor) || '#ffffff';
  const r = parseInt(bg.slice(1, 3), 16), g = parseInt(bg.slice(3, 5), 16), b = parseInt(bg.slice(5, 7), 16);
  const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;

  return {
    title: document.title || '',
    url: location.href,
    surface_tone: luma < 110 ? 'dark' : 'light',
    stage_bg: bg,
    css_vars: cssVars,
    top_colors: topColors,
    keyframes: Array.from(keyframes).slice(0, 30),
    cubic_beziers: Array.from(easings),
    samples: {
      body: sampleStyle(document.body),
      target: sampleStyle(rootEl),
      heading: sampleStyle(heading),
      button: sampleStyle(button),
    },
    dom_excerpt: domExcerpt,
  };
}"""


async def _capture_component(page, selector, out_dir):
    """仅本次成功的局部取样能标记为 component，不能误用上一次残留的 crop.png。"""
    if not selector:
        print("[inspect] 未指定 --selector，仅保存 viewport。请定位具体组件后重采 crop.png。", file=sys.stderr)
        return None
    from playwright.async_api import Error
    try:
        loc = page.locator(selector).first
        await loc.wait_for(state="visible", timeout=6000)
        png = await loc.screenshot(timeout=15000)
    except Error as exc:
        print(f"[inspect] --selector 取样失败 ({type(exc).__name__})，回退 viewport。", file=sys.stderr)
        return None
    if not png:
        return None
    path = out_dir / "crop.png"
    path.write_bytes(png)
    return path


async def inspect(args) -> dict:
    from playwright.async_api import async_playwright

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    w, h = (390, 844) if args.mobile else (args.w, args.h)
    mobile = bool(args.mobile or w < 800)
    rec_sec = max(0.0, min(15.0, float(args.record_sec)))
    tmp_vid_dir = Path(tempfile.mkdtemp(prefix="dd-rec-")) if rec_sec > 0 else None

    try:
        async with async_playwright() as p:
            exe = find_chrome_executable()
            kw = {"args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]}
            if exe:
                kw["executable_path"] = exe
            browser = await p.chromium.launch(**kw)
            try:
                ctx_kw = {
                    "viewport": {"width": w, "height": h},
                    "has_touch": mobile,
                    "is_mobile": mobile,
                    "device_scale_factor": 2,
                }
                if tmp_vid_dir:
                    ctx_kw["record_video_dir"] = str(tmp_vid_dir)
                    ctx_kw["record_video_size"] = {"width": min(w, 720), "height": min(h, 960)}
                ctx = await browser.new_context(**ctx_kw)
                pg = await ctx.new_page()
                pg.set_default_timeout(20000)
                goto_err = None
                try:
                    await pg.goto(args.url, wait_until="domcontentloaded", timeout=20000)
                except Exception as e:
                    goto_err = f"{type(e).__name__}: {e}"
                    print("[inspect] goto 未完成，按当前状态取样:", type(e).__name__, file=sys.stderr)
                await pg.wait_for_timeout(args.wait)

                cur_url = (pg.url or "").strip().lower()
                if cur_url.startswith(("chrome-error://", "about:neterror", "edge-error://")) or (
                    goto_err and cur_url in ("", "about:blank")
                ):
                    raise RuntimeError(f"navigation reached error page ({pg.url!r}): {goto_err or 'network/tunnel failure'}")

                shot_path = out_dir / "shot.png"
                await pg.screenshot(path=str(shot_path), timeout=15000)

                crop_path = await _capture_component(pg, args.selector, out_dir)
                extracted = await pg.evaluate(EXTRACT_JS, args.selector if crop_path else None)
                extracted["capture_scope"] = "component" if crop_path else "viewport"
                dom_html = extracted.pop("dom_excerpt", "")
                (out_dir / "dom_excerpt.html").write_text(dom_html, encoding="utf-8")

                if rec_sec > 0:
                    await pg.wait_for_timeout(int(rec_sec * 1000))
                raw_vid = await pg.video.path() if (rec_sec > 0 and pg.video) else None
                await ctx.close()
            finally:
                await browser.close()

        clip_path = None
        if raw_vid and Path(raw_vid).is_file() and shutil.which("ffmpeg"):
            dest_mp4 = out_dir / "clip.mp4"
            try:
                ff = subprocess.run(
                    [
                        "ffmpeg", "-y", "-sseof", f"-{rec_sec:g}", "-i", raw_vid,
                        "-t", f"{rec_sec:g}",
                        "-vf", "scale='min(720,iw)':-2",
                        "-an", "-c:v", "libx264", "-crf", "28", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", str(dest_mp4),
                    ],
                    capture_output=True, text=True, timeout=60,
                )
                if ff.returncode == 0 and dest_mp4.is_file():
                    clip_path = str(dest_mp4)
            except (subprocess.TimeoutExpired, OSError) as e:
                print(f"[inspect] ffmpeg 压制失败，已保留截图与 tokens: {e}", file=sys.stderr)

        extracted["files"] = {
            "shot": str(shot_path),
            "crop": str(crop_path) if crop_path else None,
            "clip": clip_path,
            "dom_excerpt": str(out_dir / "dom_excerpt.html"),
            "tokens": str(out_dir / "tokens.json"),
        }
        (out_dir / "tokens.json").write_text(json.dumps(extracted, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return extracted
    finally:
        if tmp_vid_dir:
            shutil.rmtree(tmp_vid_dir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取原站截图、短录屏、精简 DOM 与计算样式 tokens")
    ap.add_argument("url")
    ap.add_argument("out_dir")
    ap.add_argument("--selector", default=None)
    ap.add_argument("--w", type=int, default=1280)
    ap.add_argument("--h", type=int, default=800)
    ap.add_argument("--mobile", action="store_true")
    ap.add_argument("--wait", type=int, default=2500)
    ap.add_argument("--record-sec", type=float, default=0.0, help="可选录屏秒数（需本机 ffmpeg）")
    args = ap.parse_args()
    try:
        res = asyncio.run(inspect(args))
        print(json.dumps({
            "ok": True,
            "capture_scope": res["capture_scope"],
            "surface_tone": res["surface_tone"],
            "stage_bg": res["stage_bg"],
            "vars_count": len(res["css_vars"]),
            "top_colors": [c["hex"] for c in res["top_colors"][:6]],
            "keyframes": len(res["keyframes"]),
            "files": res["files"],
        }, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
