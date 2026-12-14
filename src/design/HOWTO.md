> **硬规则 v5（2026-12-12 起生效；`< 2026-12-12` 沿用旧规则）**
> 1. 每期固定 **10 条**，`Web` / `macOS` / `App` 配额自由，**至少覆盖 5 个不同 `category`**（8 大类：`motion` / `interaction` / `card` / `color_surface` / `typography` / `layout` / `navigation` / `component`），单 `category ≤ 3` 条（见 `sources.yaml` & `tools/fetch_pool.py`）。
> 2. 每条写 `focus`：`交互` / `界面` / `兼具`（兼具 ≤ 2 条），**交互 ≥ 4、界面 ≥ 3**。
> 3. 每天至少 6 条 `hybrid`（原图对照与复刻）或 `demo`（复刻、色板或字阶）。App 保留原图原视频。Web/macOS 的复杂 WebGL、3D 或重视频可用 `media`。
> 4. 有 `demo_html` 就附独立 `<style>`、实际联动的 `knobs` 和可运行的 `<!--code-->`。HTML ≥ 320 字符，关键代码至少 4 行不同的有效代码且合计 ≥ 40 字符。
> 5. 构建、验真并严格入库后执行 P2 补标。参见[选题规范](../../docs/design-inspiration.md)和[双模型协议](../../docs/dual-llm-protocol.md)。

## 每日流程

以下命令在 `src/design/` 运行。先用 `python3 tools/stage.py DATE next` 查看阶段，完成后用 `python3 tools/stage.py DATE done 阶段 备注` 记录进度。

| 阶段 | 操作与检查 |
| --- | --- |
| pick | `python3 tools/fetch_pool.py --date DATE --prefs-db "$PREFS_DB"`。按 `source_quotas` 核对近 7 天余量和日上限。保留近 21 天未出场的 3 个探索位，每组 ≤ 3 条。 |
| assets | `directory` 必须进入具体组件或作品子页。记录子页 URL，按下文截取局部证据。入口、筛选列表或登录页只能用来找作品。取样失败换备选并复核配额。 |
| webdemo | P0 必跑 `prompts/grok-blueprint.md`，提交 `spec` 再编码。按 `craft-demo.md` 制作，验真后按 `visual-critic.md` 评审，修订稿必须复验。 |
| build | 按下文补齐每条的分析字段，运行 `python3 build.py DATE --export-feed /tmp/design-feed.json --check`。 |
| check | 检查 390 和 360 像素视口、回放、参数联动和所有替代轨道。核对验真分数与硬缺陷。 |
| publish | 在导出的 JSON 顶层填 `"strict_design": true`，提交 `POST /api/feed/ingest`。检查 `filtered`、`reasons` 和 `warnings`，拒收项修复后用同一 ID 重试。 |
| deliver | 执行 P2 补标。用 `prompts/enrich-review.md` 每批复核 5–10 条，按实际 `element_id` 向 `POST /api/design/elements/enrich` 提交迁移建议、检索问句和 1–4 个 `atoms`。记录待返工与降级补审项，后台静默完成。 |

Grok 蓝图、批审和视觉评审每次等待 **180s**，生成 **210s**。熔断或超时要上报，Muse 仍须按蓝图模板完成取样分析与验真，记录 `needs_grok_backfill`。有对照图时也允许已验真的单模型复刻（`hard_pass=true` 且最终分 ≥ 75）默认展示 `demo`。双模型验真线为 78。

## 局部取样和对比

```bash
python3 tools/inspect_site.py "$DETAIL_URL" "src/$KEY" --selector "$CSS" --record-sec 4
python3 tools/render_diff.py --demo-html "src/$KEY/cand.html" --out-dir "src/$KEY/diff" \
  --ref "src/$KEY/crop.png" --tokens "src/$KEY/tokens.json" --knobs "src/$KEY/knobs.json"
```

仅当本次 `tokens.json` 写明 `capture_scope="component"` 和有效的 `files.crop` 时使用 `crop.png`。选择器缺失或定位失败时会告警并标记 `viewport`。优先重采，确实只能用整屏时改为 `--ref "src/$KEY/shot.png" --ref-scope viewport`。比较单个组件时用 `.demo` 作为真实外框，按取样宽度呈现。检查 `metrics.json` 的 `hard_pass` 和 `hard_failures`。附图不能覆盖硬缺陷。

