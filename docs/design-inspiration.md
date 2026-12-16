# 设计灵感 v5 规范

Muse 在[上海时间早晚两个窗口](schedule.md)分别准备 6–8 条设计灵感，全天 12–16 条，目标 14 条。每条聚焦一个可取样、可解释、可迁移的设计细节。旧日期沿用原规则。

## 两批如何隔离

- 选题、构建、阶段记录始终使用同一 `--batch am` 或 `--batch pm`。默认每批 7 条，构建硬范围 5–8 条，质量不足时可交付 5 条。旧的无批次 v5 构建仍校验 10 条、交互 ≥4、界面 ≥3、兼具 ≤2、至少 5 类、每类 ≤3。
- 早晚批分别用 `stage/DATE-am/`、`stage/DATE-pm/` 存放 `state.json`、独立 blocks 和导出文件。构建时明确指定 `--blocks` 和 `--export-feed`。默认 `DATE-BATCH.html` 仅供本地预览和检查，停用 `gh-pages` 静态日报。
- 构建成功后 `design-history.json` 按 `(date,batch)` 替换，保留最近 120 批。晚批检查过去 30 天和当日其他批次。独立站按域名去重，目录按具体作品路径去重，元素和 key 不得重用。导出 `payload.batch`，保持 `design:DATE:key` 作为内容 ID，重试同批复用原 ID。

## 从哪里选

在有只读偏好库的环境运行 `python3 src/design/tools/fetch_pool.py --date YYYY-MM-DD --batch am --target 7 --prefs-db "$PREFS_DB"`。未提供库时仅使用 `design-history.json`。站点和配额以 [sources.yaml](../src/design/sources.yaml) 为准。

| 来源 | 取样和频次 |
| --- | --- |
| `direct` / `tool` | 产品、个人作品或独立工具。按域名冷却 30 天，7 天最多 1 条。 |
| `directory` | 目录只供发现。点进具体组件、作品、screen 或 flow 后记录子页 URL。不同作品按配额可在不同批次入选，同一作品仍冷却 30 天。含目标日的 7 天默认 3 条，每天 1 条。 |

- 只读快照合并赞踩、星级、收藏和撤销。站点偏好结合品类与标签调整排序。目录分数 ≥ 0.5 加 1 条，≥ 1.8 时每周上限升至 6。只有配置了 `favorite_daily` 的高分目录（如 Mobbin）可在同一天取最多 3 件不同作品。负分降至每周最多 1 条，强回避和黑名单剔除。单独标记 `poor_repro` 仅隐藏该卡并加入返工队列。
- 核对 `source_quotas[站名]` 的 `weekly_used`、`weekly_limit`、`daily_used`、`daily_limit`、`preference_score`、`exploration`、`selected` 和 `excluded_reason`。已用量不含本次建议。历史先去除同批重跑记录，累加同日各批，再与数据库当日计数按域名取较大值。晚批优先补早批未覆盖的品类并避开同日已用站点。检查 `warnings`，槽位不足时换候选并重新检查配额。
- `suggested_slots[].sample_sources[0]` 是首选。每批每组最多 3 条，2 个探索位优先选近 21 天未出场的站点。按 `source_type`、`capture_mode`、`repro_required` 备料。每批至少 4 条为 `hybrid` 或 `demo`，降级后重新检查。
- `kind` 可为 Web、macOS、App，比例自由。每批交互 ≥2、界面 ≥2、兼具 ≤2，兼具同时计入前两项。每批 ≥4 类、单类 ≤2，全天 ≥5 类、单类 ≤3。可选 `motion`、`interaction`、`card`、`color_surface`、`typography`、`layout`、`navigation`、`component`。

## 取样与验真

1. 目录根页、泛列表和查询筛选页不得作为单件推荐。比如从 `21st.dev/community/components` 进入 `21st.dev/r/acme/magnetic-button` 这类具体路径。Mobbin 优先个人 Collections，UI Elements 是搜索入口。App 使用具体界面的原图或原视频。
2. Web/macOS 按 [HOWTO](../src/design/HOWTO.md) 给 `inspect_site.py` 传入 `--selector`，核对本次 `tokens.json` 的 `capture_scope` 和 `files.crop`。优先用 `crop.png`。只有整屏时按 `viewport` 评估，禁止伪装成局部裁切。
3. Grok 默认每日 40 次，最后 8 次预留给 P0。每批打包同阶段任务，最多 1 条双盲对决，全天最多 2 条。P0 必跑 `grok-blueprint`，再生成、执行 `render_diff.py`、评审并复验修订稿。Grok 蓝图、批审、视觉评审各 180s，生成 210s。熔断时由 Muse 按同一模板提交蓝图并保留补审标记。见[双模型协议](dual-llm-protocol.md)。
4. 每条写至少两项不同的实测或注明估算的 `params`、`design_principle` 与 `adapt_notes`。校验允许有效的 `how` 和 `fresh` 共同说明原理。分析每个字段至少 8 个非标点文字或数字。交互类仍须填写操作和新鲜点。
5. `color_surface` 必填 `palette`，至少 3 个不同的 `#RGB` / `#RRGGBB` 字符串或含 `hex` 的对象。`typography` 必填 `type_scale`，至少 2 阶，带正字号 `size`，建议注明单位、字重、行高与字距。
6. 有 `demo_html` 时，HTML 至少 320 字符，含独立 `<style>`，调参项实际绑定 CSS 变量。提供可复用的 `code`，至少 4 行不同的有效代码、合计至少 40 字符，不用注释或空括号凑行。
7. 严格构建并用 `strict_design=true` 入库。截图不能免除校验。目录首页返回 `directory_homepage_rejected`。非严格导入的问题条目标 `sketch`，逐条检查 `warnings[].issues`。入库后执行 P2 补标，按 [Muse 协议](muse-protocol.md) 写入原理、迁移建议、检索问句与原子件。

## 首屏与回看

- App/iOS、草图（`sketch`）、仅参考（`reference_only`）或有硬缺陷时，首选 `media`。
- 其他已验真（`verified`）条目优先展示 `demo_html`，即 `default_view="demo"`。单模型硬检通过且最终分 ≥ 75、双模型达标 ≥ 78 都适用。
- 没有复刻、具备有效色板或字阶时默认 `token`，包括有对照截图的条目。仅有截图或视频时默认 `media`。首屏选择不删除其他轨道。
