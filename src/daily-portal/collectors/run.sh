#!/usr/bin/env bash
# DiaoDaily 公开来源抓取，每日 5 批 Asia/Shanghai，显式 --batch 优先
set -o pipefail
cd "$(dirname "$0")" || exit 1
mkdir -p logs
python3 collect.py --batch auto "$@" 2>&1 | tee -a "logs/collect-$(TZ=Asia/Shanghai date +%F).log"
