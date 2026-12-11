#!/usr/bin/env python3
"""Design Vault 薄壳 CLI（供脚本、subagent 或无 MCP 环境使用）。"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vault_client import VaultClient, format_catalog_markdown, format_taste_markdown  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="design-vault", description="Design Vault CLI")
    p.add_argument("--mode", choices=("remote", "local"))
    p.add_argument("--url")
    p.add_argument("--token")
    p.add_argument("--db")
    sp = p.add_subparsers(dest="cmd", required=True)

    pr = sp.add_parser("profile")
    pr.add_argument("--platform")
    pr.add_argument("--md", action="store_true")

    se = sp.add_parser("search")
    se.add_argument("query", nargs="?", default="")
    se.add_argument("--intent", default="")
    se.add_argument("--mechanism", default="")
    se.add_argument("--vibe", default="")
    se.add_argument("--preset", default="auto")
    se.add_argument("--diversity", type=float, default=0.28)
    se.add_argument("--platform")
    se.add_argument("--category")
    se.add_argument("--role")
    se.add_argument("--granularity", default="all")
    se.add_argument("--has-code", action="store_true", default=None)
    se.add_argument("--include-recommended", action="store_true")
    se.add_argument("--limit", type=int, default=6)

    mt = sp.add_parser("match")
    mt.add_argument("--json", required=True, help="JSON 对象或 '-' 从 stdin 读取")

    gt = sp.add_parser("get")
    gt.add_argument("element_id")
    gt.add_argument("--include-demo", action="store_true")
    gt.add_argument("--download-media", action="store_true")

    us = sp.add_parser("usage")
    us.add_argument("element_id")
    us.add_argument("--project", required=True)
    us.add_argument("--feature", required=True)
    us.add_argument("--note")

    ar = p.parse_args(argv)
    cli = VaultClient(mode=ar.mode, base_url=ar.url, token=ar.token, db_path=ar.db)
    try:
        if ar.cmd == "profile":
            cat = cli.get_catalog(platform=ar.platform)
            if ar.md:
                sys.stdout.write(format_taste_markdown(cat) + "\n" + format_catalog_markdown(cat))
                return 0
            out = cat
        elif ar.cmd == "search":
            out = cli.search(
                query=ar.query, intent_query=ar.intent, mechanism_query=ar.mechanism, vibe_query=ar.vibe,
                weight_preset=ar.preset, diversity=ar.diversity, platform=ar.platform, category=ar.category,
                atom_role=ar.role, granularity=ar.granularity, has_code=ar.has_code,
                include_recommended=ar.include_recommended, limit=ar.limit,
            )
        elif ar.cmd == "match":
            doc = json.load(sys.stdin) if ar.json == "-" else json.loads(ar.json)
            out = cli.match_slots(**doc)
        elif ar.cmd == "get":
            out = cli.get_element(ar.element_id, include_demo=ar.include_demo, download_media=ar.download_media)
        else:
            out = cli.record_usage(ar.element_id, project=ar.project, feature=ar.feature, note=ar.note)
    except Exception as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
