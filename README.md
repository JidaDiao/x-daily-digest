# x-daily-digest（DiaoDaily「叼报」）

DiaoDaily「叼报」是一个围绕个人技术信息消费与前端设计灵感采集的自动化日报系统，每日产出两条独立内容与对应静态页面：

1. **「叼报」资讯精选**（每日 10–15 条技术/AI/开源/网络动态 + 固定「📝 今日博客」1–3 条 + 周六副业精选）
2. **「设计灵感」**（每日固定 8 条：Web 4 条可交互 live demo + App 4 条 Mobbin 原图/原视频）

对外唯一门户入口为 `https://daily.jidadiao.fun`（总览/往期入口页保留历史名称 **「X 日报」**，不覆写）。  
接手每日运维或跑任务请先读 **[AGENTS.md](AGENTS.md)**，再结合 `docs/` 各专题文档执行。

---

## 一、Git 分支与文档导航

### 分支职责（注意勿踩分支陷阱）

| 分支 | 用途 | 注意事项 |
|---|---|---|
| `master` | GitHub 默认分支，仅含早期 `README.md` | **不要基于 `master` 开发或运行** |
| `main` | 全部核心源码、规则、脚本与交接文档 | 本地开发从 `main` 切功能分支；推 `main` **不会**自动更新线上网站 |
| `gh-pages` | 线上静态页面产物（`DATE.html`、`design/DATE.html`、`hub/index.html`） | **严禁 force push；严禁修改已上线页面的 `data-sig-id` 或覆盖已打分条目** |

### 核心文档索引

| 文档 | 内容 |
|---|---|
| [AGENTS.md](AGENTS.md) | 接手 agent 的每日完整 runbook 与自检清单 |
| [docs/schedule.md](docs/schedule.md) | 每日时间线（Asia/Shanghai）与各定时任务指令 |
| [docs/flow.md](docs/flow.md) | 全链路流程图与 nginx 门户路由说明 |
| [docs/io-schema.md](docs/io-schema.md) | `items-*.json`、`items-public-*.json`、`items-sidehustle-*.json` 数据格式 |
| [docs/x-collect.md](docs/x-collect.md) | X（Twitter）素材与周六副业采集规范 |
| [docs/diaodaily-page.md](docs/diaodaily-page.md) | 叼报资讯页每日换壳、原型池与构建校验规则 |
| [docs/design-inspiration.md](docs/design-inspiration.md) | 设计灵感页 8 条选材、Mobbin 与 live demo 规范 |
| [docs/prefs.md](docs/prefs.md) | `prefs.db`（schema v5）偏好学习与钥匙级加减权机制 |
| [docs/history-rules.md](docs/history-rules.md) | 用户长期口头硬规则与雷区沉淀 |
| [docs/publish-verify.md](docs/publish-verify.md) | `gh-pages` 推送校验、hub 更新与 VPS 同步验证 |
| [docs/environment.md](docs/environment.md) | 环境变量、软件依赖、连接器与路径映射表 |
| [docs/troubleshooting.md](docs/troubleshooting.md) | 缺失来源/连接器异常时的降级策略 |
| [CHANGELOG.md](CHANGELOG.md) | 重要规则与功能迭代记录 |

---

## 二、整体架构与运行机制

项目采用**三端协同 + 反馈闭环**架构：

