# DiaoDaily 运行总手册（v2.0）

系统自 **2026-12-10** 起升级为 **「后台静默囤料 + 抖音式全屏信息流 + 每周主题皮肤」**：
- **无每日打卡负担**：取消日历三环签到、取消 12:00 强制每日推送打卡、彻底移除周六副业精选。
- **数据照常每天采集并持久化入库**：用户随时打开手机门户 `https://daily.jidadiao.fun`，像刷抖音一样竖滑浏览，越刷越准。
- **LLM Token 统一归 Muse**：本仓库严禁提交任何 API Key；常规 LLM 生成/改写任务统一归 Muse，VPS 侧仅允许通过 `/etc/daily/api.env`（权限 `600`）配置可选的 Embedding 向量化端点（阿里百炼或自托管双 3090 OpenAI 兼容服务），具体协议见 [docs/muse-protocol.md](docs/muse-protocol.md)。

---

## 1. 仓库与运行时路径

| 角色 | 仓库路径（唯一真源） | VPS 路径 |
|---|---|---|
| 公共路径解析 | `src/dd_common/paths.py` | — |
| 门户、信息流 API、偏好学习 v2 & Design Vault | `src/daily-portal/bin/` (`api.py`, `prefs.py`, `learning.py`, `feed_ranker.py`, `design_vault.py`, `design_embed.py`, `design_synonyms.py`, `build.py`) | `/srv/daily/bin/` |
| Design Vault MCP Server & Skill | `src/design-vault-mcp/` (`server.py`, `vault_client.py`, `cli.py`) & `skills/design-vault/` | —（开发机直连 HTTPS） |
| 信息流前端 & 皮肤 & 信号脚本 | `src/daily-portal/web/` (`feed.html`, `themes/`, `news-signal.js`) | `/srv/daily/www/` |
| 公开源并发采集器 | `src/daily-portal/collectors/collect.py` & `src/daily-portal/etc/sources.yaml` | `/srv/daily/etc/` |
| 打分与文案基线 | `src/digests/lib/` (`score.py`, `pick-rules.md`, `copy-prompt.md`, `pref-summary.py`) | — |
| 设计灵感 2.0 | `src/design/` (`build.py`, `template.html`, `sources.yaml`, `tools/fetch_pool.py`, `design-feedback.js`) | — |
| 偏好库（不入库） | — | `/srv/daily/data/prefs.db`（Schema v7） |

---

## 2. 每日后台静默流水线（Asia/Shanghai）

1. **凌晨 / 上午 · 设计灵感 2.0（固定 10 条）**：
   - 来源：`src/design/sources.yaml`（优先个人 Mobbin Collections + 多源设计站 + macOS 原生应用池），30 天站点冷却。
   - 规则：**固定 10 条**，涵盖 `Web` / `macOS` 可交互 Live Demo 与 `App` Mobbin 原图/原视频，**不限定各品类配额**；`交互 ≥ 4`、`界面 ≥ 3`、`兼具 ≤ 2`。
   - 产物：由 Muse 产出并通过 `src/design/build.py DATE --export-feed ... --check` 校验后，入库 `POST /api/feed/ingest`（静态归档推 `gh-pages` 时遵循外置 `.mp4` 资产目录）。
2. **10:20 · 公开源并发抓取**：
   - 入口：`./src/daily-portal/collectors/run.sh`（支持 `--ingest-fallback` 直接兜底写入内容池）。
   - 源：`github`（Trending + Search New，过滤刷星水仓）、`hn`（HN Top + Show HN）、`ai`（官方一手工程/AI RSS）、`blog`（93 站并发 + 主题相关性门控 + **每日严格精选 1 篇**），`linux.do` 优雅跳过。
3. **~10:30 · X 素材（Grok Bot）**：
   - 窗口：前一日 12:00 – 当日 10:30，投递 `items-DATE.json` 到 VPS `/srv/daily/inbox/x/`。
   - **已彻底移除周六副业精选（`items-sidehustle-*.json`）**。
   - 整类不收 ACG/动画/二次元、安卓去广告、Rust 专题、族谱类、AI 凑数 listicle。
4. **素材齐后 · Muse 语义加工并入库**：
   - Muse 拉取 `GET /api/preference-brief` → 消费 X + 公开源 + 1 篇博客做中文改写、语义打分与聚类 → 调用 `POST /api/feed/ingest` 写入 `prefs.db.feed_items`。
   - 若离线调试或 Muse 未跑，可运行：`PREFS_DB=/srv/daily/data/prefs.db python3 src/digests/lib/score.py --date DATE --record-pushed`。
5. **每周一 · 主题皮肤换装（Muse）**：
   - 主骨架永远不变（保证抖音式全屏竖滑与单手操作手感）；
   - 每周一 Muse 基于高分收藏元素生成一套皮肤 JSON 推至 `POST /api/theme/weekly`（4 周元素冷却 + 色相差 ≥ 30°）。

---

## 3. 推荐与反馈闭环（v2）

- **实时重排**：前端滚动预取 `GET /api/feed`，每次加载 8 条；点 👎 立即上报并丝滑切下一张，下一批预取实时吸收 `learning.py v2` 降权（`author_mute` 单次强降权、`not_interested` 单次细粒度生效、`PENALTY_FLOOR=0.12`、`unvote` 彻底撤销、隐式停留/快划辅助校准）。
- **已踩不再推**：`dislike` 与 `<=2★` 项在 `feed_ranker.py` 中直接过滤不再出现。

---

## 4. 绝对红线

- 严禁提交密钥、token、私钥、`prefs.db` 数据、`/etc/daily/*.env`、`local-data/`
- 严禁 force push，严禁修改 `gh-pages` 历史页面已发布的 `data-sig-id`
- 严禁在本机跑 VPS 专用的 `sync.sh`
- 严禁在代码仓库内硬编码或提交任何 LLM / Embedding API Key；常规 LLM 推理仍统一归 Muse，VPS 侧仅允许通过 `/etc/daily/api.env` 可选配置 Design Vault Embedding 端点（阿里百炼或自托管双 3090 OpenAI 兼容 API）
