#!/usr/bin/env python3
"""Design Vault 受控分类表、CJK 2-gram 切分与 UI/UX 中英双语同义词典（纯标准库）。"""
from __future__ import annotations

import re

CATEGORIES = (
    "motion",
    "interaction",
    "layout",
    "component",
    "card",
    "navigation",
    "typography",
    "color_surface",
)

ATOM_ROLES = (
    "structure",
    "affordance",
    "state_cue",
    "motion",
    "surface",
    "choreography",
)

PLATFORMS = ("web", "macos", "ios", "cross")
FOCUS_VALUES = ("interaction", "ui", "both")
MOTION_LEVELS = ("none", "subtle", "expressive")
SURFACE_TONES = ("light", "dark", "dual", "any")
STATUS_VALUES = ("favorite", "recommended", "avoid", "archived")

# 将历史 design-tokens.json 中 16 种混用 type 归一到 8 个标准 category
TYPE_TO_CATEGORY = {
    "motion": "motion",
    "animation": "motion",
    "transition": "motion",
    "interaction": "interaction",
    "gesture": "interaction",
    "state": "interaction",
    "progress": "interaction",
    "feedback": "interaction",
    "layout": "layout",
    "grid": "layout",
    "hero": "layout",
    "component": "component",
    "button": "component",
    "cta": "component",
    "input": "component",
    "form": "component",
    "data": "component",
    "badge": "component",
    "tag": "component",
    "card": "card",
    "nav": "navigation",
    "navigation": "navigation",
    "menu": "navigation",
    "tabs": "navigation",
    "typography": "typography",
    "text": "typography",
    "font": "typography",
    "heading": "typography",
    "color": "color_surface",
    "palette": "color_surface",
    "surface": "color_surface",
    "shadow": "color_surface",
    "theme": "color_surface",
}

CATEGORY_DEFAULT_ROLE = {
    "motion": "motion",
    "interaction": "affordance",
    "layout": "structure",
    "component": "affordance",
    "card": "surface",
    "navigation": "structure",
    "typography": "surface",
    "color_surface": "surface",
}

