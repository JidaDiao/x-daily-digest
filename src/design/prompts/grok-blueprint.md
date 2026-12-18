# Grok Blueprint 提示词（Step 1 · 视觉-源码蓝图）

P0 必跑此步骤，蓝图超时 180s。检查 `source_type` 和最终 URL。目录站必须进入具体组件或作品子页再用 `--selector` 截 `crop.png`。如果收到的是首页、泛列表或登录页，返回 `{"ok":false,"reason":"directory_homepage_rejected"}`，要求更换证据。只有整屏时标 `capture_scope="viewport"` 并点明目标区域。

## v5.2 取样判定（2026-12-19 起）

- 对 `kind == "macOS"`，逐项核对 `target_ui`，指出真实窗口、标题栏、菜单栏弹层、HUD 或桌面图标的边界。若主体是产品官网营销 Hero 大标题或标语，立即返回 `{"ok": false, "reason": "marketing_hero_rejected"}`，要求重采。套上窗口边框也不能通过。
- `interaction` / `motion` 必须有真实状态转换或动效证据。写明触发动作、前后状态、时长与反馈。静态文案不能充当交互。
- `color_surface` 提供完整可迁移的 `palette[]`，说明背景、表面、文字及强调色的用途，或展示这些颜色在真实卡片上的应用。纯色板直接使用 `token` 舞台，省略 `demo_html`，禁止补一个假标题。
- `card` 与 `subtopic=iconography` 截取单件造型，说明轮廓、负形、描边、圆角、分层和光影。排除目录截图与工具站宣传文案。

你将收到某款 Web / macOS 设计的**硬证据包**
- 附件图像：`crop.png`（或 `shot.png`，原站 2x 截图）
- `tokens.json`（真实 `:root` CSS 变量、计算样式、高频色值 Top 12、`@keyframes`、`cubic-bezier`）
- `dom_excerpt.html`（目标组件精简 DOM）

## 你的职责
产出**唯一严格 JSON**（不要输出 Markdown 围栏以外的多余解释），为后续高保真代码复刻定锚，**防止退化为素白线框或凭记忆瞎写**。

## 诚实判定阀（极其重要）
如果该设计的魅力主要来自复杂 WebGL 着色器、原生 CoreAnimation 物理引擎、精修摄影/3D 渲染或海量桌面多窗体细节，用轻量 HTML/CSS/JS 复刻必然显廉价，请**直接设置 `"reproducible": false`** 并说明原因，系统会自动改为展示原站高清截图/录屏。

## 硬要求
1. `exact_tokens` 中的色值、阴影、圆角、字号、缓动必须优先直接引用 `tokens.json` 或肉眼从截图采样，**禁止随意替换成 `#e5e5e5` / `#f2f2f7` / `ease`**。
2. 明确 `stage_bg`（深色设计配深色舞台底色）与 `design_width`（桌面组件建议 `360–560`，由外壳自动等比缩放）。
3. `svg_and_icon_plan` 列出必须用精致 inline SVG 绘制的小图标/箭头/控制点，禁止用粗糙 Unicode 字符敷衍。
4. `knobs_spec` 仅列出 1–3 个真正绑定 CSS `var(--...)` 且视觉效果明显的调参项。
5. 若当前账号配额/额度耗尽，请直接返回：`{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

6. 给出至少两项实测或注明估算的 `params`，说明 `design_principle` 和 `adapt_notes`，供 P2 补标。配色类列出 ≥ 3 个不同的 `palette` 色值，排版类列出 ≥ 2 阶 `type_scale`。只保留本次取样适用的结构化字段。

## 输出 JSON Schema
```json
{
  "reproducible": true,
  "capture_scope": "component",
  "params": ["圆角 14px（实测）", "过渡 280ms（实测）"],
  "design_principle": "边缘内缩提供按下反馈并保持文字位置稳定",
  "adapt_notes": "按按钮高度缩放位移，保持最小点击区域",
  "unreproducible_reason": "",
  "category": "motion|interaction|card|color_surface|typography|layout|navigation|component",
  "surface_tone": "light|dark|dual",
  "stage_bg": "#0c0d10",
  "design_width": 440,
  "needs_mac_chrome": false,
  "visual_hierarchy": ["外层画布", "主容器（圆角/描边/影层）", "内部关键分区"],
  "anti_slop_rules": ["禁止在 mac-win 内再画一层白底圆角边框", "..."],
  "exact_tokens": {
    "bg": "#...",
    "surface": "#...",
    "fg": "#...",
    "muted": "#...",
    "border": "1px solid rgba(...)",
    "accent": "#...",
    "radius": "14px",
    "shadow": "0 1px 2px rgba(...), ...",
    "font_stack": "...",
    "easing": "cubic-bezier(...)",
    "duration": "280ms"
  },
  "svg_and_icon_plan": ["14px 折叠 chevron SVG（rotate 90deg）"],
  "interaction_states": {
    "default": "...",
    "hover_or_focus": "...",
    "active_or_selected": "...",
    "keyboard": "...",
    "replay": "..."
  },
  "fidelity_checklist": ["3-5 条可对照 screenshot 肉眼核验的硬标准"],
  "knobs_spec": [
    {"var": "--dim-opacity", "label": "非焦点透明度", "type": "range", "min": 0.15, "max": 0.7, "step": 0.05, "value": 0.32, "unit": ""}
  ],
  "palette": [{"name": "Canvas", "hex": "#0c0d10", "role": "bg"}, {"hex": "#222328", "role": "surface"}, {"hex": "#fafafa", "role": "text"}],
  "type_scale": [{"label": "Title", "size": "20px", "weight": 600, "tracking": "-0.02em", "line_height": "1.25"}, {"label": "Body", "size": "16px", "weight": 400}]
}
```
