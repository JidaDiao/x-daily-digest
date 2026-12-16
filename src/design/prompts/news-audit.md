# 每批资讯与博客复核提示词（P3 · Grok 轻量复核）

Grok 批审超时 180s。超时后 Muse 记录降级，按 `blend_mode="muse_only"` 保留原始分数，不补造复核分。

Muse 已按上海小时批次合并公开源（每天 5 批）和 X 宽收素材（每天 4 批），完成清洗、中文改写和初评。每个 `batch` 只发一次 P3 请求，包含本批 Top 15–20 条、`slop_risk` 为 5–7 的边界条目和 0–2 篇候选博客。去重后不足则按实发。回传原批次和条目 ID，由 Muse 终审入库，不发静态日报。每日协同预算 40，最后 8 次留给 P0。

## 审核重点
1. 独立给出 `info_gap`（信息差）、`actionability`（可操作性）、`relevance`（与用户技术/自建/AI 工程兴趣相关度）、`slop_risk`（水文/营销/AI 凑数/标题党风险），均为 `0–10`。
2. 严查硬黑名单漏网：二次元/ACG/动画、安卓去广告、Rust 专题、族谱类、无实测数据的榜单 listicle（命中请设 `slop_risk >= 8` 并写明 `reason`）。
3. 核查 Muse 改写是否夸大原文数字或编造结论（如有偏差，给出 `correction` 一句话）。
4. 按推荐顺序把合格博客 ID 放入 `blog_ids`（0–2 个）。兼容字段 `best_blog_id` 取首项，无则填 `null`。Muse 结合日余量和同站 7 天冷却终审，目标 3–6 篇/日，`blog_rank` 至少 3.5，不能为凑数放宽。
5. 合并入库时写入 `muse_scores.grok_scores` 与 `muse_scores.blend_mode = "dual"`；系统会自动按 `0.5 × muse + 0.5 × grok` 融合并在任一方 `slop_risk >= 7` 时拦截。
6. 若额度耗尽，返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

## 输出 JSON Schema
```json
{
  "batch": "2026-12-16T13",
  "blog_ids": ["blog:example-1", "blog:example-2"],
  "best_blog_id": "blog:example-1",
  "reviews": [
    {
      "item_id": "x:123456",
      "info_gap": 8.5,
      "actionability": 8.0,
      "relevance": 9.0,
      "slop_risk": 1.5,
      "reason": "含可复现抓包数据与配置差异",
      "correction": null
    }
  ]
}
```
