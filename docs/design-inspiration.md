# 设计灵感 v5.2 规范

Muse 在[上海时间早晚两个窗口](schedule.md)分别准备 6–8 条设计灵感，全天目标 14 条。每条聚焦一个可取样、可解释、可迁移的设计细节。以下规则从上海日期 **2026-12-19** 起生效。至 2026-12-18 的归档按原日期校验，旧 v5 批次平台比例自由，交互和界面各至少 2 条。

## 平台和内容配额

| 范围 | App | macOS | Web | 交互 / 界面最低条数 | 兼具上限 |
| --- | --- | --- | --- | --- | --- |
| 6–8 条批次（目标 7） | 1–3，目标 2 | 1–3，目标 2 | 1–4，目标 3 | 3 / 3 | 2 |
| 5 条短批 | 1–3 | 1–3 | 1–3 | 2 / 2 | 2 |
| 全天选题（目标 14） | 3–5，目标 4 | 2–4，目标 3 | 4–8，目标 7 | 4 / 3 | 2 |

兼具同时计入交互和界面。标准早批通常选 2 App、2 macOS、3 Web。晚批按当日实际用量补齐，早批达标时选 2 App、1 macOS、4 Web。全天选题用于规划。分批构建独立校验单批上下限，单次无批次构建校验 App ≥3、macOS ≥2、Web ≤8，交互 ≥4、界面 ≥3、兼具 ≤2。`--allow-short` 和有效的 `short_reason` 只能放宽无批次的条数下限。

**5 条短批**先给三个平台各留 1 条，剩余 2 条逐条分配。同日尚无用量时，按 App、macOS、Web 的参考目标 2 / 1 / 3 计算缺口，优先补缺口最大的平台，平局时 Web 优先。来源充足时，早批实际分配为 **1 / 1 / 3**。已有当日用量时，先补全天最低条数，再按全天目标补缺口。接续上述早批的 5 条晚批通常为 **2 / 1 / 2**。

每批至少 4 类、单类 ≤2，全天至少 5 类、单类 ≤3。按 `motion`、`interaction`、`card`、`color_surface`、`typography`、`layout`、`navigation`、`component` 分类。优先轮换卡片和配色，每天至少 1 条图标或徽章，目标 1–2 条，在原有分类上标 `subtopic="iconography"`。

## 两批如何隔离

- 选题、构建、阶段记录始终使用同一 `--batch am` 或 `--batch pm`。构建硬范围 5–8 条。无批次 v5.2 可一次构建 10–16 条，旧 v5 无批次模式仍为 10 条。
- 早晚批分别用 `stage/DATE-am/`、`stage/DATE-pm/` 存放 `state.json`、独立 blocks 和导出文件。构建时明确指定 `--blocks` 和 `--export-feed`。默认 `DATE-BATCH.html` 仅供本地预览和检查，停用 `gh-pages` 静态日报。
- 构建成功后 `design-history.json` 按 `(date,batch)` 替换，保留最近 120 批。晚批检查过去 30 天和当日其他批次。独立站按域名去重，目录按具体作品路径去重，元素和 key 不得重用。导出 `payload.batch`，保持 `design:DATE:key` 作为内容 ID，重试同批复用原 ID。

## 从哪里选

在有只读偏好库的环境运行 `python3 src/design/tools/fetch_pool.py --date YYYY-MM-DD --batch am --target 7 --prefs-db "$PREFS_DB"`。未提供库时仅使用 `design-history.json`。站点和配额以 [sources.yaml](../src/design/sources.yaml) 为准。

| 来源 | 取样和频次 |
| --- | --- |
| `direct` / `tool` | 产品、个人作品或独立工具。按域名冷却 30 天，7 天最多 1 条。 |
| `directory` | 目录只供发现。点进具体组件、作品、screen 或 flow 后记录子页 URL。不同作品按配额可在不同批次入选，同一作品仍冷却 30 天。含目标日的 7 天默认 3 条，每天 1 条。 |

