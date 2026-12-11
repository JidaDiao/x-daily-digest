# 整体数据流（v2.0）

```mermaid
flowchart LR
  GROK["Grok Bot<br/>每日 X 素材"] --> INBOX["VPS /srv/daily/inbox/x/"]
  COL["collect.py 并发抓源 / GitHub + HN + AI + 博客"] --> COLLAB["Muse x Grok 双模型协同 (额度不足降级 muse_only)"]
  INBOX --> COLLAB
  MOB["Mobbin & 多维度 sources.yaml + inspect_site/render_diff"] --> COLLAB
  BRIEF["GET /api/preference-brief & /api/collab/*"] --> COLLAB
  COLLAB -->|"POST /api/feed/ingest & /api/design/media"| API["daily-api (:9090)"]
  COLLAB -->|"每周一 POST /api/theme/weekly"| API
  COL -.->|"确定性兜底入库"| API
  API <--> DB["prefs.db / feed_items + design_elements + collab"]
  API -->|"GET /api/feed (实时重排 + 品类打散)"| FEED["feed.html 抖音式信息流"]
  API -->|"GET /api/vault/* (同源分页 + 签名 Range 流)"| VAULT["vault.html 设计收藏馆"]
  FEED -->|"👍👎(含 poor_repro 防误杀)⭐ + 短评"| API
  VAULT -->|"取消收藏 / 恢复误踩 / 笔记"| API
```
