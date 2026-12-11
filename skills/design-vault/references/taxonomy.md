# Design Vault 检索枚举词表

构造 `search_design_elements` 或 `plan_design_slots` 参数时优先复用以下标准值：

## `category`（8 个标准大类）
- `motion`：进场、淡入淡出、回弹、扫光、漂浮、轮换过渡
- `interaction`：搜索联想、拖拽、步进、单选/多选状态机、手势、进度反馈
- `layout`：首屏 Hero、网格、分栏、信息架构与留白节奏
- `component`：按钮/CTA、输入框、开关、滑块、胶囊/标签、数据指标
- `card`：卡片层级、卡面材质、便当盒、贴纸/印章/拍立得视觉卡
- `navigation`：侧边栏、顶栏、底栏/悬浮条、选项卡、命令面板
- `typography`：大标题比例、字距、字体配对、等宽数字 `tabular-nums`
- `color_surface`：色板、灰阶双主题、多层柔影、毛玻璃、描边与光环

## `atom_role`（6 种设计思路角色，仅 `granularity="atom"`）
- `structure`：结构与信息层级（如“左文右真实数据卡”）
- `affordance`：交互入口与操作方式（如“空态推荐词胶囊→输入转纯文字联想”）
- `state_cue`：状态反馈与焦点信号（如“选中光环”、“未选中兄弟项暗化”）
- `motion`：动效物理曲线与转场（如“blur+scale 交替”、“crossfade 重叠淡入淡出”）
- `surface`：材质、阴影与色彩体系（如“三层柔和 Mac 阴影”、“全灰阶双主题”）
- `choreography`：多元素联动与锚定原则（如“操作栏固定不动只换上方内容区”）

## 其余过滤枚举
- `platform`：`web` | `macos` | `ios` | `cross`
- `focus`：`interaction` | `ui` | `both`
- `motion_level`：`none` | `subtle` | `expressive`
- `surface_tone`：`light` | `dark` | `dual` | `any`
- `weight_preset`：`auto` | `functional`（`0.55 intent / 0.35 mech / 0.10 vibe`）| `visual`（`0.30 / 0.25 / 0.45`）| `motion`（`0.25 / 0.60 / 0.15`）

## 常见 `patterns` Slug 约定
`pill-selector`、`segmented-control`、`tab-switcher`、`search-suggest`、`empty-state`、`command-palette`、`quantity-stepper`、`bottom-sheet`、`floating-toolbar`、`toast-hud`、`success-check-pop`、`layered-soft-shadow`、`grayscale-dual-theme`、`blur-reveal`、`crossfade-panel`、`fan-out-stack`、`marquee-strip`、`featured-carousel`、`split-data-hero`、`proof-stats`、`pricing-card`、`drag-schedule`、`otp-auth`
