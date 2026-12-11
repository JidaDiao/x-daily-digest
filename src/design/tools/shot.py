#!/usr/bin/env python3
"""稳定截图：python3 tools/shot.py URL OUT.png [--w 390 --h 844] [--selector CSS] [--full] [--wait 2500]
复用 dd_common.paths.find_chrome_executable()（兼容 macOS 与 Linux）；
导航 20s 超时，只等 domcontentloaded，再固定等 wait ms；外层建议套 `timeout -k 5 45`。
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys

_SRC_ROOT = Path(__file__).resolve().parents[2]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
from dd_common.paths import find_chrome_executable  # noqa: E402


async def capture(args) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        exe = find_chrome_executable()
        kw = {"args": ["--no-sandbox", "--disable-gpu"]}
        if exe:
            kw["executable_path"] = exe
        browser = await p.chromium.launch(**kw)
        try:
            mobile = args.w < 800
            dpr = args.dpr if args.dpr else 2
            pg = await browser.new_page(
                viewport={"width": args.w, "height": args.h},
                has_touch=mobile,
                is_mobile=mobile,
                device_scale_factor=dpr,
            )
            pg.set_default_timeout(20000)
            try:
                await pg.goto(args.url, wait_until="domcontentloaded", timeout=20000)
            except Exception as e:
                print("[shot] goto 未完成，按当前状态截图:", type(e).__name__)
            await pg.wait_for_timeout(args.wait)
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if args.selector:
                loc = pg.locator(args.selector).first
                await loc.wait_for(state="visible", timeout=6000)
                await loc.screenshot(path=str(out_path), timeout=15000)
            else:
                await pg.screenshot(path=str(out_path), full_page=args.full, timeout=15000)
            print("[shot] ok", str(out_path))
        finally:
            await browser.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("out")
    ap.add_argument("--w", type=int, default=390)
    ap.add_argument("--h", type=int, default=844)
    ap.add_argument("--dpr", type=int, default=2)
    ap.add_argument("--selector", default=None, help="可选 CSS 选择器，精准裁剪目标元素")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--wait", type=int, default=2500)
    args = ap.parse_args()
    try:
        asyncio.run(capture(args))
        return 0
    except Exception as e:
        print("[shot] FAIL", e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
