#!/usr/bin/env python3
"""DiaoDaily 共享路径与运行环境解析。

优先读取环境变量；若未设置，则在历史云端箱路径（/workspace/*）、
VPS 路径（/srv/daily/*）与当前仓库相对路径之间自动解析，彻底消除硬编码。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def repo_root() -> Path:
    """返回仓库根目录（.../src/common/paths.py -> parents[2]）。"""
    return Path(__file__).resolve().parents[2]


def digests_root() -> Path:
    """返回 digests 根目录（默认优先 DIGESTS_ROOT，其次存在的 /workspace/digests，否则仓库 src/digests）。"""
    env = os.environ.get("DIGESTS_ROOT")
    if env:
        return Path(env)
    ws = Path("/workspace/digests")
    if ws.is_dir():
        return ws
    return repo_root() / "src" / "digests"


def portal_root() -> Path:
    """返回 daily-portal 根目录。"""
    env = os.environ.get("DAILY_PORTAL_ROOT")
    if env:
        return Path(env)
    ws = Path("/workspace/daily-portal")
    if ws.is_dir():
        return ws
    return repo_root() / "src" / "daily-portal"


def portal_bin_dir() -> Path:
    """返回 daily-portal/bin 目录（prefs.py / learning.py / api.py）。"""
    env = os.environ.get("DAILY_PORTAL_BIN")
    if env:
        return Path(env)
    local = repo_root() / "src" / "daily-portal" / "bin"
    if local.is_dir():
        return local
    srv = Path("/srv/daily/bin")
    if srv.is_dir():
        return srv
    return portal_root() / "bin"


def news_signal_js_path() -> Path:
    """返回最新 news-signal.js 文件路径。"""
    env = os.environ.get("NEWS_SIGNAL_JS")
    if env:
        return Path(env)
    local = repo_root() / "src" / "daily-portal" / "web" / "news-signal.js"
    if local.is_file():
        return local
    ws = Path("/workspace/daily-portal/web/news-signal.js")
    if ws.is_file():
        return ws
    return local


def sources_yaml_path() -> Path:
    """返回 sources.yaml 配置文件路径。"""
    env = os.environ.get("DAILY_SOURCES_YAML")
    if env:
        return Path(env)
    local = repo_root() / "src" / "daily-portal" / "etc" / "sources.yaml"
    if local.is_file():
        return local
    srv = Path("/srv/daily/etc/sources.yaml")
    if srv.is_file():
        return srv
    return local


def design_root() -> Path:
    """返回 design 根目录。"""
    env = os.environ.get("DESIGN_ROOT")
    if env:
        return Path(env)
    local = repo_root() / "src" / "design"
    if local.is_dir():
        return local
    ws = Path("/workspace/inspo/web/design")
    if ws.is_dir():
        return ws
    return local


def find_chrome_executable() -> str | None:
    """探测可用的 Chrome/Chromium 可执行文件路径；找不到时返回 None 交由 Playwright 默认内核。"""
    candidates = [
        os.environ.get("PLAYWRIGHT_CHROME"),
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
    ]
    for p in candidates:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None
