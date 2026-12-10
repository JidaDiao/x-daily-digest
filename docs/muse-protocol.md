# Muse & Grok 协同协议（DiaoDaily Feed v2.0）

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
      "published_at": "2026-12-08T09:10:00+08:00",
      "date": "2026-12-08"
    }
  ]
}
```

### 第 3 步：设计灵感 2.0（每日固定 10 条，Web/macOS Live Demo + App Mobbin）

参考 `src/design/sources.yaml` 与 `python3 src/design/tools/fetch_pool.py --date DATE`：
- **每日固定 10 条**，`kind` 支持 `Web`、`macOS`、`App`，**具体各品类条数不做硬限制**（当天哪类惊艳就多上哪类）；
- 仍保持 `focus` 覆盖：`交互 ≥ 4`、`界面 ≥ 3`（`兼具 ≤ 2`），且至少 1 条以卡片/标签/图标视觉为主；
- 优先检查用户个人 **Mobbin Collections**（`mobbin list_collections` / `get_collection_contents`），再结合多源设计站（Godly / 60fps / Design Spells / Refero / macOS 原生应用等），遵守 30 天冷却；
- `Web` 和 `macOS` 生成可交互 Live Demo（支持 `knobs` 与可复制 `code`）；`App` 使用 Mobbin 原图或外置压缩 `.mp4`（不内联 base64）；
- 若同步产出静态页：运行 `python3 src/design/build.py DATE --export-feed /tmp/design-feed.json --check`，然后将 `/tmp/design-feed.json` POST 到 `/api/feed/ingest`。
- 可选在 `<!--meta ...-->` 中直接附带 Design Vault 语义字段，便于 Agent 按功能检索：`category`（8 大类之一）、`patterns`、`use_cases`、`aesthetic`、`motion_level`（`none|subtle|expressive`）、`surface_tone`（`light|dark|dual|any`）、`design_principle`、`retrieval_queries`（3–5 条去品牌中英任务问句）及 `adapt_notes` / `avoid_when` / `atoms`（1–4 个按设计思路拆解的原子件）。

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
- 严禁修改主骨架布局定位，保证手机端滑屏手感恒定不变。
