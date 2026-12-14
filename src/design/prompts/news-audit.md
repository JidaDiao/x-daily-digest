# 每日资讯与博客单次批量复核提示词（P3 · Grok 轻量复核）

Grok 批审超时 180s。超时后 Muse 记录降级，按 `blend_mode="muse_only"` 保留原始分数，不补造复核分。

Muse 已完成当日全量清洗、中文改写与初评。为节省 Token，仅将当日 Top 15–20 条、`slop_risk` 处于 5–7 的边界条目，以及 1–3 篇候选博客**打包为单次请求**交由 Grok 复核。

## 审核重点
1. 独立给出 `info_gap`（信息差）、`actionability`（可操作性）、`relevance`（与用户技术/自建/AI 工程兴趣相关度）、`slop_risk`（水文/营销/AI 凑数/标题党风险），均为 `0–10`。
2. 严查硬黑名单漏网：二次元/ACG/动画、安卓去广告、Rust 专题、族谱类、无实测数据的榜单 listicle（命中请设 `slop_risk >= 8` 并写明 `reason`）。
3. 核查 Muse 改写是否夸大原文数字或编造结论（如有偏差，给出 `correction` 一句话）。
4. 若 `blog_candidates` 有多篇，在 `best_blog_id` 中选出最值得推送的 **1 篇**（都不够硬核则填 `null`）。
5. 合并入库时写入 `muse_scores.grok_scores` 与 `muse_scores.blend_mode = "dual"`；系统会自动按 `0.5 × muse + 0.5 × grok` 融合并在任一方 `slop_risk >= 7` 时拦截。
6. 若额度耗尽，返回 `{"ok":false,"status":"quota_exhausted","error_code":"quota_exhausted","retry_after":null,"message":"..."}`。

## 输出 JSON Schema
```json
{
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
