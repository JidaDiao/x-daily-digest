# 每日流水线（v2.0 · 后台静默囤料）

时区：**Asia/Shanghai（UTC+8）**。
v2.0 起不再要求用户每日打卡，也不再硬发 12:00 每日提醒；后台按节奏自动收集、加工并写入持久内容池 `feed_items`，用户随时打开 `https://daily.jidadiao.fun` 刷看即可。

## 后台任务节奏

1. **凌晨 / 上午 · 设计灵感 2.0（每日固定 10 条）**：
   - Muse 按 [design-inspiration.md](design-inspiration.md) 与 `src/design/sources.yaml` 准备 10 条设计灵感（Web/macOS Live Demo + App Mobbin，不限比例），经 `build.py --export-feed` 校验后 POST 至 `/api/feed/ingest`。
2. **10:20 · 公开源并发抓取（`collect.py`）**：
   - 并发抓取 `github` + `hn`（Top & Show HN）+ `ai`（官方一手 AI/工程源）+ `blog`（93 站独立博客，相关性门控 + **每日严格精选 1 篇**），产出 `items-public-DATE.json`。
   - `linux.do` 已知 Cloudflare 拦截优雅跳过。
3. **~10:30 · X 素材（Grok Bot）**：
   - 覆盖前日 12:00 – 当日 10:30，产出 `items-DATE.json` 投递到 VPS `/srv/daily/inbox/x/`。
   - **已彻底移除周六副业精选（`items-sidehustle-*.json`）**。
4. **素材齐后 · Muse 语义加工并入库**：
   - Muse 调 `GET /api/preference-brief` → 加工 X + 公开源 + 1 篇博客 → 调用 `POST /api/feed/ingest` 写入 `prefs.db.feed_items`。
   - 若 Muse 未跑，可用 `score.py --date DATE --record-pushed` 或 `collect.py --ingest-fallback` 确定性兜底入库。
5. **每周一 · 每周主题皮肤（Muse）**：
   - Muse 基于收藏的 `design-tokens` 生成一套新皮肤 JSON，调用 `POST /api/theme/weekly` 生效（信息流主骨架不变，4 周元素冷却、色相差 ≥ 30°）。
