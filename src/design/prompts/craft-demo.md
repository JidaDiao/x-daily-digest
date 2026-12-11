# 高保真组件重构提示词（Step 2 · Craft Demo）

你将收到原站截图 `crop.png`、`tokens.json` 以及（双模型模式下的）`DesignSpec` 蓝图 JSON。

## 硬性实现标准
1. **独立 `<style>` 块**：所有样式写在 `<style>...</style>` 中，作用域收敛在根容器 `.demo` 下；禁止整段单行内联 `style="..."` 草图。
2. **零多重套框**：不要再画无意义的外层白底描边盒；如需桌面窗口感，直接精绘单层拟真窗口（带 `class="mac-win"`），外壳不会二次包裹；如需铺满舞台，给根节点加 `data-stage="full"`。
3. **100% 锚定真实 Tokens**：直接使用 `DesignSpec.exact_tokens` 与 `tokens.json` 的底色、层级柔影、1px hairline 描边、圆角同心度、字重字距与 `cubic-bezier` 曲线；深色设计声明 `stage_bg`。
4. **精致微细节**：使用简洁 inline SVG 图标（统一 `stroke-width: 1.75`）；文案尽量贴近原站语言气质与真实信息密度（禁止出现“测试文本 1/2/3”）；不使用版权 Logo 文件。
5. **移动端可玩 + 键盘友好**：所有 `:hover` 效果必须有点击/触摸替代；滑动交互用 pointer 事件并设 `touch-action`；动效根加 `data-replay` 并响应 `replay` 事件与 `.play` 类；支持 `prefers-reduced-motion`。
6. **有效 Knobs 与可运行 Code**：
   - `knobs` 必须是对象数组，每项含合法 `var`（`--name`）、`label`、`type`、`min`/`max`/`step`/`value`/`unit`；
   - **每个 `var` 必须在 CSS 中真实以 `var(--name, default)` 引用并改变视觉效果**；
   - `code` 必须是干净、可直接迁移复用的多行 CSS/HTML/JS 核心代码（严禁单行伪代码摘要）。
7. 不使用 HTML 命名实体（如 `&amp;` `&lt;` `&gt;` `&quot;` `&nbsp;`），避免与静态归档构建检查冲突。
8. 若当前额度耗尽，直接返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

## 输出 JSON Schema
```json
{
  "stage_bg": "#...",
  "design_width": 440,
  "demo_html": "<div class=\"demo\" data-replay><style>...</style>...<script>...</script></div>",
  "code": "/* 核心可迁移 CSS / JS */\n...",
  "knobs": [
    {"var": "--dur", "label": "过渡时长", "type": "range", "min": 140, "max": 600, "step": 20, "value": 280, "unit": "ms"}
  ],
  "params": ["缓动 cubic-bezier(.22,1,.36,1)（源码实测）", "背景 #...（tokens.json）"],
  "how": "一句话操作指南（≥8 字）",
  "fresh": "一句话点出真正值得学的新鲜细节（≥8 字）",
  "why": "2-3 句客观拆解，不吹嘘不空话"
}
```