```mermaid
flowchart LR
  subgraph Sources["外部信息与设计源"]
    GHSRC["GitHub Trending / Search"]
    BLOG["93 站独立技术博客 RSS/Atom"]
    XBOT["Grok Bot (X 公开读取)"]
    MOB["Mobbin (App 截图/视频)"]
  end

  subgraph Runner["执行侧 (历史云端箱 / 本地开发)"]
    COL["collectors/collect.py<br/>产出 items-public-DATE.json"]
    DES["src/design/build.py<br/>Web4 + App4 生成与 390/360 检查"]
    DIG["src/digests/build_daily.py<br/>每日换风格出页 + chk.py"]
    SCR["src/digests/lib/score.py<br/>确定性打分与文案选稿"]
  end

  subgraph VPS["VPS (/srv/daily)"]
    INBOX["inbox/x/ & inbox/public/"]
    STAGE["stage/ + bin/push.sh<br/>(deploy key 推送)"]
    SYNC["bin/sync.sh + site/ 镜像"]
    NGINX["nginx 门户<br/>/go/x/ & /go/design/<br/>注入 pwa-nav.js / read-beacon.js"]
    API["daily-api (:9090)"]
    DB["data/prefs.db (SQLite WAL)"]
  end

  subgraph GH["GitHub (gh-pages)"]
    PAGES["DATE.html / design/DATE.html / hub/index.html"]
  end

  User["用户浏览 / 评分 / 收藏"]

  GHSRC --> COL
  BLOG --> COL
  XBOT -->|"约 10:30 投递"| INBOX
  MOB --> DES
  COL -->|"SSH + api.env (weight_factor=0)"| API
  COL --> DIG
  INBOX --> DIG
  INBOX --> SCR
  DB -->|"钥匙 factor & 偏好画像"| COL
  DB -->|"钥匙 factor"| SCR
  DES -->|"SFTP 暂存"| STAGE
  DIG -->|"SFTP 暂存"| STAGE
  STAGE -->|"push.sh"| PAGES
  PAGES -->|"每 30m / 手动 sync.sh"| SYNC
  SYNC --> NGINX
  NGINX --> User
  User -->|"POST /api/signal (news-signal.js)"| API
  API --> DB
```

### 1. 每日流水线时间表（`Asia/Shanghai`）

| 时间 | 环节 | 执行方 | 产出 / 动作 |
|---|---|---|---|
| 08:30 | 账号信号同步 | VPS cron | `/srv/daily/bin/connectors/run-all.sh`（当前仅启用 GitHub 公开数据） |
| 08:50 | 偏好模型派生 | VPS cron | `prefs.py derive`，从 `signals` 重算记忆与钥匙权重 |
| 09:30 | 设计灵感页 | 执行侧 cron | 选材（Web 4 + App 4）→ `build.py` → 390/360 检查 → 推 `gh-pages` + `sync.sh` |
| 10:20 | 公开源抓取 | 执行侧 cron | 运行 `collectors/run.sh`，产出 `items-public-DATE.json` 并写入 VPS 候选库 |
| ~10:16（仅周六） | 副业素材 | Grok Bot | 投递 `items-sidehustle-DATE.json` 到 VPS `/srv/daily/inbox/x/` |
| ~10:30 | X 素材到达 | Grok Bot | 覆盖前一日 12:00 至当日 10:30，投递 `items-DATE.json` 到 VPS `/srv/daily/inbox/x/` |
| 素材齐后 | 出叼报资讯页 | 执行侧 | 确定当日风格与版式 → `build_daily.py` + `chk.py` → `push.sh` + `hub_entry.sh` + `sync.sh` |
| 12:00（原 11:30 触发） | 统一用户推送 | 执行侧 cron（**当前暂停**） | `score.py` 打分选稿，发两条独立消息：先「叼报」，再「设计灵感」 |

> 注：每日 12:38 午间汇总已被永久停用，不再重建或产出 `items-DATE-noon.json`。

### 2. 四大核心模块机制

#### （1）内容采集机制
- **公开源（[src/daily-portal/collectors/collect.py](src/daily-portal/collectors/collect.py)）**：
  - 当前 `SOURCES` 实际启用 **`github`**（GitHub Trending 日榜 + Search 新建高星仓）与 **`blog`**（[feeds-blog.json](src/daily-portal/collectors/feeds-blog.json) 共 **93 站**独立技术博客白名单，支持 RSS 与 Atom）；**`linuxdo`** 代码保留但因 Cloudflare 403 在 `collect.py` 中优雅跳过。
  - 历史上存在过的 `hf`、`hn`、`dcr`、`reddit` 已在 2026-11-22 的源精简（commit `6d2c082`）中从 `collect.py` 移除（仅作为参考提示：`src/daily-portal/collectors/README.md` 表格尚保留旧说明，实际运行以 `collect.py` 和 `src/daily-portal/etc/sources.yaml` 为准）。
  - **博客深度粗筛**：近 180 天文章计算 `think_score`（篇幅、第一人称、取舍/反思词加分，纯教程/清单缺反思扣分）并乘画像系数得 `blog_rank`，跨天 URL 去重，每站每日 ≤1 篇、总挑选 ≤2 篇。
  - **写回 VPS**：通过 SSH 在 VPS 本机读取 `/etc/daily/api.env` 调 `POST /api/signals/batch` 入候选库（`weight_factor=0`，仅建全文索引而不污染偏好分）。
