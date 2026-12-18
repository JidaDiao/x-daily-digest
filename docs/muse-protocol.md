# Muse & Grok 协同协议（DiaoDaily Feed v2.0）

> **v5 双模型升级（2026-12-12 起）**：设计灵感拆解重构、Design Vault 语义补标、资讯/博客复核与每周主题皮肤已升级为 **Muse × Grok Bot 双模型协同 + Grok 额度熔断自动降级至强化版 `muse_only`**，完整状态机、`/api/collab/*` 端点、熔断矩阵与提示词契约见 [dual-llm-protocol.md](dual-llm-protocol.md)。

自 **v2.0（2026-12-10）** 起，系统升级为「**后台静默囤料 + 抖音式全屏信息流 + 每周设计主题皮肤**」：
- 彻底取消每日打卡、日历三环与周六副业精选；
- 本仓库与 VPS 侧**零 LLM Key / 零 LLM Token 消耗**；
- **所有需要 LLM Token 的智能加工任务统一由 Muse 承接**；VPS 纯 Python 负责持久存储与毫秒级实时重排。

---

## 1. 三方职责边界

| 角色 | 职责 | 变动说明 |
|---|---|---|
| **Grok Bot** | 每天 4 批宽收 X 公开贴，投递 `items-YYYY-MM-DDTHH.json` + `media/` 到 VPS `/srv/daily/inbox/x/` | **停用周六副业精选（`items-sidehustle-*.json`）**；不直接向用户发每日打卡消息 |
| **collect.py（本地/VPS）** | 每天 5 批并发抓取 GitHub、HN、20 站 AI/工程源与 93 站博客，产出 `items-public-YYYY-MM-DDTHH.json` | 支持 `--ingest-fallback` 在 Muse 未跑时以确定性分兜底入库 |
| **Muse（统一 LLM 加工层）** | ① 资讯+博客中文改写、语义评分、水文过滤、事件聚类并入库；<br>② 早晚各 5–8 条设计灵感（Web/macOS 取样与复刻、App 用原素材）并入库；<br>③ **每周一**基于收藏设计元素生成一套本周主题皮肤包并推送生效 | 通过 `Bearer $DAILY_API_TOKEN` 调 VPS API 完成读写 |

---

## 2. Muse 按批处理

按[上海时间表](schedule.md)运行。停止向 `gh-pages` 发布静态日报。协同默认每天 40 次，最后 8 次留给 P0。每个窗口打包复核，Muse 统一记录协同任务及结果。

### 第 1 步：拉取最新偏好上下文

```http
GET https://daily.jidadiao.fun/api/preference-brief?days=30
Authorization: Bearer <DAILY_API_TOKEN>
```

返回内容包含：
- `manual_rules`：用户手动声明的硬偏好/硬黑名单（最高优先级）
- `top_liked_keys` / `top_avoided_keys`：经过 `learning.py v2` 原因分级加权后的真实钥匙分数
- `dislike_reason_counts` / `like_reason_counts`：近 30 天结构化原因统计（如 `no_info_gap`、`low_quality`、`not_interested`、`author_mute`）
- `recent_comments`：用户手写短评
- `design_profile` 提供设计偏好画像。`design_kind_recent` 与 `design_focus_recent` 统计近 7 天有效设计入库，按 Web / macOS / App 和交互 / 界面 / 兼具分别计数。

### 第 2 步：资讯与博客语义加工并写入持久内容池

读取收件目录中的 `items-DATE*.json` 与 `items-public-DATE*.json`。以顶层 `batch` 区分小时批次，兼容旧日文件，忽略 `.status.` 和副业文件。按稳定的内容 ID、规范化 URL 和事件聚类去重，GitHub 用 `gh:repo/owner/repo`。已处理批次不再派单，迟到的文件另行补审。结合 `preference-brief` 完成以下工作。
1. 标题（≤28 字）与中文核心看点摘要（30–80 字，写清新在哪/数字/对他有用，禁空话）；
2. 语义打分（0–10 分）：`info_gap`、`actionability`、`relevance`、`slop_risk`（≥7 自动拦截）及一句 `fit_reason`；
3. 同一事件聚类 `event_cluster`（英文短 slug）与规范化 `entities`；
4. 博客用 `channel: "blog"`。每批至多 2 篇，每日目标 3–6 篇，同站间隔 7 天，优先近 30 天文章，`blog_rank ≥ 3.5`。质量不足允许空批。
5. 资讯、边界案例和博客合并为一次 P3 请求，`target_id` 用 `YYYY-MM-DDTHH`。Grok 返回逐项分和博客排序，Muse 按当日余量终审。单次请求超时或额度不足按 `muse_only` 入库。

写入持久内容池：

```http
POST https://daily.jidadiao.fun/api/feed/ingest
Authorization: Bearer <DAILY_API_TOKEN>
Content-Type: application/json
```