# 高频 UI/UX 中英双语同义词组（用于词法双向扩展与跨语种召回兜底）
SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("pill", "chip", "tag", "badge", "胶囊", "标签", "药丸", "徽章"),
    ("selector", "picker", "choice", "single-select", "multi-select", "选择条", "选择器", "单选", "多选"),
    ("tab", "tabs", "tabbar", "segmented", "segmented-control", "选项卡", "分段", "分段切换", "标签页"),
    ("filter", "facet", "sort", "筛选", "过滤", "排序", "分类切换"),
    ("search", "suggest", "autocomplete", "typeahead", "搜索", "检索", "联想", "搜索建议", "自动补全"),
    ("empty-state", "empty", "zero-state", "placeholder", "空状态", "空搜索", "缺省页"),
    ("command-palette", "cmdk", "spotlight", "launcher", "quick-open", "命令面板", "快捷搜索", "快捷键面板"),
    ("stepper", "counter", "quantity", "increment", "spinner", "步进器", "数量", "加减", "计数器"),
    ("button", "cta", "action", "submit", "按钮", "主按钮", "行动按钮", "提交"),
    ("toggle", "switch", "checkbox", "radio", "开关", "切换", "勾选", "复选框"),
    ("slider", "range", "scrubber", "knob", "滑块", "滑动条", "拖动条", "调参"),
    ("dropdown", "select", "menu", "popover", "context-menu", "下拉", "下拉菜单", "弹出菜单", "浮层"),
    ("modal", "dialog", "alert", "sheet", "弹窗", "对话框", "模态框", "遮罩"),
    ("bottom-sheet", "drawer", "tray", "half-sheet", "grabber", "底部抽屉", "抽屉", "半屏弹窗", "底栏拉起"),
    ("sidebar", "rail", "navigation", "navbar", "header", "侧边栏", "导航", "导航栏", "顶栏"),
    ("dock", "floating-bar", "toolbar", "action-bar", "悬浮条", "工具条", "工具栏", "底栏", "操作栏"),
    ("toast", "snackbar", "hud", "banner", "notification", "轻提示", "提示条", "通知", "浮窗提示"),
    ("tooltip", "hint", "callout", "文字提示", "气泡提示", "悬浮提示"),
    ("success", "confirm", "checkmark", "done", "complete", "成功", "成功页", "确认", "对勾", "完成"),
    ("error", "warning", "validation", "inline-error", "报错", "错误", "校验", "警示"),
    ("loading", "skeleton", "shimmer", "pulse", "progress", "加载", "骨架屏", "扫光", "进度", "进度条"),
    ("card", "tile", "panel", "bento", "surface", "卡片", "卡面", "面板", "盒卡", "便当盒"),
    ("shadow", "elevation", "depth", "layered-shadow", "阴影", "柔影", "层级", "景深", "浮起"),
    ("glass", "glassmorphism", "frosted", "blur-bg", "backdrop", "毛玻璃", "磨砂", "半透明", "背景模糊"),
    ("border", "stroke", "outline", "hairline", "divider", "描边", "边框", "细线", "分割线"),
    ("radius", "rounded", "squircle", "corner", "圆角", "平滑圆角"),
    ("grayscale", "monochrome", "neutral", "bw", "achromatic", "灰阶", "黑白", "黑白灰", "中性色", "无彩色"),
    ("palette", "color", "accent", "theme", "dark-mode", "light-mode", "配色", "色板", "强调色", "主题", "深浅色", "深色", "浅色"),
    ("glow", "ring", "highlight", "spotlight-border", "光环", "发光", "高亮", "流光"),
    ("typography", "font", "heading", "headline", "display-type", "排版", "字体", "标题", "大标题", "字距"),
    ("tabular", "counter-roll", "number", "metric", "stat", "kpi", "stats", "数字", "等宽数字", "证明数字", "指标", "统计", "数据卡"),
    ("blur", "blur-reveal", "focus-in", "模糊", "模糊渐显", "模糊缩放", "去模糊"),
    ("fade", "crossfade", "dissolve", "opacity", "淡入", "淡出", "淡入淡出", "交叉淡入淡出", "渐显"),
    ("spring", "bounce", "overshoot", "elastic", "tactile", "弹簧", "回弹", "弹性", "过冲", "跟手", "阻尼"),
    ("stagger", "cascade", "sequence", "wave", "错开", "交错", "逐个", "逐字", "依次", "瀑布"),
    ("enter", "entrance", "reveal", "appear", "mount", "进场", "入场", "展开", "出现", "弹出"),
    ("fan-out", "stack", "deck", "spread", "overlap", "folder", "扇形", "扇形展开", "叠放", "堆叠", "文件夹"),
    ("marquee", "ticker", "infinite-scroll", "跑马灯", "无限滚动", "横向滚动"),
    ("carousel", "slideshow", "featured", "rotate", "switcher", "轮播", "走马灯", "轮换", "切换展示"),
    ("scroll", "parallax", "sticky", "snap", "timeline", "滚动", "视差", "吸顶", "吸附", "时间轴"),
    ("drag", "drop", "reorder", "sortable", "swipe", "gesture", "拖拽", "拖动", "排序", "滑动", "手势"),
    ("hover", "press", "active", "lift", "scale", "微交互", "悬停", "按压", "上浮", "缩放"),
    ("dim-siblings", "focus-mode", "isolate", "de-emphasize", "暗下去", "弱化", "其余暗化", "单焦点"),
    ("anchor", "fixed-actions", "stable-footer", "pinned", "不动", "锚定", "固定底栏"),
    ("float", "floating", "hovering", "levitate", "漂浮", "浮动", "悬浮"),
    ("hero", "landing", "above-the-fold", "split-hero", "首屏", "头图", "落地页", "左文右图"),
    ("grid", "masonry", "columns", "layout", "whitespace", "网格", "瀑布流", "分栏", "布局", "留白"),
    ("list", "feed", "row", "table", "inbox", "列表", "信息流", "表格", "条目"),
    ("calendar", "schedule", "date-picker", "event", "booking", "日历", "日程", "排期", "时间块", "预约"),
    ("task", "todo", "checklist", "habit", "goal", "任务", "待办", "清单", "目标", "打卡", "承诺"),
    ("login", "auth", "signin", "signup", "otp", "onboarding", "登录", "注册", "认证", "验证码", "引导页"),
    ("pricing", "paywall", "subscription", "billing", "plan", "定价", "价格", "付费墙", "订阅", "会员"),
    ("cart", "checkout", "order", "payment", "transfer", "购物车", "结算", "点单", "下单", "支付", "转账"),
    ("chat", "message", "prompt", "ai-input", "composer", "聊天", "消息", "对话", "提示词", "输入框"),
    ("audio", "player", "podcast", "voice", "music", "waveform", "音频", "播放器", "播客", "声音", "波形", "灵动岛"),
    ("map", "location", "nearby", "pin", "地图", "位置", "定位", "附近"),
    ("profile", "avatar", "account", "settings", "个人主页", "头像", "账号", "设置"),
    ("doc", "docs", "editor", "note", "outline", "markdown", "文档", "编辑器", "笔记", "大纲", "写作"),
    ("plugin", "marketplace", "extension", "store", "app-grid", "插件", "插件市场", "扩展", "应用图标"),
    ("chart", "sparkline", "graph", "latency", "curve", "图表", "曲线", "折线", "迷你图"),
    ("minimal", "clean", "restrained", "calm", "swiss", "极简", "克制", "简洁", "干净", "留白", "冷静"),
    ("apple", "macos", "ios", "native", "cupertino", "desktop", "苹果风", "原生", "桌面", "窗口"),
    ("sticker", "stamp", "polaroid", "tape", "editorial", "collage", "贴纸", "印章", "拍立得", "胶带", "杂志感", "拼接"),
    ("logo", "brand", "wordmark", "icon", "图标", "标识", "标志"),
    ("draw", "sketch", "signature", "canvas", "stroke-draw", "手绘", "画勾", "画布", "描线"),
    ("copy", "clipboard", "share", "export", "复制", "剪贴板", "分享", "导出"),
    ("expand", "collapse", "accordion", "disclosure", "notch", "展开", "收起", "折叠", "手风琴", "刘海"),
    ("flashy", "noisy", "gimmick", "cluttered", "ai-slop", "generic", "花哨", "炫技", "杂乱", "太常规", "廉价"),
)