- **X 与副业素材**：由 Grok Bot 通过公开 X 接口采集并投递到 VPS `/srv/daily/inbox/x/`，不依赖本机持有 X API 密钥。

#### （2）偏好学习与确定性打分（[src/daily-portal/bin/prefs.py](src/daily-portal/bin/prefs.py)、[src/digests/lib/score.py](src/digests/lib/score.py)）
- **状态库**：唯一状态数据库为 VPS `/srv/daily/data/prefs.db`（SQLite WAL，schema v5），包含只追加的 `signals` 表（trigger 禁止 UPDATE）、`memories`、`items`、`key_overrides` 及 FTS5 全文表。
- **钥匙级加减权**：粒度为 `repo:`、`x:@`、`sub:`、`feed:`、`site:`、`kw:`（而非宽泛话题）。少推 `-25%/次`、多推 `+8%/次`、30 天半衰期、地板 `0.4`、多推帽 `+30%`；`dismiss`（收起）不计负反馈，仅 `dislike` / `unfav` / 低星降权；`manual` 记忆具有最高优先级。
- **打分与硬规则（[src/digests/lib/pick-rules.md](src/digests/lib/pick-rules.md)）**：
  - `score.py` 底分由「信息差 0.35 + 干货 0.30 + 相关 0.20 + 热度 0.15」经新鲜度衰减后再乘钥匙 factor 得出。
  - 事件去重 + `TOPIC_CAP=2` + 类目封顶；**硬黑名单**整类排除 ACG/动画/二次元、安卓去广告、Rust、族谱及无干货 AI 凑数文。
  - 精选总数 10–15 条（不够不硬凑），消息一末尾固定单列 **「📝 今日博客」**（1–3 条，按 `blog_rank` 取，无明显违规不得人工剔除）。

#### （3）双页面构建与视觉约束
- **叼报资讯页（[src/digests/build_daily.py](src/digests/build_daily.py)）**：
  - 每天更换整体视觉与信息组织（从 8 种版式原型池轮换，近 7 天不重复；`style / motion / ui / ux / card` 五维与前一天有差异，骨架 6 维与前 3 天至少 4 维不同）。
  - 现读内联最新 [src/daily-portal/web/news-signal.js](src/daily-portal/web/news-signal.js)（扁平 2D SVG 评分按钮），每条容器拥有不可变的 `data-sig-id`；博客条目带显式「博客」标识，社区条目带中文简介 `summary_zh`。
  - 使用 [src/digests/chk.py](src/digests/chk.py)（Playwright）在 `390×844` 与 `360×740` 下截图验无横向溢出。
- **设计灵感页（[src/design/build.py](src/design/build.py)）**：
  - 每日固定 **8 条（Web 4 + App 4）**，焦点满足 `交互 ≥ 4`、`界面 ≥ 3`（兼具最多 1 条），且至少 1 条为卡片风。
  - Web 复刻可交互 live demo（`data-replay` + `knobs` + 可折叠代码）；App 使用 Mobbin 原图/原视频（内嵌 data URI，不重绘），每日从 10 个模式词中轮换现搜 2 个、至多入选 1 条，其余从 `library.json` 池中选取。
  - 通过 [src/design/tools/stage.py](src/design/tools/stage.py) 支持断点续跑，[src/design/tools/check.py](src/design/tools/check.py) 检查手机端布局。