```json
{
  "items": [
    {
      "item_id": "x:2129861594402398326",
      "channel": "news",
      "source": "x",
      "title": "搬瓦工东京 Reality 节点 2.5 天被偷 190G 流量",
      "summary": "作者把 8443 端口 SNI 设为微软官网（Akamai CDN），被当成透明跳板跑满 30MB/s；换成同地区小众 TLS1.3 站后流量立即归零。",
      "url": "https://x.com/InfiCheesy/status/2129861594402398326",
      "author": "InfiCheesy",
      "topic": "中转站/VPS/网络封锁",
      "tags": ["vps", "reality", "sni"],
      "entities": ["reality", "akamai", "bandwagonhost"],
      "event_cluster": "reality-cdn-sni-abuse",
      "base_score": 78.0,
      "muse_scores": {
        "info_gap": 9.2,
        "actionability": 8.8,
        "relevance": 9.5,
        "slop_risk": 1.0,
        "fit_reason": "一手排障复盘 + 可直接避免流量被刷"
      },
      "payload": {
        "metrics": {"likes": 940, "reposts": 276, "replies": 84},
        "quote": "原文关键摘录（可选）",
        "bullets": ["核心要点 1（可选，长推/博客建议 2–3 条）"],
        "discuss": "https://news.ycombinator.com/item?id=...（可选）",
        "also": [{"source": "hn", "title": "同事件讨论", "url": "https://..."}],
        "media": [{"src": "https://...", "alt": "仅原帖真带图时提供"}]
      },
      "published_at": "2026-12-08T09:10:00+08:00",
      "date": "2026-12-08"
    }
  ]
}
```

> `news` / `blog` 的 `payload` 所有子字段均可选，前端有则展示、纯文字无图绝不渲染空白占位；`collect.py` 与 `score.py` 会自动透传 GitHub `stars` / `stars_today` / `language`、HN `points` / `comments` / `discuss`、博客 `word_count` / `read_min` 与去重合并后的 `also`。

### 第 3 步　设计灵感 v5.2 早晚批

自 2026-12-19 起，每批 5–8 条，目标 7 条。App 1–3、macOS 1–3、Web 1–4，全天目标 4 / 3 / 7。每批至少 4 类、单类 ≤2，交互和界面各 ≥3、兼具 ≤2。5 条时 Web ≤3，macOS 目标 1，交互和界面各 ≥2。全天至少 5 类、单类 ≤3。每批 2 个探索位，至少 3 条 `hybrid` 或 `demo`，全天至少 6 条。旧日期执行原规则。

1. 运行 `python3 src/design/tools/fetch_pool.py --date DATE --batch am --target 7 --prefs-db "$PREFS_DB"` 读取只读快照，跨机器仅传建议与配额。按[选题规范](design-inspiration.md)核对 `source_quotas`、`kind_quota`、`suggested_slots` 和 `warnings`。晚批用 `--batch pm`，根据 `today_kind_counts` 和 `today_subtopic_counts` 补齐平台与子题，每天至少 1 条 `iconography`，轮换卡片与配色。
2. 目录站必须进入具体组件或作品子页。用 `python3 src/design/tools/inspect_site.py URL OUT_DIR --selector CSS` 取样。确认 `tokens.json.capture_scope=component` 后用 `crop.png`，只有整屏时传 `--ref-scope viewport`。截图或视频通过 `POST /api/design/media?date=DATE&key=KEY&ext=EXT` 上传。App 只用原图或原视频。Mobbin 每批 ≤2、每日 ≤4、7 天 ≤14，同批品牌不可重复。macOS 须取 `target_ui` 指定的桌面实景，官网营销 Hero 以 `marketing_hero_rejected` 退回。
3. 依照[协同协议](dual-llm-protocol.md) 创建 P0 任务，必跑 `grok-blueprint`，提交 `spec` 后生成。用 `render_diff.py` 验真，视觉评审后复验修订稿。调度端对蓝图、批审、视觉评审分别设置 180s，生成设置 210s。Grok 不可用时上报降级，由 Muse 补做同一蓝图及硬检，保留补审标记。
4. 填实 `params`（至少两项）、`design_principle`、`adapt_notes`、交互的 `how` 和 `fresh`。配色至少 3 个不同的 `palette` 色值，排版至少 2 阶 `type_scale`。有 `demo_html` 就附 ≥ 4 行、≥ 40 字符的有效 `code`。将裁判返回的 `craft_meta`、`fidelity` 和 `default_view` 原样传入。单模型硬检通过且最终分 ≥ 75 或双模型达标 ≥ 78 时优先展示复刻。
5. 运行 `python3 src/design/build.py DATE --batch am --blocks DIR --export-feed design-DATE-am.json --check`（晚批统一换成 `pm`，使用独立 blocks 目录），给导出对象增加顶层 `"strict_design": true` 后提交到 `POST /api/feed/ingest`。核对 `filtered`、`reasons` 和 `warnings`。遇到 `directory_homepage_rejected` 必须更换 URL 并重新取样。查看 `design_quality_issues` 中的 `poor_repro` 返工项，不对原站扣分。

