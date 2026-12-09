# 设计灵感 2.0 规范（2026-12-10 起生效）

1. **每日固定 10 条**：涵盖 `Web` / `macOS` 可交互 Live Demo 与 `App` Mobbin 原图/原视频。
2. **品类配额解绑**：具体 `Web`、`macOS`、`App` 各占几条**不做硬约束**，当天哪类最惊艳就多选哪类（总数固定 10 条；确实不足时需 `--allow-short` + `short_reason`）。
3. **focus 覆盖**：每条标注 `交互` / `界面` / `兼具`（兼具最多 2 条），要求 **交互 ≥ 4、界面 ≥ 3**；至少 1 条以卡片/标签/图标的静态视觉美感为主。
4. **多源池（`src/design/sources.yaml`）**：
   - **Mobbin**：优先读取用户个人 Collections（`mobbin list_collections` / `get_collection_contents`），其次按场景词搜索 iOS/Web/macOS。
   - **Web 精选站 & 独立设计工程师**：Godly、60fps.design、Design Spells、Refero、Minimal Gallery、Land-book、Codrops 及顶级独立工程师作品集。
   - **macOS 原生应用池**：Raycast、CleanShot X、Alcove、Things 3、Screen Studio、Orbit 等，使用 `.mac-win` / `.mac-glass` / `.mac-popover` 原生壳做出真实桌面交互感。
5. **30 天冷却**：`src/design/design-history.json` 记录近 30 天已推站点与元素，冷却期内不重复推同一站（`tools/fetch_pool.py` 自动过滤）。
6. **外置视频懒加载**：App 视频压缩至 480px 宽 / 24–30fps / CRF≈30 / ≤15s，存为独立 `.mp4`（`assets/DATE/*.mp4`），用 `data-src` 进视口再加载，不再强制 base64 内嵌进单个 HTML（向后兼容旧 `data-b64`）。
7. **统一入库与反馈**：
   - 运行 `python3 src/design/build.py DATE --export-feed /tmp/design-feed.json --check` 验 390×844 / 360×740 无横向溢出；
   - 将 `/tmp/design-feed.json` POST 到 `/api/feed/ingest` 融入抖音式全屏信息流；
   - 页面反馈统一由 `design-feedback.js` v2 直连 VPS `/api/signal`（已移除 Cloudflare Worker）。