## 目录
```
design/
  template.html        外壳：灰阶极简、sticky 目录、重播/进视口播放、反馈脚本（可选 data-layout）
  build.py             python3 build.py <date> → <date>.html
  layouts.md           可选多版式工具箱（非每日硬规则；界面大改归叼报）
  blocks/NN-<key>.html 每个设计一块（按文件名排序）
  thumbs/<key>.webp    小尺寸对照图（≤360px 宽，几 KB）
  src/<key>/           抓取的 index.html / all.css / shot.png（原始资料，不发布）
  design-feedback.js   自动反馈脚本（和页面一起放在 gh-pages 的 design/ 下）
```
每天开始前，把昨天的 blocks 移到 `blocks/_archive/<date>/`，或直接删除。

## block 文件格式
```html
<!--meta {"key":"dub","name":"Dub · 确认按钮","kind":"Web","category":"interaction","presentation":"hybrid","focus":"交互","how":"按住按钮观察边缘的内缩反馈","fresh":"边框先于文字回弹以突出确认状态","elements":["dub-press"],"url":"https://dub.co","thumb":"thumbs/dub.webp","tags":["press"],"why":"比较边缘和文字恢复的时间差。","params":["圆角 12px（实测）","过渡 220ms（实测）"],"design_principle":"短暂内缩使确认状态在手指遮挡下仍可见","adapt_notes":"根据按钮尺寸缩小或放大位移"}-->
<!--demo--> 完整组件 HTML 与独立 style，可按需附 script <!--/demo-->
<!--code--> 完整的多行复用片段 <!--/code-->
```
- 每条都写至少两项实质 `params`，注明实测或估算，填实 `design_principle` 和 `adapt_notes`。交互类同时写 `how` 和 `fresh`，分析字段各至少 8 个文字或数字。
- `color_surface` 必填 `palette` ≥ 3 色，如 `["#141416","#f5f5f7",{"hex":"#4270cc","role":"accent"}]`。`typography` 必填 `type_scale` ≥ 2 阶，如 `[{"size":"24px","weight":600},{"size":"16px","weight":400}]`。只填本条真实取样的数值。
- 需要「重播」时，给 demo 根元素加 `data-replay`，动画写在 `.play` 下，并放一个 `<button class="replay">`。外壳会在 demo 进入视口时自动加 `.play`，点按钮会重新触发；JS 动画监听 `replay` 事件。
- build 会自动给每块加上 `data-site` / `data-url` 和空的 `.df-stars` / `.df-fav`，不要手写。

## Web 和 macOS 每条聚焦一个元素

1. 读取子页证据包中的 `tokens.json` 和 `dom_excerpt.html`，按实际取样范围拆解。若站点属于目录，构建和入库都会检查最终 URL。
2. 对照 `crop.png` 标识形态、状态与可复制的参数，缺失项标为估算。
3. 找值得学的地方
   - 搜 `@keyframes`、`cubic-bezier`、`animation:`、`animation-timeline`、`clip-path`、`mask-image`、`backdrop-filter`、`box-shadow`、主色，以及 `.is-selected` 这类状态类。
   - CSS 文件很大且只有一行时，用 python 的 `re` 搜，比 grep 快。
4. 复刻：色值、时长、缓动尽量照抄源码，并在 params 里注明出处；自己加的效果（比如数字滚动）要明确写成「demo 增强」。
5. 版权：不用对方的 logo 和图标文件，用文字或 CSS 图形占位；原站链接只作次要小链接。

## App（Mobbin）
1. 用 `user-Mobbin` 连接器的 `search_screens` 或 `search_flows`（platform=ios），每次查询只描述一个界面。例：`"bottom sheet modal with grabber and action buttons"`、`"onboarding screen with page indicator dots and continue button"`、`"segmented control tab switcher"`。task_intent 和 output_destination=code 在同一任务里要保持一致。
2. 一定要看返回的图片再选（只看元数据不算数），挑和用户口味相符的：灰阶、圆角、克制。记下 `mobbin_url` 和 `app_name`。
3. 使用具体详情页的原图或原视频，首屏为 `media`，不伪造交互。外置视频使用 `.mp4`，附封面。
4. 预览图可以缩到约 180px 宽做对照图；需要高清图时从 `image_url` 下载（30 天后过期）。链接用 `mobbin_url`。
5. meta 里写 `"kind":"App"`，`params` 至少列出两项尺寸或色值并注明按截图估计。

## 手机优先检查清单
- 390px 宽下 `document.documentElement.scrollWidth == 390`，没有元素超出视口（跑马灯、轨道类容器除外）。
- 点击区不小于 36–44px；正文 ≥15px，demo 内小字 ≥11px。
- hover 效果都要有点击或自动播放的替代，滑动手势用 pointer 事件，并设置 `touch-action`。
- `prefers-reduced-motion`：外壳已全局把动画缩到 0.01ms；JS 动画需要自己判断 `matchMedia`。
- 页面里不能出现 `&amp;`、`&lt;` 等 HTML 实体（build.py 会检查），因为 GitHub 连接器会把它们还原。