_SYNONYM_INDEX: dict[str, tuple[str, ...]] = {}
for _grp in SYNONYM_GROUPS:
    _norm_grp = tuple(dict.fromkeys(x.lower().strip() for x in _grp if x.strip()))
    for _term in _norm_grp:
        _prev = _SYNONYM_INDEX.get(_term, ())
        _SYNONYM_INDEX[_term] = tuple(dict.fromkeys(_prev + _norm_grp))

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_CJK_SINGLE_RE = re.compile(r"[\u4e00-\u9fff]")
_EN_TOK_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,39}", re.I)

_CODE_HINT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("keyframes", re.compile(r"@keyframes\b", re.I)),
    ("cubic-bezier", re.compile(r"cubic-bezier\s*\(", re.I)),
    ("spring-overshoot", re.compile(r"cubic-bezier\s*\([^,]+,\s*(?:1\.[0-9]+|-[0-9.]+)", re.I)),
    ("backdrop-filter", re.compile(r"backdrop-filter|webkit-backdrop-filter", re.I)),
    ("filter-blur", re.compile(r"filter\s*:\s*[^;]*blur\s*\(", re.I)),
    ("box-shadow", re.compile(r"box-shadow\s*:", re.I)),
    ("multi-shadow", re.compile(r"box-shadow\s*:[^;]*rgba?\([^)]+\)[^;]*,[^;]*rgba?\(", re.I)),
    ("clip-path", re.compile(r"clip-path\s*:", re.I)),
    ("mask-image", re.compile(r"mask-image\s*:", re.I)),
    ("transform-3d", re.compile(r"perspective|rotate[XY]\(|translate3d", re.I)),
    ("scroll-timeline", re.compile(r"animation-timeline|scroll-snap", re.I)),
    ("css-grid", re.compile(r"display\s*:\s*grid\b", re.I)),
    ("tabular-nums", re.compile(r"tabular-nums", re.I)),
    ("dark-media", re.compile(r"prefers-color-scheme\s*:\s*dark", re.I)),
    ("reduced-motion", re.compile(r"prefers-reduced-motion", re.I)),
    ("css-vars", re.compile(r"var\s*\(--", re.I)),
    ("pill-radius", re.compile(r"border-radius\s*:\s*(?:999px|9999px|50%)", re.I)),
    ("pointer-events", re.compile(r"pointerdown|pointermove|touch-action", re.I)),
    ("observer", re.compile(r"IntersectionObserver|ResizeObserver", re.I)),
)


