#!/usr/bin/env python3
"""Design Vault MCP Server（stdio，极薄无状态代理，直连 VPS /api/design/*）。"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcp.server.fastmcp import FastMCP  # noqa: E402
from vault_client import VaultClient, format_catalog_markdown, format_taste_markdown  # noqa: E402

mcp = FastMCP("design-vault")
_CLIENT: VaultClient | None = None


def get_client() -> VaultClient:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = VaultClient()
    return _CLIENT


def set_client(client: VaultClient | None) -> None:
    """允许测试注入 local/mock VaultClient。"""
    global _CLIENT
    _CLIENT = client


@mcp.tool()
def get_taste_profile(platform: str | None = None) -> dict:
    """获取个人设计收藏库的紧凑总览地图（分类/平台/角色计数、高频 patterns）与明确回避的审美红线。"""
    return get_client().get_catalog(platform=platform)


@mcp.tool()
def search_design_elements(
    query: str = "",
    intent_query: str = "",
    mechanism_query: str = "",
    vibe_query: str = "",
    weight_preset: str = "auto",
    diversity: float = 0.28,
    platform: str | None = None,
    category: str | None = None,
    atom_role: str | None = None,
    pattern: str | None = None,
    focus: str | None = None,
    motion_level: str | None = None,
    surface_tone: str | None = None,
    granularity: str = "all",
    has_code: bool | None = None,
    include_recommended: bool = False,
    max_per_parent: int = 2,
    limit: int = 6,
) -> dict:
    """按功能意图、交互机制与视觉气质三视角检索个人收藏的设计条目与原子件，返回紧凑摘要与同类 avoid_matches 红线。

    推荐优先拆填 intent_query（解决什么 UX 问题）、mechanism_query（偏好什么交互/动效机制）、vibe_query（视觉气质），也可仅传 query。
    weight_preset 可选 auto | functional | visual | motion；diversity（0~0.85）越小越聚向单一最优，越大越覆盖多种解法路线。
    """
    return get_client().search(
        query=query,
        intent_query=intent_query,
        mechanism_query=mechanism_query,
        vibe_query=vibe_query,
        weight_preset=weight_preset,
        diversity=diversity,
        platform=platform,
        category=category,
        atom_role=atom_role,
        pattern=pattern,
        focus=focus,
        motion_level=motion_level,
        surface_tone=surface_tone,
        granularity=granularity,
        has_code=has_code,
        include_recommended=include_recommended,
        max_per_parent=max_per_parent,
        limit=limit,
    )


@mcp.tool()
def plan_design_slots(
    goal: str,
    platform: str,
    slots: list[dict],
    surface_tone: str | None = None,
    motion_level: str | None = None,
    diversity: float = 0.28,
    include_recommended: bool = False,
) -> dict:
    """一次往返为一个页面/功能拆出的 2–5 个设计槽位批量匹配候选收藏，并附跨槽位风格兼容性提示与全局 avoid_guardrails。

    slots 每项形如 {"slot": "filter", "intent_query": "...", "mechanism_query": "...", "vibe_query": "...", "category": "interaction", "weight_preset": "functional"}（亦兼容 query 简写）。
    """
    return get_client().match_slots(
        goal=goal,
        platform=platform,
        slots=slots,
        surface_tone=surface_tone,
        motion_level=motion_level,
        diversity=diversity,
        include_recommended=include_recommended,
    )


@mcp.tool()
def get_design_element(
    element_id: str,
    include_demo: bool = False,
    download_media: bool = False,
) -> dict:
    """按 element_id（或历史别名）精读单条收藏的完整实现规格（css/js/code/knobs/params/how/fresh/adapt_notes/avoid_when），并自动附带父级 entry、子 atoms 与 pairs_with 配套原子件。

    默认不返回 demo_html 以节省上下文；若为 App 原图/视频参考，设 download_media=True 将素材（含解码后的 mp4 与关键帧 webp）落盘到本机缓存目录供 read_file 查看。
    """
    return get_client().get_element(element_id, include_demo=include_demo, download_media=download_media)


@mcp.tool()
def record_design_usage(
    element_id: str,
    project: str,
    feature: str,
    note: str | None = None,
) -> dict:
    """在功能实现中实际采纳某条收藏元素后登记轻量复用日志（写入独立 design_usage_log，不影响信息流推荐权重）。"""
    return get_client().record_usage(element_id, project=project, feature=feature, note=note)


@mcp.resource("design-vault://profile/taste", mime_type="text/markdown")
def taste_profile_resource() -> str:
    """个人设计品味画像与回避红线（Markdown）。"""
    return format_taste_markdown(get_client().get_catalog())


@mcp.resource("design-vault://catalog/index", mime_type="text/markdown")
def catalog_index_resource() -> str:
    """当前收藏库类目、原子件角色与高频 patterns 索引（Markdown）。"""
    return format_catalog_markdown(get_client().get_catalog())


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
