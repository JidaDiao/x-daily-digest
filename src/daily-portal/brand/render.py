#!/usr/bin/env python3
"""把 brand/*.svg 栅格化成 Web App 图标，输出到 ../web/。

依赖：Google Chrome（headless 渲染 SVG，保证和浏览器一致）+ ImageMagick（缩放 / 打包 ico）。
用法：python3 src/daily-portal/brand/render.py

品牌「点阵快讯」：车站 / 行情屏那种 LED 点阵拼出「叼」，「口」亮红灯、「刁」亮琥珀灯，
未亮的灯珠做底纹。全部是 <circle>，SVG 不依赖任何字体（DIAODAILY 字样取自 Noto Sans SC，OFL 1.1，已转曲）。
"""
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.abspath(os.path.join(HERE, "..", "web"))
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
MAGICK = shutil.which("magick") or "magick"
BG = "#121110"  # 不透明图标的兜底底色（与 LED 屏底色一致）

# (源 SVG, 输出文件, 尺寸, 是否保留透明)
PNGS = [
    ("icon.svg", "apple-touch-icon.png", 180, False),
    ("icon-rounded.svg", "icon-192.png", 192, True),
    ("icon-rounded.svg", "icon-512.png", 512, True),
    ("icon-maskable.svg", "icon-maskable-192.png", 192, False),
    ("icon-maskable.svg", "icon-maskable-512.png", 512, False),
    ("favicon.svg", "favicon.png", 48, True),
]
COPY = ["favicon.svg", "logo.svg", "logo-dark.svg"]


def chrome_1024(svg_path: str, out_png: str) -> None:
    """Chrome 以 1024 原尺寸渲染（透明底），后续交给 magick 高质量缩放。"""
    with tempfile.TemporaryDirectory() as td:
        html = os.path.join(td, "r.html")
        with open(html, "w") as f:
            f.write(f'<!doctype html><style>html,body{{margin:0;background:transparent}}img{{display:block}}</style>'
                    f'<img src="file://{svg_path}" width="1024" height="1024">')
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--allow-file-access-from-files", "--default-background-color=00000000",
                        "--force-device-scale-factor=1", "--window-size=1024,1024",
                        f"--screenshot={out_png}", f"file://{html}"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    os.makedirs(WEB, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        cache = {}
        for src, out, size, alpha in PNGS:
            if src not in cache:
                cache[src] = os.path.join(td, src + ".png")
                chrome_1024(os.path.join(HERE, src), cache[src])
            args = [MAGICK, cache[src], "-filter", "Lanczos", "-resize", f"{size}x{size}"]
            if not alpha:  # apple-touch / maskable 必须不透明
                args += ["-background", BG, "-alpha", "remove", "-alpha", "off"]
            args += ["-strip", os.path.join(WEB, out)]
            subprocess.run(args, check=True)
            print("png ", out, size)
        # favicon.ico：16/32/48 多尺寸
        subprocess.run([MAGICK, cache["favicon.svg"], "-filter", "Lanczos",
                        "-define", "icon:auto-resize=48,32,16", os.path.join(WEB, "favicon.ico")], check=True)
        print("ico  favicon.ico")
    for name in COPY:
        shutil.copyfile(os.path.join(HERE, name), os.path.join(WEB, name))
        print("copy", name)


if __name__ == "__main__":
    main()