def cjk_bigrams(text: str, max_tokens: int = 160) -> list[str]:
    """将连续中文串切为 2-gram，补足 unicode61 对无空格中文短词的切分能力。"""
    if not text:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for run in _CJK_RUN_RE.findall(text):
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in seen:
                seen.add(bg)
                out.append(bg)
                if len(out) >= max_tokens:
                    return out
    return out


def tokenize_english(text: str, max_tokens: int = 80) -> list[str]:
    """提取小写英文/数字短词（保留 cta/tab/ios/ux 等 2 字母 UI 术语）。"""
    if not text:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for m in _EN_TOK_RE.findall(text.lower()):
        tok = m.strip("._+-")
        if len(tok) < 2 or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
        if "-" in tok:
            for part in tok.split("-"):
                if len(part) >= 2 and part not in seen:
                    seen.add(part)
                    out.append(part)
        if len(out) >= max_tokens:
            break
    return out


def expand_synonyms(text: str, max_terms: int = 48) -> list[str]:
    """基于 UI/UX 双语词典双向展开命中词。"""
    low = (text or "").lower()
    if not low.strip():
        return []
    en_set = set(tokenize_english(low, max_tokens=100))
    matched: list[str] = []
    seen: set[str] = set()
    for term, group in _SYNONYM_INDEX.items():
        hit = False
        if _CJK_SINGLE_RE.search(term):
            hit = term in low
        elif "-" in term:
            hit = term in low or term.replace("-", " ") in low
        else:
            hit = term in en_set
        if not hit:
            continue
        for alt in group:
            if alt not in seen:
                seen.add(alt)
                matched.append(alt)
                if len(matched) >= max_terms:
                    return matched
    return matched


def extract_code_hints(*snippets: str | None) -> list[str]:
    """从 CSS/JS 片段提炼语义特征词，替代将原始样板代码直接塞入向量或正文。"""
    blob = "\n".join(s for s in snippets if s)
    if not blob:
        return []
    return [name for name, pat in _CODE_HINT_RULES if pat.search(blob)]


def strip_brand_prefix(title: str, brand: str | None = None) -> str:
    """剥离标题前部的原站品牌名（如 'ChatLab · 头像胶囊选择条' -> '头像胶囊选择条'）。"""
    t = (title or "").strip()
    if not t:
        return ""
    for sep in (" · ", " — ", " - ", "｜", "|"):
        if sep in t:
            head, tail = t.split(sep, 1)
            if tail.strip() and (not brand or head.strip().lower() == brand.strip().lower() or len(head.strip()) <= 24):
                return tail.strip()
    if brand:
        b = brand.strip()
        if b and t.lower().startswith(b.lower()) and len(t) > len(b) + 1:
            rest = t[len(b) :].lstrip(" ·—-:|：")
            if rest:
                return rest
    return t