## 自查（playwright + 系统 Chrome）
一键：`python3 build.py <date> --check`（或 `timeout -k 5 120 python3 tools/check.py <date>.html`），检查 390/360 不横向溢出、无 pageerror、视频属性，长图在 /tmp/design-check-<w>.png。
`pip install --break-system-packages playwright`，然后：
```python
b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
pg = await b.new_page(viewport={'width':390,'height':844}, has_touch=True)
```
- 先滚到底触发所有进视口动画，再截 `full_page` 长图，桌面 1440 宽再截一张。
- 截动画帧：点重播后，用 `el.getAnimations().forEach(a=>{a.pause();a.currentTime=T})` 定格在 150、400、700ms 各截一张，比 sleep 准。headless 的 `--screenshot` 会停在动画中途，不要用它判断动画。
- 交互检查：用 tap 走一遍每个可交互复刻的流程，同时收集 `pageerror`。
- 坑：`background-clip:text` 要直接放在被 clip-path 动画的元素上，放在父元素上擦除不会生效。

## 发布
1. 用 `user-GitHub-xai` 的 `get_file_contents`（ref=gh-pages）拿 sha，再用 `create_or_update_file`，`content` 写成 `"$file:/abs/path/<date>.html"`。
2. 等约 1 分钟，用 `curl https://jidadiao.github.io/x-daily-digest/design/<date>.html?t=$RANDOM | cmp - <date>.html` 确认和本地一致。
3. 新增的站同步写进 `/workspace/inspo/recommended.md`，避免以后重复推荐。


## ★ 今日拼接 + Web demo 增强（用户 2026-11-01 确认，2026-11-02 起）

借鉴 design.lthero.com / Folio 向，**不要照搬品牌**。

### 1) 今日拼接
每期顶部一块「当日设计立场 + 收藏/自创元素的拼接展示」，不是堆卡片。
- 写 `blocks/_collage.json`（示例见 `blocks/_collage.example.json`）。字段：`stance`（一句话立场）、`why`、`bg`/`fg`、`bits[]`（title/source/kind=favorite|own/rotate/note）、`tags`、`note`。
- 元素优先来自 `design-tokens.json` 里 status=favorite；自创 ≤2。视觉上拼在一起（旋转、重叠感），别排成列表。
- 仍可参考叼报版式原型 v2 的气质（有立场、不堆砌）。**版式/信息架构每天换**：见下方「★ 版式/信息架构每天换」与 `layouts.md`（2026-11-04 起硬规则）。

### 2) Web demo：可重播 / 可调参 / 可复制
- **重播**：demo 根加 `data-replay`，动画挂在 `.play`；放 `<button class="replay">`（已有外壳逻辑）。
- **可调参**：在 meta 写 `knobs` 数组，例如：
  `"knobs":[{"var":"--dur","label":"时长 ms","type":"range","min":200,"max":900,"step":50,"value":420,"unit":"ms"},{"var":"--accent","label":"强调色","type":"color","value":"#0b7ed0"}]`
  外壳会把值写到 `.demo` 的 CSS 变量并派发 `knob` 事件；demo 内用 `var(--dur)` 等读取。
- **可复制给 AI**：含复刻的 Web/macOS block 必须有 `<!--code-->...<!--/code-->` 最小可运行片段。外壳提供「复制代码」「复制给 AI」按钮（后者会加一句提示前缀）。
- **手机默认折叠（用户 2026-11-02）**：怎么操作/为什么新鲜、关键参数、可调参数、关键代码一律 `<details>` **不要**加 `open`；卡片主信息顺序：标题 → demo → 简介/tags → 缩略图+链接 → 打分收藏，折叠块放后面。

App 仍用 Mobbin 原图/原视频，不复刻，不要求 knobs/code。

## ★ 设计页 vs 叼报（用户 2026-11-03 更正）

- **设计灵感页**：每天根据反馈优化**选题/内容与拼接**；界面壳**不必**每天换。`layouts.md` 多版式仅可选。
- **叼报资讯页**：才是每天用收藏元素拼出不同整体风格 / 动画 / UI / UX / 卡片图表的地方（见 `/workspace/digests/web/DAILY.md` 版式原型 v2）。
- 仍可参考叼报气质做「今日拼接」，但不强制设计页 layout 轮换或五维换档。


## ★ 每期必带好看的卡片（用户 2026-11-02）
不要只推动画/交互。每期 10 条里至少 1 条以**卡片、图标、标签的样式和长相**为主（界面类）：圆角、描边、阴影层级、材质、印章/贴纸/盒卡等。Lthero 专场优先推视觉向（steam-case、repo-tab、polaroid、stamp、tape、sticker）；普通池和 App 也要刻意挑好看的卡面。在选题记录中注明本期卡片条。
