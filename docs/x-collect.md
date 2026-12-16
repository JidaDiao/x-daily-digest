# X 素材采集规范

Grok Bot 每日宽收 4 批，Muse 负责最终筛选、聚类、中文改写与入库。按[上海时间表](schedule.md)运行。停用周六副业、静态日报和定点打卡消息。

| 投递时间 | 采集窗口（左闭右开，上海时间） | 文件批次后缀 |
|---|---|---|
| 07:30 | 前日 21:30 至当日 07:30 | T07 |
| 13:30 | 07:30 至 13:30 | T13 |
| 17:30 | 13:30 至 17:30 | T17 |
| 21:30 | 17:30 至 21:30 | T21 |

- 用 `search_posts_all` 的 `start_time`，不在 query 里写 `since:`。按窗口结束时刻截断，按帖子 ID 去重。用 `get_posts_by_ids` 取详情和配图。
- 收 AI 模型与价格、网络与 VPS、一手实测、开源工具。保留原文、作者、原链接、发布时间、真实互动量与媒体，边界材料交 Muse 复核。排除二次元/ACG/动画、安卓去广告、Rust 专题、族谱类、AI 凑数 listicle 和单张榜单。
- 在 VPS `/srv/daily/inbox/x/` 原子投递 `items-YYYY-MM-DDTHH.json`，沿用[条目结构](io-schema.md)，顶层有 `date`、`batch` 和 `items`。例如 `items-2026-12-16T13.json` 的 `batch` 为 `2026-12-16T13`。媒体在 `media/` 下按批次分开。重试使用原批次，禁止覆盖其他批次或写 `items-sidehustle-*.json`。
- 429 时保留已取得的素材，5xx 时如实标记缺失，状态文件用 `items-YYYY-MM-DDTHH.status.json`，不得伪造条目。漏批按原窗口补投。
- 接受 Muse 的批审请求时，按[协同协议](dual-llm-protocol.md)逐项返回结果。每日预算 40，保留 8 次给 P0。Grok 不持有 VPS API 凭据，不直接写入推荐流。
