# Design Vault 语义补标与原子拆解复核提示词（P2 · 批量 5–10 条）

用于 `POST /api/design/elements/enrich`（以及 `presentation="media"` 原站实拍条目的双审拆解）。每次打包 5–10 条以节省 Token。

P2 批审超时 180s。每次用已入库的 `element_id`，核对目录来源的具体作品子页，优先对照 `--selector` 截取的 `crop.png`。有复刻时核对 `grok-blueprint` 和验真结果。缺实质 `params`（≥ 2 项）、配色类 `palette`（≥ 3 色）或排版类 `type_scale`（≥ 2 阶）时退回原条目补齐并重新验收。补标接口只写语义与原子件，不绕过严格入库。降级时由 Muse 以 `source="muse"` 写入，恢复后复核升级为 `dual`。

## 审核清单
1. `category` 严格归入 8 大类之一：`motion | interaction | card | color_surface | typography | layout | navigation | component`。
2. `design_principle` 必须提炼**可迁移的设计原理**（解决什么认知/操作/层次问题、为什么有效），禁止复述 CSS 类名或空泛赞美（如“很高级、非常丝滑”）。
3. `retrieval_queries` 给 3–5 条**去品牌化**的中英文任务问句（例如 `"暗色高密度侧栏选中态指示器"`，不要带 `"Linear sidebar"`）。
4. `adapt_notes` 写清迁移到其他产品 theme token 时需调整的变量；`avoid_when` 写清不适用场景。
5. `atoms` 拆解 1–4 个独立可复用原子件，每个必填 `title`、`atom_role`（`structure | affordance | state_cue | motion | surface | choreography`）、`design_principle`、`pairs_with` 及可选 `css` / `js`。
6. 若为 Grok 复核 Muse 初稿，请直接修正错误分类、补全缺失原理与避坑点，最终以 `source: "dual"` 提交。若额度耗尽，返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

## 输出 JSON Schema
```json
{
  "source": "dual",
  "updates": [
    {
      "element_id": "design:2026-12-12:example",
      "category": "card",
      "patterns": ["layered-shadow", "hairline-border"],
      "use_cases": ["task-item", "pricing-tier"],
      "aesthetic": ["minimal", "editorial"],
      "motion_level": "subtle",
      "surface_tone": "light",
      "design_principle": "...",
      "retrieval_queries": ["...", "...", "..."],
      "adapt_notes": "...",
      "avoid_when": "...",
      "atoms": [
        {
          "title": "三层低透明叠加柔影",
          "atom_role": "surface",
          "category": "color_surface",
          "design_principle": "...",
          "pairs_with": []
        }
      ]
    }
  ]
}
```
