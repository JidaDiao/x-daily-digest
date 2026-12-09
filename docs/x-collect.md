# X 素材采集规范

由 **Grok Bot** 每天约 10:30 产出，投递到 VPS `/srv/daily/inbox/x/items-YYYY-MM-DD.json`（含 `media/`），交由 Muse 统一加工并写入持久信息流。

> **2026-12-10 变更**：已彻底取消「周六副业精选（`items-sidehustle-*.json`）」，Grok Bot 不再运行周六副业任务。

## 依赖与容错
- `search_posts_all`：使用 `start_time`，不要在 query 里写 `since:`。
- `get_posts_by_ids`：取详情和配图；429 限流时先用已拿到的，5xx 时如实标注「X 来源今日暂缺」，严禁编造数据。

## 窗口与话题
- 窗口：前一天 12:00 到当天 10:30（Asia/Shanghai）。
- 话题：AI 模型与价格、中转站/VPS/网络封锁、一手实测、开源工具。
- 严禁收录：二次元/ACG/动画、安卓去广告、Rust 专题、族谱类、AI 凑数 listicle、只有一张榜单图。
- 写 `/srv/daily/inbox/x/items-YYYY-MM-DD.json`（schema 见 `docs/io-schema.md`）。
