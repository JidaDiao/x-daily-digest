# 设计灵感 v5 规范（2026-12-12 起生效）

1. **每日固定 10 条**：平台 `Web` / `macOS` / `App` 配额自由（历史日期 `< 2026-12-12` 兼容旧规则）。
2. **8 大类均衡覆盖**：每条必填 `category` ∈ `motion | interaction | card | color_surface | typography | layout | navigation | component`；每期 10 条须覆盖 **≥ 5 个不同 `category`**，单个 `category ≤ 3` 条（`tools/fetch_pool.py` 按近 7 天欠账自动生成槽位建议）。
3. **focus 覆盖**：仍标注 `交互` / `界面` / `兼具`（兼具 ≤ 2 条），要求 **交互 ≥ 4、界面 ≥ 3**。
4. **原站实拍优先 + 保真门禁**：
   - `Web` / `macOS` 支持 `presentation`：`media`（原站高清实拍/短录屏）、`hybrid`（实拍 + 高保真双模型复刻，可一键切换 `原站 ↔ 复刻`）、`demo`（含结构化 `palette` / `type_scale` 或高保真交互组件），不再强迫盲搓丑 demo；
   - 凡含 `demo` 必须先经 `tools/inspect_site.py` 取样、`tools/render_diff.py` 客观验真，具备独立 `<style>`、`len ≥ 320`、绑定 `var(--...)` 的对象数组 `knobs` 与真实可运行 `code`；
   - 双模型协同（Muse × Grok Bot + 额度耗尽降级 `muse_only`）详见 [dual-llm-protocol.md](dual-llm-protocol.md)。
5. **多维度源池（`src/design/sources.yaml`）**：覆盖 Mobbin、`web_curated`、`design_engineers`、`color_and_surface`、`typography_editorial`、`cards_layouts_nav`、`icons_and_dataviz`、`macos_apps`，30 天站点冷却。
6. **防误杀反馈与收藏馆**：前端点 👎 新增 `poor_repro`（`复刻失真`），仅隐藏本卡并归入 `archived` 待重做，不惩罚原站点/标签/品类；独立收藏馆位于 `/vault.html`。