def normalize_category(raw_type: str | None, fallback_text: str = "") -> str:
    if raw_type:
        key = str(raw_type).strip().lower().replace(" ", "_").replace("-", "_")
        if key in CATEGORIES:
            return key
        if key in TYPE_TO_CATEGORY:
            return TYPE_TO_CATEGORY[key]
    low = (fallback_text or "").lower()
    if any(k in low for k in ("@keyframes", "transition", "blur-reveal", "crossfade", "淡入", "回弹", "扫光", "漂浮", "动效", "动画", "弹出")):
        return "motion"
    if any(k in low for k in ("palette", "shadow", "dark-mode", "配色", "色板", "灰阶", "阴影", "柔影", "毛玻璃", "强调色")):
        return "color_surface"
    if any(k in low for k in ("font", "typography", "大标题", "字体", "排版", "字距")):
        return "typography"
    if any(k in low for k in ("sidebar", "navbar", "tabbar", "导航", "侧边栏", "顶栏", "底栏")):
        return "navigation"
    if any(k in low for k in ("card", "bento", "polaroid", "sticker", "卡片", "卡面", "盒卡", "贴纸")):
        return "card"
    if any(k in low for k in ("hero", "layout", "grid", "masonry", "左文右图", "首屏", "网格", "分栏")):
        return "layout"
    if any(k in low for k in ("交互", "拖拽", "搜索", "联想", "步进", "选择", "切换", "筛选", "手势", "drawer", "sheet", "command")):
        return "interaction"
    return "component"


def normalize_platform(raw_kind: str | None, url: str | None = None, tags: list[str] | None = None) -> str:
    k = (raw_kind or "").strip().lower()
    if k in PLATFORMS:
        return k
    if k in ("app", "iphone", "ipad", "mobile", "android"):
        return "ios"
    if k in ("mac", "osx", "desktop"):
        return "macos"
    u = (url or "").lower()
    if "mobbin.com" in u:
        return "ios"
    tset = {str(t).lower() for t in (tags or [])}
    if tset & {"macos", "mac", "format:macos"}:
        return "macos"
    if tset & {"ios", "app", "mobile", "format:app"}:
        return "ios"
    return "web"


def normalize_focus(raw_focus: str | None, category: str = "component") -> str:
    f = (raw_focus or "").strip().lower()
    if f in ("interaction", "交互", "ix"):
        return "interaction"
    if f in ("ui", "界面", "visual"):
        return "ui"
    if f in ("both", "兼具"):
        return "both"
    if category in ("motion", "interaction"):
        return "interaction"
    if category in ("color_surface", "typography", "card", "layout"):
        return "ui"
    return "both"


def infer_motion_level(raw: str | None, text: str = "", code: str = "") -> str:
    if raw and str(raw).strip().lower() in MOTION_LEVELS:
        return str(raw).strip().lower()
    blob = f"{text} {code}".lower()
    if any(k in blob for k in ("fan-out", "扇形展开", "marquee", "跑马灯", "parallax", "视差", "rotate3d", "ring-pulse", "光环", "浮动", "float-soft")):
        return "expressive"
    if any(k in blob for k in ("@keyframes", "transition", "cubic-bezier", "animation", "blur", "fade", "spring", "hover", "回弹", "淡入", "弹出", "上浮", "缩放", "动效")):
        return "subtle"
    return "none"


def infer_surface_tone(raw: str | None, text: str = "", code: str = "") -> str:
    if raw and str(raw).strip().lower() in SURFACE_TONES:
        return str(raw).strip().lower()
    blob = f"{text} {code}".lower()
    if "prefers-color-scheme:dark" in blob.replace(" ", "") or "双主题" in blob or "深浅色" in blob:
        return "dual"
    has_dark = any(k in blob for k in ("深蓝底", "深色底", "黑底", "暗色", "#080808", "#0c0c0b", "#09090b", "dark mode", "dark-glow"))
    has_light = any(k in blob for k in ("纯白", "浅灰底", "白底", "浅底", "浅色", "#fafafa", "#ffffff", "#f2f5f7", "background:#fff"))
    if has_dark and has_light:
        return "dual"
    if has_dark:
        return "dark"
    if has_light:
        return "light"
    return "any"
