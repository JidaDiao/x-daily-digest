# 整体数据流（v2.0）

```mermaid
flowchart LR
  GROK["Grok Bot<br/>每日 X 素材"] --> INBOX["VPS /srv/daily/inbox/x/"]
  COL["collect.py 并发抓源<br/>GitHub + HN + 官方AI源 + 博客(1篇)"] --> MUSE["Muse（统一 LLM Token）"]
  INBOX --> MUSE
  MOB["Mobbin Collections & 多源设计池<br/>(Web/macOS Live Demo + App 10条)"] --> MUSE
  BRIEF["GET /api/preference-brief"] --> MUSE
  MUSE -->|"POST /api/feed/ingest"| API["daily-api (:9090)"]
  MUSE -->|"每周一 POST /api/theme/weekly"| API
  COL -.->|"确定性兜底入库"| API
  API <--> DB["prefs.db (Schema v6)<br/>feed_items / signals / user_impressions / weekly_themes"]
  API -->|"GET /api/feed (实时重排)"| FEED["feed.html 抖音式信息流"]
  FEED -->|"👍👎⭐ + 原因 Chips + 隐式停留/快划"| API
```