#### （4）发布、门户注入与交互回流
- **Server-push 发布方式**（自 2026-11-12 起）：执行侧将生成的 HTML 通过 SFTP 传至 VPS `/srv/daily/stage/gh-pages/`（或 `stage/main/`），再 SSH 触发 `/srv/daily/bin/push.sh`，由 VPS 使用 repo-only deploy key 推至 GitHub。
- **Hub 更新与门户同步**：运行 [scripts/hub_entry.sh](scripts/hub_entry.sh) 检查是否需要更新 `hub/index.html`；随后在 VPS 上运行 `sync.sh` 拉取 `gh-pages` 镜像到 `/srv/daily/site/` 并重建门户索引。
- **Nginx 与 PWA 增强（[docs/nginx-standalone.example.conf](docs/nginx-standalone.example.conf)）**：`/go/x/DATE` 记已读并 302 跳 `/x/DATE.html`，`/go/design/DATE` 302 跳 `/design/DATE.html`；nginx 向镜像页面注入 `read-beacon.js` 与 `pwa-nav.js`（仅 standalone 模式生效的深色悬浮返回按钮与状态栏遮罩）。用户互动通过 `news-signal.js` POST 至 `https://daily.jidadiao.fun/api/signal` 写回 `prefs.db`（服务端会拦截 headless/curl/python UA 返回 403）。

---

## 三、目录结构与环境路径对照

### 仓库 `main` 分支核心目录

| 仓库路径 | 历史箱子路径 | VPS 路径 | 职责说明 |
|---|---|---|---|
| `AGENTS.md` | — | `/srv/daily/repo/AGENTS.md` | 每日操作总入口与硬规则 |
| `src/digests/` | `/workspace/digests/` | `/srv/daily/repo/src/digests/` | 叼报打分（`lib/score.py`）、出页（`build_daily.py`）、手机校验（`chk.py`） |
| `digests/` | — | — | `src/digests/lib` 与 `news_signal.py` 的兼容镜像入口 |
| `src/daily-portal/` | `/workspace/daily-portal/` | `/srv/daily/bin/`、`etc/` | 公开源抓取（`collectors/`）、偏好系统（`prefs.py`、`learning.py`、`api.py`）、门户前端与同步脚本 |
| `portal/` | — | — | 门户/偏好库早期快照（**以 `src/daily-portal/` 为准**） |
| `src/design/` | `/workspace/inspo/web/design/` | `/srv/daily/repo/src/design/` | 设计灵感页模板、阶段状态机（`tools/stage.py`）、截图与排版检查 |
| `scripts/`、`tests/` | `/workspace/digests/hub_entry.sh` | — | Hub 入口更新脚本及单测 |
| `portal/tests/` | — | — | 偏好学习单元测试（`test_learning.py`） |
| `local-data/`（本地忽略） | — | `/srv/daily/{data,etc,bin,inbox}` | **仅存在于本地开发目录**（见下方「本地开发状态」），通过 `.git/info/exclude` 隔离 |

---

## 四、项目当前状态（截至 2026-12-09）

### 1. 线上与各端运行现状

| 模块 / 位置 | 当前状态 | 具体情况 |
|---|---|---|
| **GitHub `main` 代码仓库** | ✅ 正常 | 最新 commit `143854f`（2026-11-25，`design: web-pool 记入 2026-11-25 八条`） |
| **VPS `/srv/daily`（门户、API、偏好库）** | ✅ 正常 | `repo/` 与 `main` `143854f` 一致；`prefs.db`、`daily-api.service`、门户 nginx 与 `gh-ratings.json` 持续运转 |
| **Grok Bot（X 与副业素材）** | ✅ 正常 | 每日约 10:30 仍正常向 VPS `/srv/daily/inbox/x/` 投递 `items-YYYY-MM-DD.json`（12 月 8 日及 12 月 5 日副业文件均已到达） |
| **云端助手箱晨间流水线（09:30 / 10:20）** | ⚠️ 停摆中（自 12 月 4 日起） | 云端箱 `/workspace` 与 `/tmp/xdd-main` 在 **12 月 3 日 VM 替换时被清空**，导致 12 月 4–8 日 09:30 设计页与 10:20 公开源抓取均无法找到代码而无产出（非源站故障） |
| **12:00 用户推送（11:30 cron）** | ⏸️ 已暂停 | 按 2026-11-28 指令设 `enabled: false`，配置保留未删除 |
| **12:38 午间汇总** | 🛑 已永久停用 | 按规则不再重建或产出 `items-DATE-noon.json` |
| **公开源 `linuxdo`** | ⏸️ 暂停（优雅跳过） | Cloudflare 403 拦截，采集器自动标 `skipped`；`hf`/`hn`/`dcr`/`reddit` 已移除 |

