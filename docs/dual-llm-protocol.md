# Muse × Grok Bot 双模型协同与降级协议

自 **2026-12-12（v5）** 起，DiaoDaily 所有依赖 LLM 的加工环节均升级为 **「Muse × Grok Bot 双模型协同 + 客观视觉裁判 + Grok 额度耗尽自动熔断降级」**。

- 仓库与 VPS 侧仍保持 **零 LLM API Key / 零直接推理调用**。
- 状态机、盲评映射、熔断器、配额优先级与胜率记分板统一由 VPS `src/daily-portal/bin/design_collab.py`（`/api/collab/*`，Bearer `$DAILY_API_TOKEN`）持久化到 `prefs.db`。
- 传输层定案（最小权限）：Grok Bot **不持有** `$DAILY_API_TOKEN`，不直连 VPS `/api/collab/*`。由 **Muse 唯一负责**调用 VPS `/api/collab/*` 状态机与 `submit`，并统一通过 **Botbridge 文本 + 图片附件**（单文件 `≤ 50 MiB`）向 `grok` 派单收稿（`dual_bakeoff` 互评先拉 `?blind_for=grok` 脱敏 `A`/`B` 再发给 Grok）。
- 运行分工：若 Muse 容器内 headless Chrome 经出口代理无法直连外站，**串行**在 VPS 上使用独立虚拟环境（`/srv/daily/venv-pw/bin/python3 /srv/daily/repo/src/design/tools/inspect_site.py`）执行外站取样，`render_diff.py` 客观渲染验真与 `ffmpeg` 录屏压缩在 Muse 本地运行。

---

## 1. 全链路分工与配额优先级

默认 Grok 每日预算 `DAILY_GROK_BUDGET=25`（按 Asia/Shanghai 零点自动复位），最后 **5 次**额度严格预留给 **P0**，防止低优先级任务挤占设计保真复刻：

| 优先级 | `task_type` | 场景 | 正常双模型模式 | Grok 不可用降级态 |
|---|---|---|---|---|
| **P0** | `design_craft` | 每日 `hybrid` 可复刻设计元素 | 常规走 `dual_critic`（Grok 看图蓝图 → Muse 编码 → `render_diff.py` 产出 `side_by_side.png` → Grok 视觉挑刺并可附修订版 HTML → 复验择优）；每日 2 条主打卡走双盲 `dual_bakeoff`（独立盲写 → 脱敏 `A/B` 交叉盲评 → 择优或 CSS/JS 融合） | 强制保留证据包 + `render_diff.py`；不达标强制自修 1 轮；**有原站实拍一律锁死 `default_view="media"`**；无实拍客观分门槛抬高至 `82`；自动标记 `needs_grok_backfill=1` |
| **P1** | `weekly_theme` | 每周一主题皮肤包 | Muse 提案 JSON → Grok 审配色层级与 AI 味风险 → 终稿入库 | `muse_only` + 服务端 WCAG 对比度硬校验（`--fg` 对 `--bg`/`--surface` `≥ 4.5:1`） |
| **P2** | `design_enrich` | 每日 `media` 实拍拆解 & Design Vault 存量补标 | 5–10 条打包 1 批：Muse 初稿 → Grok 复核纠偏 → `enriched_by="dual"` | `enriched_by="muse"`（`_ENRICH_RANK` 中 `dual=2 > muse=1`，恢复后可覆盖升级） |
| **P3** | `news_review` | 每日资讯与博客复核 | Muse 改写初评 → Grok 单次批审 Top 15–20、边界 `slop_risk 5–7` 与候选 3 篇博客 → 写入 `muse_scores.grok_scores`，`feed_ranker` 按 `0.5 / 0.5` 融合，任一方 `slop_risk ≥ 7` 自动拦截 | 纯 `muse_scores` 入库（`blend_mode="muse_only"`） |

提示词模板位于 `src/design/prompts/`：`grok-blueprint.md`、`craft-demo.md`、`visual-critic.md`、`enrich-review.md`、`news-audit.md`。

---

## 2. 证据包与客观视觉验真流程（P0）

1. **取样（禁止凭记忆盲搓）**：
   ```bash
   python3 src/design/tools/inspect_site.py <URL> src/design/src/<key> --selector "<CSS>" --record-sec 4
   ```
   产出 `shot.png` / `crop.png`、可选 `clip.mp4`、`dom_excerpt.html` 与 `tokens.json`。原站截图/短录屏通过 `POST /api/design/media?date=YYYY-MM-DD&key=<key>&ext=webp`（raw binary，`≤ 5 MB`，魔数校验）上传至 VPS。
