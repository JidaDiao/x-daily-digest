# DiaoDaily 多批次调度

时区统一用 Asia/Shanghai（UTC+8）。下表是待批准的切换时刻，修改代码不会更新线上 cron 或 Botbridge 任务。平台只写持久内容池，不恢复打卡、每日推送、周六副业或 `gh-pages` 静态日报。

| 上海时间 | 任务 | 交付 |
|---|---|---|
| 07:20、10:20、13:20、17:20、21:20 | 公开源 5 批 | `items-public-YYYY-MM-DDTHH.json` |
| 07:30、13:30、17:30、21:30 | [Grok Bot 宽收 X](x-collect.md) 4 批 | `items-YYYY-MM-DDTHH.json` 和真实媒体 |
| 每个公开源批次的 :45 | [Muse 终审](muse-protocol.md) | 合并同小时新到素材，10 点批不等 X，去重、改写、聚类、评分后调 `POST /api/feed/ingest` |
| 08:30、19:30 | [设计灵感](design-inspiration.md) 早晚批 | `--batch am` 和 `--batch pm`，各目标 7 条，通常 6–8 条，校验范围 5–8 条 |
| 周一 | 每周主题皮肤 | Muse 基于收藏元素调 `POST /api/theme/weekly`，4 周元素冷却、色相差 ≥30°，保持信息流布局 |

## 采集与交接

- VPS 采用 UTC cron 时，公开源对应 `20 2,5,9,13,23 * * *`。使用上海时间确定日期，23:20 UTC 属于上海次日 07:20。全链路使用同一小时标识（例如 `2026-12-16T07`），日期与小时取计划窗口，不取文章发布时间。补跑明确传入原 `--date` 和 `--batch`。
- 运行 `src/daily-portal/collectors/run.sh` 默认加 `--batch auto`，允许显式覆盖。采集端配置 `PREFS_DB`，把 `--out-dir` 和打分器的 `DIGESTS_ROOT` 指向同一个收件目录（建议 VPS 的 `/srv/daily/inbox/x`）。文件内保留 `date`，增加 `batch`。直接运行 `collect.py` 不传批次仍写旧日文件。
- 每批总量 ≤40，GitHub ≤14、HN ≤14、20 站一手 AI/工程 RSS ≤12。93 站独立博客每批 ≤2、每日目标 3–6 篇，`blog_rank ≥ 3.5`，同站冷却 7 天，优先近 30 天新文，宁缺毋滥。Linux.do 失败跳过。Reddit 泛版块和 Daily Papers 关闭。
- 选取前对照近 14 天 active 入库记录及近 7 天其他公开源文件，按规范化 URL 或 ID 去重。同日已抓取且已入库的博客只计一次。保留早批文件。生产方原子替换同批文件，消费方以批次和内容 ID 去重，迟到的批次在下一个窗口补审，跨日检查昨日尾批。
- Grok 协同按批、按阶段打包，日预算 40，最后 8 次保留给 P0。Muse 持有协同写权限，按[双模型协议](dual-llm-protocol.md)处理超时、熔断和复核。
- Muse 缺席时可在配置了 `PREFS_DB` 和 `DIGESTS_ROOT` 的环境执行 `python3 src/digests/lib/score.py --date DATE --blog-limit 6 --record-pushed`。按文件名顺序先读 X 再读公开源，兼容日文件，跳过状态及副业文件。主选默认 30 条，博客另计。也可在采集时用 `--ingest-fallback` 直接兜底，避免同时启用两套写入。