交互与动效须实测状态转换。出现 `static_interaction_demo` 时重做交互或更换素材。卡片与图标突出自身造型，配色须给出完整可迁移色板或用色实景，纯色板可省略 `demo_html`，直接展示 `token` 舞台。

### 第 3.5 步　执行 P2 补标与原子拆解

Muse 用 `YYYY-MM-DD-am` 或 `YYYY-MM-DD-pm` 作为 `target_id`，使用 `enrich-review.md` 每批复核 5–10 条，覆盖本期实拍、缺字段内容及高信号存量。使用实际 `element_id`，补齐设计原理、迁移建议和不适用场景。Grok 批审超时为 180s，降级标 `source="muse"`，恢复后复核为 `source="dual"`。

- 拉取待处理队列：`GET https://daily.jidadiao.fun/api/design/elements/unenriched?limit=20`（需 `DAILY_API_TOKEN`）
- 批量写回语义字段、`retrieval_queries` 与 `1–4` 个 `atoms[]`（每项含 `title`、`atom_role` ∈ `structure|affordance|state_cue|motion|surface|choreography`、`design_principle`、`pairs_with` 及可选 `css`/`js`）：
  `POST https://daily.jidadiao.fun/api/design/elements/enrich`（入库后服务端异步补算三视角向量）。

### 信息流查询契约

`GET /api/feed` 和 `GET /api/feed/peek` 的查询参数也可经同路径 POST 发送。POST 使用 JSON 对象，正文上限 128 KiB，参数放在正文中，不与 URL 参数合并。

| 参数 | 适用范围 | 规则 |
|---|---|---|
| `channel` | 两者 | `all`（默认）、`news`、`design`、`blog`，未知字符串回退 `all` |
| `category` | 两者 | 仅 design 生效，缺省、空值或 all 表示不限，未知分类返回空结果 |
| `exclude` | 两者 | GET 用逗号分隔，POST 用字符串数组。最多 2000 个 ID，每个 1–200 字符 |
| `limit`、`include_seen` | feed | 默认 8，整数限制在 1–30。默认不回放，传 true 或 1 允许回放 |
| `since` | peek | 可选 ISO 8601 时间戳，建议使用上次成功查询的 `generated_at`（UTC）。只统计严格晚于该时间的入库项，无时区按上海时间 |

feed 返回 `channel, items, has_more, unseen_remaining, generated_at`，卡片结构和媒体签名沿用 GET。peek 只返回 `channel, unseen_count, latest_ingested_at`，无匹配时数量为 0、时间为 null。仅统计 active、未曝光、未踩、评分高于 2 星或未评分、未排除的卡片。两者均不写曝光。

浏览器同源或已允许来源访问。CORS 允许门户、历史 Pages 来源及启用静态服务时的本地调试来源，OPTIONS 成功为 204。每 IP 每 60 秒 feed 90 次、peek 60 次，GET/POST 共用各自的限额。成功 200，参数或 JSON 无效 400，来源或客户端被拒 403，正文过大 413，超限 429。前端不携带服务端凭据。

### 第 4 步：每周一生成本周主题皮肤包

每周一（Asia/Shanghai）根据用户近期在 `prefs.db` 中收藏的高分 `design-tokens` 与设计灵感，生成一套新皮肤 JSON 并提交：

```http
POST https://daily.jidadiao.fun/api/theme/weekly
Authorization: Bearer <DAILY_API_TOKEN>
Content-Type: application/json
```

```json
{
  "week": "2026-W51",
  "name": "灰调网格实验室",
  "stance": "极克制冷灰 + 1px 工程标尺网格，突出代码与交互参数。",
  "elements": ["linear-stagger", "vercel-pulse-dot"],
  "card_style": "swiss-clean",
  "motion": "slide-crisp",
  "bg_pattern": "fine-grid",
  "vars": {
    "--bg": "#eef1f5",
    "--surface": "#ffffff",
    "--fg": "#101418",
    "--muted": "#64707d",
    "--border": "rgba(16,20,24,.10)",
    "--accent": "#0f766e",
    "--accent-soft": "rgba(15,118,110,.10)",
    "--radius": "20px",
    "--shadow": "0 18px 44px -28px rgba(16,20,24,.18)",
    "--ease": "cubic-bezier(.16,1,.3,1)"
  }
}
```

校验规则（服务端自动把关）：
- `elements` 近 4 周内不能重复，且禁止使用已回避或低分元素；
- `--bg` 色相与上一周相差 ≥ 30°（或一中性一有色）；
- `--fg` 与 `--bg`、`--surface`（6 位 hex）的 WCAG 对比度须 ≥ 4.5:1；
- 严禁修改主骨架布局定位，保证手机端滑屏手感恒定不变。
