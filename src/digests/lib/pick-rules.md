# 叼报精选硬规则（v2.0）

## 1. 消费形态与数量
- 彻底转向**后台静默囤料 + 抖音式全屏信息流**，不再强凑“每日 10–15 条打卡”。
- 质量优先、宁缺毋滥：低于质量门槛的条目不入精选；无博客达标时当日 `blog_pick` 为空。
- **彻底取消周六副业精选**（不采集、不读入、不推送）。

## 2. 每日博客（硬要求：每天精选 1 篇）
- 来源：`feeds-blog.json` 白名单 93 站独立博客，经 `collect.py` 并发抓取与相关性门控初筛。
- 每天**严格精选 1 篇**（`BLOG_TOTAL = 1`，低于 `BLOG_MIN_RANK` 宁空不凑）。
- 拦截哲学读书会、生活流水账、散文游记、纯列表周刊；优先真人一线技术踩坑、架构取舍、生产复盘与深度思考。

## 3. 确定性基线 + Muse 语义精排
- `score.py`（零 LLM Token）：
  - 若提供 `--muse-scores`（Muse 语义打分），融合 `0.30 × 确定性底分 + 0.70 × Muse 语义分`，`slop_risk >= 7` 直接淘汰；
  - 无 Muse 结果时使用新版确定性打分（实测指标 + 动态偏好画像词匹配 + `learning.py v2` 钥匙因子）。
- 同事件去重（优先 Muse `event_cluster`，回退 URL 归一化 + 标题相似）；近 14 天已入库事件不重复推荐。
- 类目封顶：`vps ≤ 2`、`benchmark ≤ 1`、`model_release ≤ 2`、`github ≤ 4`、`hn ≤ 4`。

## 4. 直接排除（硬黑名单）
- 动画 / ACG / 二次元 / 声优 / 周边
- 安卓去广告类、Rust 专题项目、族谱/家谱类
- AI 凑出来的 listicle（「10 项设置」「入门指南」「路线图」）、只有一张榜单图、无事实无结论的水帖
- 用户点过 `dislike` / `<=2★` / `author_mute` 的内容

## 5. 反馈学习 v2（`learning.py` + `prefs.py` Schema v6）
- 钥匙粒度：`repo:` / `x:@` / `sub:` / `feed:` / `site:` / `kw:` / `design_site:` / `design_kind:` / `design_tag:`。
- 惩罚强度：`PENALTY_PER=0.35`, `PENALTY_FLOOR=0.12`, `BOOST_PER=0.15`, `BOOST_CAP=0.65`。
- 结构化原因分级：`author_mute`（单次免门控 2.5 倍强降权）、`not_interested`（单次免门控 1.5 倍）、`no_info_gap` / `low_quality`（记入原因摘要供 Muse 避坑）。
- 支持 `unvote` 彻底撤销投票；纳入轻量隐式信号（`dwell` / `interact` / `open` / `quick_skip`）。
