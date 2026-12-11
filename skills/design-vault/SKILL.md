---
name: design-vault
description: >-
  Retrieve and thoughtfully adapt the user's personally curated UI, interaction,
  and motion design elements from the Design Vault MCP before building or refining
  frontend Web, macOS, or iOS interfaces, components, flows, or micro-interactions.
  Keeps borrowing restrained, token-aligned, and grounded in the user's recorded taste
  and avoid guardrails.
---

# Design Vault 选型与适配工作流

在构建新页面、交互组件、关键微动效或重做视觉方案前，先从用户个人收藏库（`design-vault` MCP）检索可复用的设计元素与设计思路原子件（`atom`），同时读取用户明确回避的反例红线（`avoid_matches`）。

> 枚举词表见 [references/taxonomy.md](./references/taxonomy.md)。

## 何时使用与协作边界

- **触发**：新建页面/原型、设计核心交互组件（筛选、搜索、步进、弹层、导航、反馈、轮播等）、打磨微动效或卡片层级、用户主动要求参考自己的收藏灵感。
- **跳过**：纯后端改动、文案修改、微小 bugfix 或 1px 样式微调。
- **与项目既有设计系统的关系**：若目标仓库已有成熟 `DESIGN.md`、CSS 变量或 Tailwind 主题，**项目规范永远优先于收藏原站的配色与字体**，此时只借交互状态机、信息层级与缓动物理曲线。
- **与 `impeccable` 等设计工艺 Skill 的关系**：`design-vault` 仅充当“个人素材与审美护栏输入层”，不重复接管整体设计评审流程。
- **与 `mobbin` MCP 的回退关系**：若个人收藏库对某个槽位相关命中 `< 2` 条（尤其是移动端完整页面流），按需回退调用 `mobbin` MCP（优先 `list_collections` → `get_collection_contents`）。

## 5 步执行协议

### 1. 先拆功能槽位，不搜整句需求
在调用工具前先确认三件事：
1. 目标平台：`web` / `macos` / `ios`。
2. 项目类型：
   - **存量项目**（已有设计系统）→ `weight_preset` 默认用 `functional`（弱化 `vibe` 配色影响）；
   - **绿地项目 / 视觉改版** → 仅对定调槽位用 `visual`，其余交互槽位仍用 `functional`。
3. 将需求拆为 **2–5 个具体 UI/交互槽位**，每个槽位把查询拆成三视角（中英混写更准）：
   - `intent_query`：去业务噪点的 UX 问题（例如 `"inline single-select filter for 4-6 categories replacing dropdown 分类横向单选筛选"`）
   - `mechanism_query`（可选）：期望交互/动效机制（例如 `"pill lift spring overshoot dim unselected siblings"`）
   - `vibe_query`（可选）：期望氛围气质（例如 `"calm grayscale apple native subtle layered shadow"`）

### 2. 单次宽召回 + 拉取护栏
- 多槽位任务优先一次性调用 `plan_design_slots(goal, platform, slots, surface_tone, motion_level, diversity)`；
- 单组件检索调用 `search_design_elements(...)`：
  - 想快速收敛到最贴合的 1 个方案：`diversity = 0.12`；
  - 想对比 2–3 种不同解法路线：`diversity = 0.35–0.45`（默认 `0.28`）。
- 首次摸底库内盘子时，可先调 `get_taste_profile(platform)` 或读取 `design-vault://profile/taste`。
- 若 `favorite` 命中为空且确实需要拓宽候选，再显式传 `include_recommended = true`，并留意返回中的 `vibe_risk_warning`。

### 3. 适配评估与克制预算（防“缝合怪”）
从召回摘要中筛选最终参考时，严格遵守 4 条门控：
1. **单锚点基调（1 Anchor Rule）**：同一页面最多借用 **1 套** `color_surface` / `typography` 作为视觉基调。
2. **克制预算（1 + 2 Rule）**：单页/单功能默认最多借用 **1 个布局或卡片结构 + 1–2 个交互/微动效亮点**；同屏禁止叠加多个 `expressive` 动画。
3. **宁缺毋滥**：没有明显贴合当前功能语义的收藏项时，**直接跳过自行设计**，禁止为了“用上收藏”强塞无关效果。
4. **反例一票否决**：凡落入 `avoid_matches`、全局回避规则或条目 `avoid_when` 的写法直接否决（例如不要把 1 秒营销页 `fan-out` 放进高频后台表格）。

### 4. 按需精读 & 视觉看图
- 仅对最终入围的 **1–3 个** `element_id` 调用 `get_design_element(element_id)`，**不要**对整批搜索结果逐个拉取，也默认保持 `include_demo = false` 以节省上下文。
- 若选中 `atom`（原子件），一并关注返回的 `parent` 上下文与 `pairs_with_details` 协同原子件（如“焦点光环”搭配“详情交叉淡入淡出”及“操作栏锚定不动”）。
- 若选中项为 App 交互流或无代码的视觉参考（`has_media = true` 且 `has_code = false`），传 `download_media = true` 后，使用 `read_file` 查看返回的 `local_media` 原图或 `keyframes` 抽帧图，再提炼层级与状态切换。

### 5. 语义转译与可追溯交付
- 提取**物理原理与交互状态机**（缓动曲线 `cubic-bezier`、时长、多层阴影比例、模糊/缩放幅度、空态→输入态→结果态流转），按目标项目技术栈（React / Vue / Svelte / Tailwind / 原生 CSS）重新实现，将色值、圆角、间距绑定到目标项目 tokens。
- 必须补齐工程底线：
  - 动效附带 `prefers-reduced-motion` 降级；
  - 桌面端借用 iOS 手势时补齐点击/键盘替代；移动端借用 `:hover` 时补齐按压/选中态；
  - 严禁复制原站品牌名、Logo、版权文案或私有图标。
- 回复末尾用 **2–3 行**简短列出「本次参考的收藏元素」：引用了哪条 `element_id` / 标题、借用了什么机制、改写/舍弃了什么、避开了哪条 `avoid` 护栏。
- 实施完成后，如用户接受该改动，可调用 `record_design_usage(element_id, project, feature, note)` 记录复用（服务端禁用时会自动跳过）。
