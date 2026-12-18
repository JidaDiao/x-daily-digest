> **v5.2 早晚批构建规范（2026-12-19 起，旧日期沿用原规则）**
> 1. 早晚各 5–8 条，目标各 7 条。每批 App 1–3、macOS 1–3、Web 1–4。标准早批按 2 / 2 / 3 配置，晚批参照早批实际用量，全天目标 4 / 3 / 7。每批至少 4 类、单类 ≤2，全天至少 5 类、单类 ≤3。
> 2. 每批交互 ≥3、界面 ≥3、兼具 ≤2，兼具同时计入前两项。5 条短批改为交互和界面各 ≥2、Web ≤3、macOS 目标 1。无批次构建要求 App ≥3、macOS ≥2、Web ≤8、交互 ≥4、界面 ≥3、兼具 ≤2。
> 3. 选题每批至少 3 条 `hybrid`（原图对照与复刻）或 `demo`（复刻、色板或字阶），全天至少 6 条。App 保留原图原视频。Web/macOS 的复杂原生界面、拟物图标、WebGL、3D 或重视频可用 `media`。
> 4. 有 `demo_html` 就附独立 `<style>`、实际联动的 `knobs` 和可运行的 `<!--code-->`。HTML ≥ 320 字符，关键代码至少 4 行不同的有效代码且合计 ≥ 40 字符。
> 5. 构建、验真并严格入库后执行 P2 补标。参见[选题规范](../../docs/design-inspiration.md)和[双模型协议](../../docs/dual-llm-protocol.md)。

## 每批流程

以下命令在 `src/design/` 运行。先按上海日期和批次选择工作目录。晚批设置 `BATCH=pm`，保留早批目录。每次恢复从当前批次的 `state.json` 读取阶段。

```bash
DATE=$(TZ=Asia/Shanghai date +%F)
BATCH=am
DIR="stage/$DATE-$BATCH"
mkdir -p "$DIR/blocks"
python3 tools/stage.py "$DATE" --batch "$BATCH" next
```

完成每个阶段后用 `python3 tools/stage.py "$DATE" --batch "$BATCH" done 阶段 备注` 记录进度。

| 阶段 | 操作与检查 |
| --- | --- |
| pick | `python3 tools/fetch_pool.py --date "$DATE" --batch "$BATCH" --target 7 --prefs-db "$PREFS_DB"`。核对 `source_quotas`、`kind_quota` 和 `warnings`，每批留 2 个近 21 天未出现的探索位，每组 ≤3 条。晚批按 `today_kind_counts`、`today_category_counts`、`today_subtopic_counts` 补位。 |
| assets | `directory` 必须进入具体组件或作品子页。记录子页 URL，按下文截取局部证据。入口、筛选列表或登录页只能用来找作品。取样失败换备选并复核配额。 |
| webdemo | P0 必跑 `prompts/grok-blueprint.md`，提交 `spec` 再编码。按 `craft-demo.md` 制作，验真后按 `visual-critic.md` 评审，修订稿必须复验。 |
| build | 按下文补齐每条的分析字段，运行 `python3 build.py "$DATE" --batch "$BATCH" --blocks "$DIR/blocks" --export-feed "$DIR/feed.json" --check`。 |
| check | 检查 390 和 360 像素视口、回放、参数联动和所有替代轨道。核对验真分数与硬缺陷。 |
| publish | 在导出的 JSON 顶层填 `"strict_design": true`，提交 `POST /api/feed/ingest`。检查 `filtered`、`reasons` 和 `warnings`，拒收项修复后用同一 ID 重试。 |
| deliver | 执行 P2 补标。用 `prompts/enrich-review.md` 每批复核 5–10 条，按实际 `element_id` 向 `POST /api/design/elements/enrich` 提交迁移建议、检索问句和 1–4 个 `atoms`。记录待返工与降级补审项，后台静默完成。 |

