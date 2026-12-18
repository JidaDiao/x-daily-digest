# DiaoDaily 运行总手册（v2.0）

系统自 **2026-12-10** 起升级为 **「后台静默囤料 + 抖音式全屏信息流 + 每周主题皮肤」**：
- **无每日打卡负担**：取消日历三环签到、取消 12:00 强制每日推送打卡、彻底移除周六副业精选。
- **每隔几小时采集新料并持久化入库**：用户随时打开手机门户 `https://daily.jidadiao.fun`，像刷抖音一样竖滑浏览，越刷越准。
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

## 2. 后台多批次流水线（Asia/Shanghai）

各窗口与上线建议见 [docs/schedule.md](docs/schedule.md)。不推送打卡，不生成或发布新的 `gh-pages` 静态日报。

1. **公开源每天 5 批**。运行 `src/daily-portal/collectors/run.sh`，默认 `--batch auto`，输出 `items-public-YYYY-MM-DDTHH.json`。每批 ≤40 条，含 GitHub、HN Top/Show、20 站 AI/工程 RSS 及 93 站独立博客池。选取前按 URL 和 ID 对照 14 天入库记录与 7 天其他批次文件。博客每批 ≤2、每日目标 3–6 篇，同站冷却 7 天，`blog_rank ≥ 3.5`。Linux.do 不可用时跳过。
2. **X 每天 4 批**。Grok Bot 按连续窗口宽收，投递 `items-YYYY-MM-DDTHH.json` 到 VPS `/srv/daily/inbox/x/`。两类文件的 `batch` 与文件名中的上海日期小时一致。禁收 ACG/动画/二次元、安卓去广告、Rust 专题、族谱类和 AI 凑数 listicle。停用周六副业精选。
3. **Muse 按批终审入库**。读取 `GET /api/preference-brief`，合并去重、中文改写、打分、聚类，用 `POST /api/feed/ingest` 入库。Grok 复核按批打包，默认每日 40 次、最后 8 次留给 P0。缺批不阻塞，补跑用原批次。兜底用 `score.py --date DATE --blog-limit 6 --record-pushed`（先设置 `PREFS_DB`、`DIGESTS_ROOT`）。
4. **设计灵感 v5.2 早晚两批**。自 2026-12-19 起，选题、阶段记录、构建使用相同的 `--batch am` 或 `--batch pm`。每批 5–8 条，目标 7 条。App 1–3、macOS 1–3、Web 1–4，全天目标 4 / 3 / 7。交互和界面各 ≥3、兼具 ≤2，5 条短批各 ≥2 且 Web ≤3。每批至少 4 类、单类 ≤2，选题预留 ≥3 条复刻或 token 舞台，轮换卡片与配色，每天 ≥1 条图标。独立站冷却 30 天，目录按具体作品去重。Mobbin 每批 ≤2、每日 ≤4、7 天 ≤14，同批品牌去重。App 取原素材，macOS 只取真实桌面 UI，禁采官网营销 Hero。用 `build.py DATE --batch am --blocks DIR --export-feed FILE --check` 校验，按[设计规范](docs/design-inspiration.md)严格入库。旧日期仍执行原规则。
5. **周一主题皮肤**。Muse 基于收藏生成皮肤 JSON，推至 `POST /api/theme/weekly`。元素冷却 4 周，色相差 ≥30°，主骨架与单手竖滑手感保持不变。

---

## 3. 推荐与反馈闭环（v2）

- **设计平台打散**。设计频道与综合频道连续两张设计卡同平台时，优先选符合来源上限的其他平台高分卡。仅剩同平台时继续出卡。
- **实时重排**：前端滚动预取 `GET /api/feed` 或 `POST /api/feed`，默认每次 8 条。长会话用 JSON 数组排除已加载 ID，回到前台可用 `POST /api/feed/peek` 探测新料。点 👎 即时上报，下一批预取实时吸收 `learning.py v2` 降权（`author_mute` 单次强降权、`not_interested` 单次细粒度生效、`PENALTY_FLOOR=0.12`、`unvote` 彻底撤销、隐式停留/快划辅助校准）。
- **已踩不再推**：`dislike` 与 `<=2★` 项在 `feed_ranker.py` 中直接过滤不再出现。

---

## 4. 绝对红线

- 严禁提交密钥、token、私钥、`prefs.db` 数据、`/etc/daily/*.env`、`local-data/`
- 严禁 force push，严禁修改 `gh-pages` 历史页面已发布的 `data-sig-id`
- 严禁在本机跑 VPS 专用的 `sync.sh`
- 严禁在代码仓库内硬编码或提交任何 LLM / Embedding API Key；常规 LLM 推理仍统一归 Muse，VPS 侧仅允许通过 `/etc/daily/api.env` 可选配置 Design Vault Embedding 端点（阿里百炼或自托管双 3090 OpenAI 兼容 API）
