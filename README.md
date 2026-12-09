# x-daily-digest（DiaoDaily「叼报」v2.0）

DiaoDaily「叼报」v2.0 是一个**「后台静默囤料 + 抖音式全屏信息流 + 每周主题皮肤」**的个人技术信息与设计灵感系统：

- **资讯与每日 1 篇博客**：后台并发抓取 GitHub、HN（Top + Show HN）、官方一手 AI/工程源、93 站独立博客（相关性门控 + 严格精选 **1 篇**），结合 Grok Bot X 素材与 Muse 语义精排写入持久内容池；**彻底移除周六副业精选**。
- **「设计灵感 2.0」**：每日固定 **10 条**，涵盖 `Web` / `macOS` 可交互 Live Demo 与 `App` Mobbin 原图/原视频，不限各品类配额，优先个人 Mobbin Collections 与多源设计站（30 天冷却）。
- **零打卡抖音式刷屏 & 每周皮肤**：取消日历三环打卡与每日强制推送；用户随时打开 `https://daily.jidadiao.fun` 全屏竖滑刷屏，点 👍/👎（带一键快捷原因 Chips）与隐式停留秒级闭环越刷越准；稳定主骨架上**每周一由 Muse 更新一套主题皮肤包**。

- `main` / 功能分支：源码、规则、协同协议与单测。
- `gh-pages`：线上静态归档产物（`DATE.html`、`design/`、`hub/`）。**严禁修改已上线页面的 `data-sig-id`，也严禁 force push。**

接手或协同请先读 **[AGENTS.md](AGENTS.md)** 与 **[docs/muse-protocol.md](docs/muse-protocol.md)**。

## 核心文档索引

1. 每日与每周节奏：[docs/schedule.md](docs/schedule.md)、[docs/flow.md](docs/flow.md)
2. Muse & Grok 协同协议（LLM Token 统一归 Muse）：[docs/muse-protocol.md](docs/muse-protocol.md)
3. 素材与内容池格式：[docs/io-schema.md](docs/io-schema.md)、[docs/x-collect.md](docs/x-collect.md)
4. 设计灵感 2.0 规范：[docs/design-inspiration.md](docs/design-inspiration.md)、[src/design/HOWTO.md](src/design/HOWTO.md)
5. 偏好学习 v2 与 Schema v6：[docs/prefs.md](docs/prefs.md)、[docs/history-rules.md](docs/history-rules.md)
6. 故障排查与发布：[docs/troubleshooting.md](docs/troubleshooting.md)、[docs/publish-verify.md](docs/publish-verify.md)

## 目录结构（唯一真源）

| 路径 | 作用 |
|---|---|
| `AGENTS.md` | 运行总手册与红线 |
| `docs/` | 协同协议、流程图、schema、设计/偏好/故障文档 |
| `src/common/` | 公共路径解析与 Chrome 探测（`paths.py`） |
| `src/daily-portal/` | 信息流引擎（`feed_ranker.py`）、偏好库（`prefs.py` / `learning.py`）、API（`api.py`）、抖音式前端（`web/feed.html` / `web/themes/` / `web/news-signal.js`）、并发采集器（`collectors/collect.py`） |
| `src/digests/` | 无 LLM 确定性打分与 Muse 结果融合（`lib/score.py`）、规则与摘要 |
| `src/design/` | 设计灵感 2.0 多源池（`sources.yaml`、`tools/fetch_pool.py`）、构建器（`build.py`）、模板与统一反馈脚本（`design-feedback.js`） |
| `scripts/` | 本地一键预览（`preview_feed.py`）与 Hub 入口更新（`hub_entry.sh`） |
| `tests/` | 全套单元测试与移动端集成测试 |

## 本地一键预览 & 测试

```bash
# 运行全部单元测试
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 tests/test_update_hub_entry.py

# 启动本地零配置抖音式信息流预览（使用临时 SQLite，绝不碰生产库）
python3 scripts/preview_feed.py --port 8787
```

## 安全

严禁将密钥、令牌、密码、私钥、`*.db` 或带凭据的文件提交进仓库。需要凭据的地方只写环境变量名，配置方法见 `.env.example` 和 [docs/environment.md](docs/environment.md)。