2. **蓝图与诚实安全阀**：Grok 依据 `grok-blueprint.md` 看图输出 `DesignSpec` JSON。若判断轻 HTML 必然失真，直接返回 `"reproducible": false`，状态机自动转 `presentation="media"`、`winner="media_fallback"`、`fidelity="reference_only"`。
3. **客观渲染对比**：
   ```bash
   python3 src/design/tools/render_diff.py \
     --demo-html cand.html --ref src/design/src/<key>/crop.png \
     --tokens src/design/src/<key>/tokens.json --knobs knobs.json \
     --kind macOS --category interaction --out-dir /tmp/diff-<key>
   ```
   产出 `render.png`、动画帧 `frame_0/150/400/700.png`、左右拼接图 `side_by_side.png` 与 `metrics.json`。
4. **盲评与确定性裁判**：
   - `dual_bakeoff` 互评时调用 `GET /api/collab/jobs/<job_id>?blind_for=muse|grok`，候选自动脱敏为 `A` / `B`。
   - 6 维 Rubric 权重：`color_tone (20%)`、`typography_spacing (20%)`、`surface_detail (15%)`、`framing_cleanliness (15%)`、`interaction_motion (20%)`、`code_knobs (10%)`。
   - `hard_pass=false`（`pageerror` / 横向溢出 / 顶部截断 / `knobs` 全失效 / 无 `<style>`）直接淘汰（`final_score ≤ 45`）。
   - 双模型总分（`dual_bakeoff` / `dual_critic` 均要求存在有效他评，禁止零评审直通；`dual_critic` 中 Grok 修订稿按 `0.55 × objective + 0.45 × llm` 复核）：
     - 有他评与自评：`0.35 × objective_score + 0.65 × (0.70 × peer + 0.30 × self)`；
     - 仅有他评：`0.35 × objective_score + 0.65 × peer`；
     - `muse_only` 降级态：`0.65 × objective_score + 0.35 × (0.85 × self 或 objective_score)`（无实拍须同时满足 `objective ≥ 82` 与 `final ≥ 78`，有实拍 `≥ 60` 锁死 `default_view="media"`，`< 60` 退 `media_fallback`）；
     - 双模型阈值：`≥ 78` 标 `fidelity="verified"`（视觉类有实拍默认看原站，交互/动效类默认看复刻）；`60–77`（有实拍）标 `verified` 但强制 `default_view="media"`；`< 60` 丢弃 `demo_html`（有实拍退纯 `media`，无实拍 `failed`）。
   - `POST /api/collab/jobs/<job_id>/submit` 合法 `stage`：`spec`、`muse_draft`、`grok_draft`、`merged_draft`、`metrics`（`payload` 须含 `candidate`）、`grok_critic`（`dual_critic` 用 `candidates.muse` 并可选附 `revised_artifact` + `revised_metrics`；`dual_bakeoff` 须仅用盲评键 `A`/`B`）、`muse_critic`、`finalize`、`degrade`；已终态任务拒绝覆写，重复 `POST /api/collab/jobs` 默认幂等返回（传 `"force": true` 显式重置）。
   - `stage="finalize"` 返回 `craft_meta`，连同条目一起写入 `POST /api/feed/ingest`（建议带 `"strict_design": true`）。

---

## 3. Grok 熔断与恢复规则

Grok 遇到额度耗尽时可显式返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`，调用方上报 `POST /api/collab/provider/grok/report`（服务端亦兼容仅传 `status: "quota_exhausted"`）或在当前任务直接提交 `POST /api/collab/jobs/<job_id>/submit`（`{"degrade": true, "error_info": {...}}`）：

- `grok_quota_exhausted`（HTTP 402 或配额耗尽文案）：不重试，立刻 `open`，冷却至 `retry_after` 或 **次日 00:00（Asia/Shanghai）**。
- `grok_rate_limited`（瞬时 RPM/并发 429）：退避 30s 重试 1 次；连续 2 次 `open` 2 小时。
- `grok_offline`：连续 2 次 `open` 2 小时。
- `grok_timeout`（蓝图/批审 90s，生成 150s）：单条降级；连续 3 次 `open` 2 小时。
- `grok_invalid_output`：附报错追问 1 次；`closed` 态不触发 provider 熔断，`half_open` 探针态失败则重开 2 小时避免滞留。
- 冷却到期自动转 `half_open` 并通过原子租约（10 分钟）仅放行 1 条探针任务（仍受 `daily_remaining > 0` 与 P0 保留线约束）；成功复位 `closed`，失败重开 `open`。手动复位可传 `{"action": "reset"}`。
- 恢复后通过 `GET /api/collab/jobs?needs_grok_backfill=1&limit=3` 温和补审历史降级高分/未读条目（每日最多 3 条）。