**历史待确认事项**：云端箱方面此前等待确认两项恢复策略——从 VPS `/srv/daily/repo` 恢复 `/workspace`，以及将晨间 cron 的自愈步骤由「先克隆 GitHub」改为「先从 VPS 副本恢复」。随着后续转为本地核心代码开发，需进一步明确云端执行侧与本地开发的职责边界。

### 2. 本地开发目录现状（当前工作区）

本项目已克隆至本地进行核心代码开发与调试，**数据库与密钥不迁移到本地**：

- **代码基线**：本地处于 `main` 最新提交 `143854f`（当前已在此基础上切出文档分支），工作区无无关改动。
- **非数据库参考数据（已放 `local-data/` 且被 `.git/info/exclude` 忽略，不含任何 `*.db` 与密钥）**：
  - `local-data/vps-data/`：`library.json`、`feedback.json`、`gh-ratings.json`、`design-tokens.json`、`PREFS_API.md`、`README.md`（已跳过 `prefs.db`）
  - `local-data/vps-etc/sources.yaml`：已 `diff -u` 验证与仓库 [src/daily-portal/etc/sources.yaml](src/daily-portal/etc/sources.yaml) 完全一致
  - `local-data/vps-bin/`：VPS 侧 `push.sh` 与 `connectors/` 参考脚本
  - `local-data/vps-inbox-samples/`：样例输入（`items-public-2026-12-03.json`、`items-2026-12-08.json`、`items-sidehustle-2026-12-05.json`）
  - `local-data/box-goal/` & `local-data/box-custom-connectors/`：cron 定义、`GOAL.md`、Logo 套件及 `mobbin_search.py`
- **本地环境检查（2026-12-09 实测）**：
  - 已就绪：`Python 3.12.2`、`PyYAML`、`playwright`、`ffmpeg`、`git`、`curl`、`rsync`
  - 可选缺失：`paramiko`（仅当需要从本机通过 SSH 读写 VPS 时才需安装；纯本地改核心代码与跑单测不阻塞）
- **基线测试结果**：
  - `python3 tests/test_update_hub_entry.py`：**7/7 通过**（注：该脚本在顶层调用 `sys.exit(0)`，请直接运行脚本而非 `unittest discover`）
  - `python3 -m unittest discover -s portal/tests -v`：运行 13 项，**12 项通过**，1 项因本地故意不放置 `prefs.db` 按预期跳过（`VpsDbSmoke: skipped 'no vps db copy'`）

---

## 五、本地开发与安全红线

1. **只改核心代码，不碰数据与凭据**：`.env`、`*.db`、`*.sqlite*`、SSH 私钥、`/etc/daily/*.env` 严禁进入 Git 仓库或提交记录。
2. **分支开发规范**：新功能与重构从 `main` 切功能分支开发，不直接在 `main` 或 `master` 上零散改动。
3. **禁止在本机运行 VPS 专用 `sync.sh`**：本机没有 `/srv/daily/site`，直接执行会报 `FAIL: no site dir`；门户同步必须在 VPS 远端执行。
4. **内容与发布红线**：不 force push；不修改已上线 `gh-pages` 页面的 `data-sig-id` 或覆盖用户已打分条目；缺少某个来源时如实注明缺失，绝不补抓假数据或绕过 Cloudflare 登录硬闯。
