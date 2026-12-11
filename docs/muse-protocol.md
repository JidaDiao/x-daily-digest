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
| **Grok Bot** | 每日抓取 X 公开贴（覆盖前日 12:00 – 当日 10:30），投递 `items-DATE.json` + `media/` 到 VPS `/srv/daily/inbox/x/` | **停用周六副业精选（`items-sidehustle-*.json`）**；不直接向用户发每日打卡消息 |
| **collect.py（本地/VPS）** | 并发抓取 GitHub + HN Top/Show HN + 官方一手 AI/工程源 + 93 站博客（相关性门控 + **每日精选 1 篇**），产出 `items-public-DATE.json` | 支持 `--ingest-fallback` 在 Muse 未跑时以确定性分兜底入库 |
| **Muse（统一 LLM 加工层）** | ① 资讯+博客中文改写、语义评分、水文过滤、事件聚类并入库；<br>② 每日设计灵感 **10 条**（`Web` / `macOS` Live Demo + `App` Mobbin，不限品类配额）并入库；<br>③ **每周一**基于收藏设计元素生成一套本周主题皮肤包并推送生效 | 通过 `Bearer $DAILY_API_TOKEN` 调 VPS API 完成读写 |

---

## 2. Muse 每日工作流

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
- `design_profile`：设计偏好画像（Web / macOS / App / 标签 / 站点）

### 第 2 步：资讯与博客语义加工并写入持久内容池

读取当天 `items-DATE.json`（X）与 `items-public-DATE.json`（GitHub / HN / 官方 AI 源 / 1 篇博客），结合 `preference-brief` 完成：
1. 标题（≤28 字）与中文核心看点摘要（30–80 字，写清新在哪/数字/对他有用，禁空话）；
2. 语义打分（0–10 分）：`info_gap`、`actionability`、`relevance`、`slop_risk`（≥7 自动拦截）及一句 `fit_reason`；
3. 同一事件聚类 `event_cluster`（英文短 slug）与规范化 `entities`；
4. 博客仅保留最优 **1 篇**（`channel: "blog"`），无合适文章可为 0 篇。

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

### 第 3 步：设计灵感 v5（每日固定 10 条，多品类 + 原站实拍优先 + 双模型保真）

参考 `src/design/sources.yaml` 与 `python3 src/design/tools/fetch_pool.py --date DATE`：
- **每日固定 10 条**，`kind` 支持 `Web`、`macOS`、`App`（各平台配额自由），**至少覆盖 5 个不同 `category`**（8 大标准类：`motion` / `interaction` / `card` / `color_surface` / `typography` / `layout` / `navigation` / `component`），单个 `category ≤ 3` 条；
- 优先先用 `python3 src/design/tools/inspect_site.py URL OUT_DIR` 取样原站截图/短录屏、`dom_excerpt.html` 与 `tokens.json`，并通过 `POST /api/design/media?date=DATE&key=KEY&ext=EXT` 上传至 VPS；
- `Web` 和 `macOS` 支持 `presentation`: `media`（原站高清实拍/录屏）、`hybrid`（实拍 + 高保真双模型复刻，带 `render_diff.py` 验真）与 `demo`（含结构化 `palette` / `type_scale` 或高保真交互组件），**禁止凭记忆提交无 `<style>` 单行线框、畸形字符串 `knobs` 或单行伪代码 `code`**；
- 按 [dual-llm-protocol.md](dual-llm-protocol.md) 走 `/api/collab/jobs`（`dual_bakeoff` / `dual_critic` / `dual_review`，Grok 没 token 时自动降级 `muse_only` 并锁死有实拍条目的 `default_view="media"`）；
- `POST /api/feed/ingest` 推荐携带 `"strict_design": true` 启用草图拒收门禁；同时关注 `preference-brief` 中的 `design_quality_issues`（`poor_repro` 待返工清单）、`design_category_recent` 与 `collab_scorecard`。
- 若同步产出静态页：运行 `python3 src/design/build.py DATE --export-feed /tmp/design-feed.json --check`，然后将 `/tmp/design-feed.json` POST 到 `/api/feed/ingest`。

### 第 3.5 步：Design Vault 按需语义补标与原子拆解（解耦调用方）

对尚未补标或未拆解的高信号条目（`status IN ('favorite','avoid')`），Muse（或百炼 / 自托管脚本）可周期性拉取队列并写回：
- 拉取待处理队列：`GET https://daily.jidadiao.fun/api/design/elements/unenriched?limit=20`（需 `DAILY_API_TOKEN`）
- 批量写回语义字段、`retrieval_queries` 与 `1–4` 个 `atoms[]`（每项含 `title`、`atom_role` ∈ `structure|affordance|state_cue|motion|surface|choreography`、`design_principle`、`pairs_with` 及可选 `css`/`js`）：
  `POST https://daily.jidadiao.fun/api/design/elements/enrich`（入库后服务端异步补算三视角向量）。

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