Grok 每日默认预算 40，最后 8 次留给 P0。按批次和阶段打包，分作品记录回执，每批最多 1 项双盲复刻。蓝图、批审和视觉评审每次等待 **180s**，生成 **210s**。熔断或超时要上报，Muse 仍须按蓝图模板完成取样分析与验真，记录 `needs_grok_backfill`。有对照图时也允许已验真的单模型复刻（`hard_pass=true` 且最终分 ≥ 75）默认展示 `demo`。双模型验真线为 78。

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
  build.py             python3 build.py <date> --batch am → <date>-am.html
  layouts.md           可选多版式工具箱（非每日硬规则；界面大改归叼报）
  stage/<date>-<batch>/  state.json、feed.json 和 blocks/NN-<key>.html（按文件名排序）
  thumbs/<key>.webp    小尺寸对照图（≤360px 宽，几 KB）
  src/<key>/           抓取的 index.html / all.css / shot.png（原始资料，不发布）
  design-feedback.js   兼容历史页面的反馈脚本
```
不同批次不得共用 blocks 目录。`design-history.json` 只替换同日同批，保留 120 批，记录 `kinds` 和 `subtopics`。过去 30 天和当日其他批次的独立站、工具站、具体作品、元素和 key 都不可重复。普通目录 7 天默认 3 条、高分上限 6 条，默认每日 1 条。Mobbin 7 天 ≤14、每日 ≤4、每批 ≤2。MacMenuBar、macOSicons 各 7 天 ≤4。

## block 文件格式
```html
<!--meta {"key":"dub","name":"Dub · 确认按钮","kind":"Web","category":"interaction","presentation":"hybrid","focus":"交互","how":"按住按钮观察边缘的内缩反馈","fresh":"边框先于文字回弹以突出确认状态","elements":["dub-press"],"url":"https://dub.co","thumb":"thumbs/dub.webp","tags":["press"],"why":"比较边缘和文字恢复的时间差。","params":["圆角 12px（实测）","过渡 220ms（实测）"],"design_principle":"短暂内缩使确认状态在手指遮挡下仍可见","adapt_notes":"根据按钮尺寸缩小或放大位移"}-->
<!--demo--> 完整组件 HTML 与独立 style，可按需附 script <!--/demo-->
<!--code--> 完整的多行复用片段 <!--/code-->
```
- 每条都写至少两项实质 `params`，注明实测或估算，填实 `design_principle` 和 `adapt_notes`。交互类同时写 `how` 和 `fresh`，分析字段各至少 8 个文字或数字。
- `interaction`、`motion` 或 `focus=交互` 必须有状态变化。含 `demo_html` 时缺少动效或交互特征会报 `static_interaction_demo`。录屏应覆盖触发和响应。
- `card` 和 `subtopic="iconography"` 展示单件造型与光影。每天至少一件图标或徽章，轮换卡片与配色。配色提供完整可迁移色板或真实用色卡片，纯色板可省略 `demo_html`，直接使用 `token` 舞台。
- `color_surface` 必填 `palette` ≥ 3 色，如 `["#141416","#f5f5f7",{"hex":"#4270cc","role":"accent"}]`。`typography` 必填 `type_scale` ≥ 2 阶，如 `[{"size":"24px","weight":600},{"size":"16px","weight":400}]`。只填本条真实取样的数值。
- 需要「重播」时，给 demo 根元素加 `data-replay`，动画写在 `.play` 下，并放一个 `<button class="replay">`。外壳会在 demo 进入视口时自动加 `.play`，点按钮会重新触发；JS 动画监听 `replay` 事件。
- build 会自动给每块加上 `data-site` / `data-url` 和空的 `.df-stars` / `.df-fav`，不要手写。

## Web 和 macOS 每条聚焦一个元素

macOS 先按 `sample_sources[].target_ui` 确认窗口、标题栏、菜单栏弹层、HUD 或桌面图标。若主体是官网营销 Hero 标题或标语，按 `marketing_hero_rejected` 退回重采。

1. 读取子页证据包中的 `tokens.json` 和 `dom_excerpt.html`，按实际取样范围拆解。若站点属于目录，构建和入库都会检查最终 URL。
2. 对照 `crop.png` 标识形态、状态与可复制的参数，缺失项标为估算。
3. 找值得学的地方
   - 搜 `@keyframes`、`cubic-bezier`、`animation:`、`animation-timeline`、`clip-path`、`mask-image`、`backdrop-filter`、`box-shadow`、主色，以及 `.is-selected` 这类状态类。
   - CSS 文件很大且只有一行时，用 python 的 `re` 搜，比 grep 快。
4. 复刻：色值、时长、缓动尽量照抄源码，并在 params 里注明出处；自己加的效果（比如数字滚动）要明确写成「demo 增强」。
5. 版权：不用对方的 logo 和图标文件，用文字或 CSS 图形占位；原站链接只作次要小链接。

## App（Mobbin 与 app_curated）
独立 iOS 应用与移动目录只取真实界面原图或手势录屏。使用 Mobbin 时，同批 `name` 以 ` · ` 分隔的首段必须是不同品牌。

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
- 页面里不能出现 `&amp;`、`&lt;` 等 HTML 实体（build.py 会检查），以保持旧渲染器兼容。

## 自查（playwright + 系统 Chrome）
一键：按上表执行带 `--check` 的构建命令（或 `python3 tools/check.py "$DATE-$BATCH.html"`），检查 390/360 不横向溢出、无 pageerror、视频属性，长图在 /tmp/design-check-<w>.png。
`pip install --break-system-packages playwright`，然后：
```python
b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
pg = await b.new_page(viewport={'width':390,'height':844}, has_touch=True)
```
- 先滚到底触发所有进视口动画，再截 `full_page` 长图，桌面 1440 宽再截一张。
- 截动画帧：点重播后，用 `el.getAnimations().forEach(a=>{a.pause();a.currentTime=T})` 定格在 150、400、700ms 各截一张，比 sleep 准。headless 的 `--screenshot` 会停在动画中途，不要用它判断动画。
- 交互检查：用 tap 走一遍每个可交互复刻的流程，同时收集 `pageerror`。
- 坑：`background-clip:text` 要直接放在被 clip-path 动画的元素上，放在父元素上擦除不会生效。

## 入库与重试

使用本批 `feed.json`，核对 `payload.batch` 与 `design:DATE:key` 后严格入库。重试沿用原 ID，按响应核对已插入、更新和拒收数量。默认生成的 HTML 只用于本地检查。停用 `gh-pages` 静态日报，禁止改动历史页面的 `data-sig-id`。

## 预览与复用

可在当前批次 blocks 目录下提供 `_collage.json`，展示收藏元素的组合，包含 `stance`、`why`、`bg`、`fg`、`bits[]`、`tags` 和 `note`。布局示例见 `layouts.md`。门户主骨架保持稳定，每周一更换一次主题。

### Web demo：可重播 / 可调参 / 可复制
- **重播**：demo 根加 `data-replay`，动画挂在 `.play`；放 `<button class="replay">`（已有外壳逻辑）。
- **可调参**：在 meta 写 `knobs` 数组，例如：
  `"knobs":[{"var":"--dur","label":"时长 ms","type":"range","min":200,"max":900,"step":50,"value":420,"unit":"ms"},{"var":"--accent","label":"强调色","type":"color","value":"#0b7ed0"}]`
  外壳会把值写到 `.demo` 的 CSS 变量并派发 `knob` 事件；demo 内用 `var(--dur)` 等读取。
- **可复制给 AI**：含复刻的 Web/macOS block 必须有 `<!--code-->...<!--/code-->` 最小可运行片段。外壳提供「复制代码」「复制给 AI」按钮（后者会加一句提示前缀）。
- **手机默认折叠（用户 2026-11-02）**：怎么操作/为什么新鲜、关键参数、可调参数、关键代码一律 `<details>` **不要**加 `open`；卡片主信息顺序：标题 → demo → 简介/tags → 缩略图+链接 → 打分收藏，折叠块放后面。

App 使用原图或原视频，不复刻，不要求 knobs/code。

## ★ 每期必带好看的卡片（用户 2026-11-02）
不要只推动画/交互。每天至少 1 条以**卡片、图标、标签的样式和长相**为主（界面类）：圆角、描边、阴影层级、材质、印章/贴纸/盒卡等。Lthero 专场优先推视觉向（steam-case、repo-tab、polaroid、stamp、tape、sticker）；普通池和 App 也要刻意挑好看的卡面。在选题记录中注明本期卡片条。
