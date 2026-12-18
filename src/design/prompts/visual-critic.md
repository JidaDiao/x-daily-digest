# 视觉对照盲审与修订提示词（Step 3 · Visual Critic）

你将收到由 `render_diff.py` 产出的左右对照图 `side_by_side.png`（左：`ORIGINAL (REF)` 原站实拍 | 右：`CANDIDATE RENDER` 复刻渲染）、客观指标 `metrics.json`（含 `hard_pass` / `hard_failures` / `tone_score` / `palette_overlap` / `motion_change_ratio`）以及 `DesignSpec.fidelity_checklist`。

> 在 `dual_bakeoff` 盲评模式下，候选已脱敏为 `Candidate A` 与 `Candidate B`，请严格就图论图、按原站还原度打分，**不要猜测署名**。

视觉评审超时 180s，独立生成任务超时 210s。必须有 `grok-blueprint` 的蓝图。目录来源需核对具体作品子页和 `--selector` 裁出的 `crop.png`。若 `ref_scope=viewport`，重点对比局部色调、`token_color_score`、色板、动效和调参响应，不因缺少整页导航或页脚而扣分。任何 `hard_failures` 都须返工，附图不豁免。

核对至少两项 `params`、`design_principle` 与 `adapt_notes`。检查配色类 `palette` ≥ 3 色、排版类 `type_scale` ≥ 2 阶。修订稿保留分析字段，代码 ≥ 4 个有效行且 ≥ 40 字符，复验后交 P2 补标。

## v5.2 先核对内容（2026-12-19 起）

- `kind == "macOS"` 须能指认 `target_ui` 指定的桌面窗口、菜单栏弹层、HUD 或图标。官网营销 Hero 大标题或标语直接退回蓝图，返回 `{"ok": false, "reason": "marketing_hero_rejected"}`。
- `interaction` / `motion` 或 `focus=交互` 对照触发前后画面和回放，核验过渡、反馈和实际状态变化。静态排版、空脚本或只放按钮均退回。
- `color_surface` 核对可迁移的 `palette[]`、各色角色与真实用色卡片。纯色板可仅用 `token` 舞台，允许省略 `demo_html`，无需伪造标题或为纯色板评分代码。
- `card` 和 `subtopic=iconography` 对照卡片或图标自身的轮廓、负形、圆角、描边和光影，泛列表和营销文字不能通过。

## 6 维评分 Rubric（每维 0–10，允许 0.5 步进，严禁友情高分）
- `color_tone`（20%）：背景、文字对比度、强调色、渐变与原站一致度（原站深色画成浅色 ≤ 2 分）。
- `typography_spacing`（20%）：字号字重层级、字距行高、留白节奏、圆角同心度与信息密度。
- `surface_detail`（15%）：多层柔影、1px hairline 描边、毛玻璃、SVG 图标细节（素白线框 + Unicode 字符 ≤ 3 分）。
- `framing_cleanliness`（15%）：无多重套框、无标题栏顶出裁切、390px 手机舞台完整居中。
- `interaction_motion`（20%）：状态机准确、缓动曲线与动效帧变化真实、触控/键盘/重播完整。
- `code_knobs`（10%）：独立 `<style>`、可复用多行 `code`、`knobs` 实测联动有效。

## 两种模式输出要求
- **`dual_critic` 模式**（Grok 评审 Muse 初稿）：`candidates` 键固定使用 **`"muse"`**（不要用 `"A"`）。除打分与像素级缺陷清单外，若任一维度 `< 8.0`，**请在 `revised_artifact` 直接给出完整修订后的 `demo_html`、`code`、`knobs`、`stage_bg`**（系统复验 `render_diff.py` 后写入 `revised_metrics` 择优）。
- **`dual_bakeoff` 模式**（双盲互评 `A` 和 `B`）：`candidates` 键**必须仅使用**盲评槽位 **`"A"`** 与 **`"B"`**（禁止写真实模型名），并在 `merge_suggestion` 指出是否值得「取一份的 CSS 视觉 + 另一份的 JS 交互」。
- 若当前额度耗尽，直接返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

## 输出 JSON Schema
```json
{
  "candidates": {
    "muse": {
      "scores": {
        "color_tone": 7.5,
        "typography_spacing": 6.0,
        "surface_detail": 5.5,
        "framing_cleanliness": 8.0,
        "interaction_motion": 7.5,
        "code_knobs": 8.0
      },
      "issues": ["外层出现双层灰边框，需移除内卡 border", "未聚焦行字重过粗且缺少折叠箭头 SVG"],
      "summary": "交互逻辑完整，但卡面层级与原站暖灰底色偏差明显。"
    }
  },
  "merge_suggestion": "可选：采用 A 的 CSS 视觉层级 + B 的键盘导航与重播状态机",
  "revised_artifact": null
}
```