- 普通目录偏好分 ≥0.5 时周上限加 1，≥1.8 时升至 6，有 `favorite_daily` 才能增加日上限。单源配置可覆盖默认值。Mobbin 按 App 原素材选取，7 天 ≤14、每天 ≤4、每批 ≤2，同批 `name` 中 ` · ` 前的品牌名去空白、忽略大小写后不得重复。MacMenuBar、macOSicons 各 7 天 ≤4。负分降至每周最多 1 条，强回避和黑名单剔除。`poor_repro` 只隐藏该卡并加入返工队列。
- 核对 `source_quotas[站名]` 的周、日、批上限和已用量。历史按同日同批最后一条汇总，累加各批后，与当日数据库按站点、品类、平台、子题分别取较大值。构建写回 `kinds` 和 `subtopics`，缺字段的旧记录仍可读取。选题返回生效的 `kind_quota`、`today_kind_counts`、`today_subtopic_counts`、此前 7 天的 `recent_kind_counts` 和 `app_candidates`、`macos_candidates`、`web_candidates`。
- `suggested_slots[].sample_sources[0]` 是首选。每组最多 3 条，2 个探索位优先选近 21 天未出现的站点。按 `source_type`、`capture_mode`、`repro_required` 备料。选题预留至少 3 条 `hybrid` 或 `demo`（全天 6 条），保留 App 原素材位。出现 `insufficient_app_sources`、`insufficient_macos_sources`、`web_ratio_exceeded` 或其他告警时，补充合规来源并复核配额。不可用超额 Web 凑满。

## 取样对象

- macOS 按 `target_ui` 取真实窗口、菜单栏弹层、HUD、工具栏或桌面图标。官网营销 Hero 标题或标语由蓝图以 `marketing_hero_rejected` 退回，复杂原生材质可保留实拍。
- `interaction`、`motion` 或 `focus=交互` 必须展示触发前后的变化。含 `demo_html` 时，构建和严格入库检查动画、过渡、伪类、脚本或交互控件等特征，缺失会报 `static_interaction_demo`。仍须实测状态切换。
- 配色展示可迁移的完整色板或真实应用卡片。纯色板省略 `demo_html`，使用 `token` 舞台。卡片与图标聚焦自身轮廓、负形、圆角、描边、光影和材质。避免工具站标题与作品目录列表。

## 取样与验真

1. 目录根页、泛列表和查询筛选页不得作为单件推荐。比如从 `21st.dev/community/components` 进入 `21st.dev/r/acme/magnetic-button` 这类具体路径。Mobbin 优先个人 Collections，UI Elements 是搜索入口。App 使用具体界面的原图或原视频。
2. Web/macOS 按 [HOWTO](../src/design/HOWTO.md) 给 `inspect_site.py` 传入 `--selector`，核对本次 `tokens.json` 的 `capture_scope` 和 `files.crop`。优先用 `crop.png`。只有整屏时按 `viewport` 评估，禁止伪装成局部裁切。
3. Grok 默认每日 40 次，最后 8 次预留给 P0。每批打包同阶段任务，最多 1 条双盲对决，全天最多 2 条。P0 必跑 `grok-blueprint`，再生成、执行 `render_diff.py`、评审并复验修订稿。Grok 蓝图、批审、视觉评审各 180s，生成 210s。熔断时由 Muse 按同一模板提交蓝图并保留补审标记。见[双模型协议](dual-llm-protocol.md)。
4. 每条写至少两项不同的实测或注明估算的 `params`、`design_principle` 与 `adapt_notes`。校验允许有效的 `how` 和 `fresh` 共同说明原理。分析每个字段至少 8 个非标点文字或数字。交互类仍须填写操作和新鲜点。
5. `color_surface` 必填 `palette`，至少 3 个不同的 `#RGB` / `#RRGGBB` 字符串或含 `hex` 的对象。`typography` 必填 `type_scale`，至少 2 阶，带正字号 `size`，建议注明单位、字重、行高与字距。
6. 有 `demo_html` 时，HTML 至少 320 字符，含独立 `<style>`，调参项实际绑定 CSS 变量。提供可复用的 `code`，至少 4 行不同的有效代码、合计至少 40 字符，不用注释或空括号凑行。
7. 严格构建并用 `strict_design=true` 入库。截图不能免除校验。目录首页返回 `directory_homepage_rejected`。非严格导入的问题条目标 `sketch`，逐条检查 `warnings[].issues`。入库后执行 P2 补标，按 [Muse 协议](muse-protocol.md) 写入原理、迁移建议、检索问句与原子件。

## 首屏与回看

`GET /api/preference-brief` 的 `design_kind_recent`、`design_focus_recent` 分别统计近 7 天入库的有效设计卡，兼具单列。设计频道和综合频道均按最近两张设计卡的平台打散，资讯不重置窗口。连续同平台时优先穿插符合来源上限的其他平台高分卡，仅剩同平台时继续出卡。

- App/iOS、草图（`sketch`）、仅参考（`reference_only`）或有硬缺陷时，首选 `media`。
- 其他已验真（`verified`）条目优先展示 `demo_html`，即 `default_view="demo"`。单模型硬检通过且最终分 ≥ 75、双模型达标 ≥ 78 都适用。
- 没有复刻、具备有效色板或字阶时默认 `token`，包括有对照截图的条目。仅有截图或视频时默认 `media`。首屏选择不删除其他轨道。
