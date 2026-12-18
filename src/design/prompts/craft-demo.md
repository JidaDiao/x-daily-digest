# 高保真组件重构提示词（Step 2 · Craft Demo）

生成超时 210s。先确认已完成 `grok-blueprint`（降级时也须由 Muse 按模板补齐），读取 `DesignSpec` 与 `tokens.json`。目录来源必须是具体子页，优先使用 `--selector` 截得的 `crop.png`。仅有整屏时明确目标组件。用 `.demo` 表示实际组件边框，避免把页面空白带入组件对比。

## v5.2 先核对制作对象（2026-12-19 起）

- `kind == "macOS"` 只制作 `target_ui` 指向的真实桌面窗口、工具栏、菜单栏弹层、HUD 或图标。若证据是官网营销 Hero 标题或标语，停止制作并按蓝图退回 `{"ok": false, "reason": "marketing_hero_rejected"}`。复杂原生材质保留实拍。
- `interaction` / `motion` 或 `focus=交互` 要能实际触发并看见状态改变，写清操作、起点、终点与回放方法。禁止用无响应的按钮、空脚本或静态排版凑交互。
- `color_surface` 保留完整可迁移 `palette[]` 和角色映射。可制作真实用色的卡片，纯色板交给 `token` 舞台，省略 `demo_html`、代码和调参项，禁用假标题填空。
- `card` 和 `subtopic=iconography` 以单个卡面或图标为主体，还原外轮廓、内部留白、描边、受光面与投影层次。

## 硬性实现标准
1. **独立 `<style>` 块**：所有样式写在 `<style>...</style>` 中，作用域收敛在根容器 `.demo` 下；禁止整段单行内联 `style="..."` 草图。
2. **零多重套框**：不要再画无意义的外层白底描边盒；如需桌面窗口感，直接精绘单层拟真窗口（带 `class="mac-win"`），外壳不会二次包裹；如需铺满舞台，给根节点加 `data-stage="full"`。
3. **100% 锚定真实 Tokens**：直接使用 `DesignSpec.exact_tokens` 与 `tokens.json` 的底色、层级柔影、1px hairline 描边、圆角同心度、字重字距与 `cubic-bezier` 曲线；深色设计声明 `stage_bg`。
4. **精致微细节**：使用简洁 inline SVG 图标（统一 `stroke-width: 1.75`）；文案尽量贴近原站语言气质与真实信息密度（禁止出现“测试文本 1/2/3”）；不使用版权 Logo 文件。
5. **移动端可玩 + 键盘友好**：所有 `:hover` 效果必须有点击/触摸替代；滑动交互用 pointer 事件并设 `touch-action`；动效根加 `data-replay` 并响应 `replay` 事件与 `.play` 类；支持 `prefers-reduced-motion`。
6. **有效 Knobs 与可运行 Code**：
   - `knobs` 必须是对象数组，每项含合法 `var`（`--name`）、`label`、`type`、`min`/`max`/`step`/`value`/`unit`；
   - **每个 `var` 必须在 CSS 中真实以 `var(--name, default)` 引用并改变视觉效果**；
   - `code` 必须是干净、可直接迁移复用的多行 CSS/HTML/JS 核心代码，至少 4 个不同的有效行、总计 ≥ 40 字符。注释、空行和单独闭括号不计入行数。
7. 不使用 HTML 命名实体（如 `&amp;` `&lt;` `&gt;` `&quot;` `&nbsp;`），避免与静态归档构建检查冲突。
8. 若当前额度耗尽，直接返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

9. 填实 `params` ≥ 2 项、`design_principle`、`adapt_notes`，说明原理和迁移约束。按品类附 `palette`（配色 ≥ 3 个不同 HEX 色值）或 `type_scale`（排版 ≥ 2 阶，含字号）。保留这些字段供 P2 补标。用 `render_diff.py` 复验最终产物。

## 输出 JSON Schema
```json
{
  "stage_bg": "#...",
  "design_width": 440,
  "demo_html": "<div class=\"demo\" data-replay><style>...</style>...<script>...</script></div>",
  "code": ".demo {\n  border-radius: 14px;\n  padding: 12px;\n  transition: transform var(--dur, 280ms) ease-out;\n}\n.demo:active { transform: scale(.98) }",
  "knobs": [
    {"var": "--dur", "label": "过渡时长", "type": "range", "min": 140, "max": 600, "step": 20, "value": 280, "unit": "ms"}
  ],
  "params": ["缓动 cubic-bezier(.22,1,.36,1)（源码实测）", "背景 #...（tokens.json）"],
  "design_principle": "保持内容位置稳定，让边框变化传递按压反馈",
  "adapt_notes": "按照控件宽度限制缩放幅度，保留足够的触摸面积",
  "how": "一句话操作指南（≥8 字）",
  "fresh": "一句话点出真正值得学的新鲜细节（≥8 字）",
  "why": "2-3 句客观拆解，不吹嘘不空话"
}
```
