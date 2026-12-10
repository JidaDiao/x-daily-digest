#!/usr/bin/env python3
"""Design Vault 核心索引、多源回填、状态同步与 api.py /api/design/* 集成测试。"""
import base64
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "daily-portal" / "bin"))
import design_synonyms as dsyn  # noqa: E402
import design_vault as dv  # noqa: E402

api = None
feed_ranker = None
prefs = None
TMP_ROOT = Path(tempfile.mkdtemp(prefix="diaobao-dvtest-"))

SAMPLE_HTML = """<!doctype html><html><body>
<article class="block design in" id="b-chatlab-pills" data-site="ChatLab · 头像胶囊选择条" data-url="https://chatlab.fun/cn/" data-focus="交互">
<header class="bh"><span class="kind web">Web</span><span class="focus f-ix">交互</span><h2>ChatLab · 头像胶囊选择条</h2><span class="sub">一排头像胶囊，点谁选谁</span></header>
<div class="demo d-chatlab-pills"><button class="pill">A</button><style>.pill{transition:transform .3s cubic-bezier(.34,1.56,.64,1)}</style></div>
<div class="bb"><p class="why">不用下拉菜单，点谁谁就弹起来，其余暗下去。</p><div class="tags"><span class="tag">胶囊选择</span><span class="tag">回弹</span></div>
<details><summary>怎么操作 · 为什么新鲜</summary><dl class="hf"><dt>怎么操作</dt><dd>点一个头像胶囊，它弹起来，其余暗下去</dd><dt>为什么新鲜</dt><dd>选项少时直接平铺替代下拉</dd></dl></details>
<details><summary>关键参数</summary><ul class="params"><li>圆角 999px</li><li>cubic-bezier(.34,1.56,.64,1)</li></ul></details>
<details><summary>可调参数</summary><div class="knobs"><label><strong>时长</strong><input type="range" data-var="--dur" data-unit="ms" value="320"></label></div></details>
<details><summary>关键代码</summary><textarea class="code">.pill.on{transform:translateY(-4px)}</textarea></details>
</div></article>
<article class="block design in" id="b-crumbl-stepper" data-site="Crumbl Cookies · 点心单数量步进器" data-url="https://mobbin.com/screens/5bfb5a06" data-focus="交互">
<header class="bh"><span class="kind app">App</span><span class="focus f-ix">交互</span><h2>Crumbl Cookies · 点心单数量步进器</h2><span class="sub">一行一个 − 0 +</span></header>
<div class="demo d-crumbl-stepper"><video data-b64="assets/2026-11-25/crumbl.mp4.b64" muted loop playsinline preload="metadata"></video><img src="data:image/png;base64,""" + ("A" * 2400) + """"></div>
<div class="bb"><p class="why">行内步进器直接加减数量，底部合计实时更新。</p><div class="tags"><span class="tag">步进器</span><span class="tag">点单</span></div>
<details><summary>关键参数</summary><ul class="params"><li>按钮 36px</li></ul></details>
</div></article>
</body></html>"""


class _MemSock:
    def __init__(self, raw_req: bytes):
        self._r = io.BytesIO(raw_req)
        self._w = io.BytesIO()

    def makefile(self, mode, *a, **kw):
        return self._r if "r" in mode else self._w

    def sendall(self, data: bytes):
        self._w.write(data)

    def close(self):
        pass


class _DummyServer:
    server_name = "127.0.0.1"
    server_port = 9090


def _call_api(method: str, path: str, body=None, token: str | None = None):
    raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    hdrs = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:9090", "Connection: close"]
    if token:
        hdrs.append(f"Authorization: Bearer {token}")
    if body is not None:
        hdrs.append("Content-Type: application/json")
        hdrs.append(f"Content-Length: {len(raw_body)}")
    req = ("\r\n".join(hdrs) + "\r\n\r\n").encode("utf-8") + raw_body
    sock = _MemSock(req)
    api.H(sock, ("127.0.0.1", 54321), _DummyServer())
    resp = sock._w.getvalue()
    head, payload = resp.split(b"\r\n\r\n", 1)
    lines = head.decode("utf-8").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    hmap = {k.lower(): v.strip() for line in lines[1:] if ":" in line for k, v in [line.split(":", 1)]}
    return status, hmap, payload


class DesignVaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global api, feed_ranker, prefs
        import api as _api  # noqa: E402
        import feed_ranker as _fr  # noqa: E402
        import prefs as _prefs  # noqa: E402
        api, feed_ranker, prefs = _api, _fr, _prefs
        cls._saved_env = {k: os.environ.get(k) for k in ("PREFS_DB", "DAILY_DATA_DIR", "DAILY_SITE_DIR", "DAILY_FAV_DIR", "DAILY_API_TOKEN", "DAILY_VAULT_TOKEN", "DAILY_EMBED_BASE_URL", "DAILY_EMBED_MODEL", "DAILY_VAULT_ALLOW_USAGE")}
        cls._saved_attrs = (prefs.DB, api.DATA, api.SITE, api.FAV, api.TOKEN, api.VAULT_TOKEN)
        (TMP_ROOT / "data").mkdir(parents=True, exist_ok=True)
        (TMP_ROOT / "site" / "design" / "assets" / "2026-11-25").mkdir(parents=True, exist_ok=True)
        (TMP_ROOT / "favorites" / "lib-antigravity-featured").mkdir(parents=True, exist_ok=True)
        dbp = str(TMP_ROOT / "data" / "prefs.db")
        os.environ.update({
            "PREFS_DB": dbp,
            "DAILY_DATA_DIR": str(TMP_ROOT / "data"),
            "DAILY_SITE_DIR": str(TMP_ROOT / "site"),
            "DAILY_FAV_DIR": str(TMP_ROOT / "favorites"),
            "DAILY_API_TOKEN": "admin-secret-token",
            "DAILY_VAULT_TOKEN": "vault-readonly-token",
            "DAILY_EMBED_BASE_URL": "",
            "DAILY_EMBED_MODEL": "",
        })
        prefs.DB = dbp
        api.DATA = str(TMP_ROOT / "data")
        api.SITE = str(TMP_ROOT / "site")
        api.FAV = str(TMP_ROOT / "favorites")
        api.TOKEN = "admin-secret-token"
        api.VAULT_TOKEN = "vault-readonly-token"

    @classmethod
    def tearDownClass(cls):
        prefs.DB, api.DATA, api.SITE, api.FAV, api.TOKEN, api.VAULT_TOKEN = cls._saved_attrs
        for k, v in cls._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(TMP_ROOT, ignore_errors=True)

    def setUp(self):
        api.TOKEN = "admin-secret-token"
        api.VAULT_TOKEN = "vault-readonly-token"
        api.HITS.clear()
        os.environ["DAILY_VAULT_ALLOW_USAGE"] = "1"
        dbp = TMP_ROOT / "data" / "prefs.db"
        if dbp.exists():
            dbp.unlink()
        prefs._INITIALIZED_DBS.clear()
        # 写入测试静态页、b64 视频与 v1 JSON
        (TMP_ROOT / "site" / "design" / "2026-11-25.html").write_text(SAMPLE_HTML, encoding="utf-8")
        (TMP_ROOT / "site" / "design" / "assets" / "2026-11-25" / "crumbl.mp4.b64").write_text(
            base64.b64encode(b"FAKE-MP4-BYTES").decode("ascii"), encoding="utf-8"
        )
        (TMP_ROOT / "data" / "design-tokens.json").write_text(json.dumps({
            "tokens": [
                {"id": "things-soft-shadow", "source": "Things", "url": "https://culturedcode.com/things/", "type": "surface", "title": "三层柔影卡片", "description": "三层叠加柔和阴影，圆角 1em，很 Mac。", "css": ".soft-card{box-shadow:0 2px 4px rgba(0,0,0,.1),0 8px 32px rgba(0,0,0,.1)}", "tags": ["阴影", "卡片"], "status": "favorite", "favorite": True},
                {"id": "on-search-suggest", "source": "On", "url": "https://mobbin.com", "type": "interaction", "title": "空搜索推荐词胶囊", "description": "空搜索框先给灰底推荐词胶囊，输入后切纯文字联想并显示数量。", "css": ".sugg{border-radius:999px}", "tags": ["搜索", "联想"], "status": "favorite", "favorite": True},
                {"id": "jomo-flashy-login", "source": "Jomo", "url": "https://mobbin.com/screens/jomo", "type": "animation", "title": "花哨炫光胶囊登录", "description": "过度闪烁的彩虹胶囊按钮登录页。", "css": ".glow{animation:spin 1s infinite}", "tags": ["胶囊", "登录", "花哨"], "status": "avoid", "avoid_reason": "太花哨/太AI"},
                {"id": "rec-only-pill", "source": "Plain", "url": "https://plain.com", "type": "palette", "title": "候选灰阶胶囊", "description": "未打分的候选胶囊配色。", "tags": ["胶囊"], "status": "recommended"},
            ]
        }, ensure_ascii=False), encoding="utf-8")
        (TMP_ROOT / "data" / "library.json").write_text(json.dumps([
            {
                "date": "2026-11-26", "site": "Antigravity", "url": "https://antigravity.google",
                "rating": 4, "fav": True, "library": True, "slug": "lib-antigravity-featured",
                "notes": "应用内插件市场 Featured 轮播：左侧图标光环高亮，右侧详情交叉淡入淡出。",
                "tokens": [
                    {"id": "antigravity-featured-ring", "title": "选中光环逐个扫过图标", "description": "蓝色发光圆环轮换指示焦点。", "css": ".is-featured{outline:2px solid #5b8cff}", "status": "favorite"},
                    {"id": "antigravity-featured-crossfade", "title": "详情面板交叉淡入淡出", "description": "旧内容淡出新内容淡入保留短暂重叠。", "css": "@keyframes xfade{from{opacity:0}to{opacity:1}}", "status": "favorite"},
                ],
            }
        ], ensure_ascii=False), encoding="utf-8")
        (TMP_ROOT / "data" / "feedback.json").write_text(json.dumps({
            "2026-11-25|ChatLab · 头像胶囊选择条": {
                "date": "2026-11-25", "site": "ChatLab · 头像胶囊选择条", "url": "https://chatlab.fun/cn/",
                "rating": 5, "fav": True, "ts": "2026-11-25T10:00:00Z", "slug": dv.legacy_slug("2026-11-25", "ChatLab · 头像胶囊选择条"),
            },
            "2026-11-25|Crumbl Cookies · 点心单数量步进器": {
                "date": "2026-11-25", "site": "Crumbl Cookies · 点心单数量步进器", "url": "https://mobbin.com/screens/5bfb5a06",
                "rating": 4, "fav": True, "ts": "2026-11-25T10:05:00Z", "slug": dv.legacy_slug("2026-11-25", "Crumbl Cookies · 点心单数量步进器"),
            },
        }, ensure_ascii=False), encoding="utf-8")

    def test_category_normalization(self):
        self.assertEqual(dsyn.normalize_category("animation"), "motion")
        self.assertEqual(dsyn.normalize_category("palette"), "color_surface")
        self.assertEqual(dsyn.normalize_category("surface"), "color_surface")
        self.assertEqual(dsyn.normalize_category("text"), "typography")
        self.assertEqual(dsyn.normalize_category("nav"), "navigation")
        self.assertEqual(dsyn.normalize_category("button"), "component")
        self.assertEqual(dsyn.normalize_category("progress"), "interaction")

    def test_backfill_idempotent_aliases_and_html_parsing(self):
        c = prefs.connect()
        try:
            self.assertEqual(json.loads(c.execute("SELECT v FROM config WHERE k='schema_version'").fetchone()[0]), 7)
            s1 = dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"), fav_dir=str(TMP_ROOT / "favorites"))
            n1 = c.execute("SELECT count(*) FROM design_elements").fetchone()[0]
            s2 = dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"), fav_dir=str(TMP_ROOT / "favorites"))
            n2 = c.execute("SELECT count(*) FROM design_elements").fetchone()[0]
            self.assertEqual(s1["pages"], 1)
            self.assertEqual(s2["pages"], 1)
            self.assertEqual(n1, n2)
            # 3 entry (chatlab, crumbl, antigravity) + 6 atom (4 design-tokens + 2 antigravity) = 9
            self.assertEqual(n1, 9)

            # 三套 ID 别名均指向同一 ChatLab entry，且保留 code/knobs/how/fresh
            py_id = dv.py_design_item_id("2026-11-25", "ChatLab · 头像胶囊选择条")
            js_id = dv.js_design_item_id("2026-11-25", "ChatLab · 头像胶囊选择条")
            e_block = dv.get_element(c, "design:2026-11-25:chatlab-pills")
            e_py = dv.get_element(c, py_id)
            e_js = dv.get_element(c, js_id)
            self.assertIsNotNone(e_block)
            self.assertEqual(e_block["element_id"], e_py["element_id"])
            self.assertEqual(e_block["element_id"], e_js["element_id"])
            self.assertIn(".pill.on", e_block["code"])
            self.assertEqual(len(e_block["knobs"]), 1)
            self.assertNotIn("demo_html", e_block)
            e_demo = dv.get_element(c, py_id, include_demo=True)
            self.assertIn('class="pill"', e_demo["demo_html"])

            # App 条目剥离超大 inline data:image base64
            crumbl = dv.get_element(c, "design:2026-11-25:crumbl-stepper", include_demo=True)
            self.assertEqual(crumbl["platform"], "ios")
            self.assertFalse(crumbl["demo_html"])
            self.assertEqual(crumbl["media"][0]["encoded"], "b64")

            # 历史 token:* 别名兼容 & 父子上下文还原
            tok = dv.get_element(c, "token:antigravity-featured-ring")
            self.assertEqual(tok["element_id"], "atom:antigravity-featured-ring")
            self.assertEqual(tok["granularity"], "atom")
            self.assertEqual(tok["parent"]["element_id"], "design:lib-antigravity-featured")
            self.assertEqual(tok["pairs_with_details"][0]["element_id"], "atom:antigravity-featured-crossfade")
        finally:
            c.close()

    def test_chinese_bigram_synonym_search_and_avoid_isolation(self):
        c = prefs.connect()
        try:
            dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"))
            # 2 字中文召回且隔离 avoid 与 recommended
            r_pill = dv.search_elements(c, query="胶囊")
            ids = [x["element_id"] for x in r_pill["items"]]
            self.assertIn("design:2026-11-25:chatlab-pills", ids)
            self.assertNotIn("atom:jomo-flashy-login", ids)
            self.assertNotIn("atom:rec-only-pill", ids)
            av_ids = [x["element_id"] for x in r_pill["avoid_matches"]]
            self.assertIn("atom:jomo-flashy-login", av_ids)

            # include_recommended=True 放开未打分候选，仍排除 avoid
            r_inc = dv.search_elements(c, query="胶囊", include_recommended=True)
            inc_ids = [x["element_id"] for x in r_inc["items"]]
            self.assertIn("atom:rec-only-pill", inc_ids)
            self.assertNotIn("atom:jomo-flashy-login", inc_ids)

            # 2 字中文：阴影 / 步进
            self.assertEqual(dv.search_elements(c, query="阴影")["items"][0]["element_id"], "atom:things-soft-shadow")
            self.assertEqual(dv.search_elements(c, query="步进")["items"][0]["element_id"], "design:2026-11-25:crumbl-stepper")

            # 英文 UI 术语跨语种命中中文收藏
            self.assertIn("design:2026-11-25:crumbl-stepper", [x["element_id"] for x in dv.search_elements(c, query="stepper")["items"]])
            self.assertIn("design:2026-11-25:chatlab-pills", [x["element_id"] for x in dv.search_elements(c, query="pill selector")["items"]])
            self.assertIn("atom:on-search-suggest", [x["element_id"] for x in dv.search_elements(c, query="empty search")["items"]])
        finally:
            c.close()

    def test_enrichment_atom_limits_and_parent_collapse(self):
        c = prefs.connect()
        try:
            dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"))
            unen = dv.list_unenriched(c, limit=20)
            self.assertTrue(all(x["status"] in ("favorite", "avoid") for x in unen))

            # 超出 4 个原子件或 0 个应抛 ValueError
            with self.assertRaises(ValueError):
                dv.apply_enrichment(c, [{"element_id": "design:2026-11-25:chatlab-pills", "atoms": []}])
            too_many = [{"title": f"a{i}", "atom_role": "motion", "design_principle": "p"} for i in range(5)]
            with self.assertRaises(ValueError):
                dv.apply_enrichment(c, [{"element_id": "design:2026-11-25:chatlab-pills", "atoms": too_many}])
            with self.assertRaises(ValueError):
                dv.apply_enrichment(c, [{"element_id": "design:2026-11-25:chatlab-pills", "atoms": [{"title": "x", "atom_role": "bad_role", "design_principle": "p"}]}])

            # 合法写入 4 个原子件 + retrieval_queries，检索受 max_per_parent=2 折叠
            atoms = [
                {"id": "cl-1", "title": "横向平铺筛选机制", "atom_role": "affordance", "design_principle": "低选项直接平铺替代下拉筛选"},
                {"id": "cl-2", "title": "弹簧上浮筛选反馈", "atom_role": "motion", "design_principle": "筛选选中项轻盈回弹上浮"},
                {"id": "cl-3", "title": "兄弟项暗化筛选焦点", "atom_role": "state_cue", "design_principle": "筛选时其余未选项暗化"},
                {"id": "cl-4", "title": "单焦点筛选状态同步", "atom_role": "choreography", "design_principle": "筛选栏一次仅移动一个焦点"},
            ]
            res = dv.apply_enrichment(c, [{
                "element_id": "design:2026-11-25:chatlab-pills",
                "patterns": ["pill-selector"],
                "retrieval_queries": ["inline filter bar replacing dropdown", "低选项横向平铺筛选"],
                "atoms": atoms,
            }])
            self.assertEqual(res["atoms_written"], 4)
            sr = dv.search_elements(c, query="筛选", granularity="atom", max_per_parent=2, limit=6)
            same_parent = [x for x in sr["items"] if x["parent_id"] == "design:2026-11-25:chatlab-pills"]
            self.assertEqual(len(same_parent), 2)
        finally:
            c.close()

    def test_live_ingest_signal_sync_and_four_to_three_star_bugfix(self):
        c = prefs.connect()
        try:
            prefs.ingest_feed_items(c, [{
                "item_id": "design:2026-12-10:raycast-cmd",
                "channel": "design", "source": "design", "kind": "macOS", "focus": "交互",
                "title": "Raycast · 命令面板", "why": "键盘流极速指令检索",
                "url": "https://raycast.com", "tags": ["command-palette", "kbd"],
                "payload": {"code": ".cmd{backdrop-filter:blur(16px)}", "how": "Cmd+K 打开"},
                "date": "2026-12-10",
            }])
            # items.summary 同步修复 why 兜底
            it_row = c.execute("SELECT summary FROM items WHERE item_id='design:2026-12-10:raycast-cmd'").fetchone()
            self.assertIn("键盘流", it_row["summary"])

            # 4★ 隐式收藏 -> 改评 3★ 应同时从 feed_ranker.list_favorites 与 design_elements(favorite) 退出
            prefs.add_signal(c, {"source_type": "design", "action": "rate", "value": 4, "item_id": "design:2026-12-10:raycast-cmd", "occurred_at": "2026-12-10T01:00:00Z"})
            self.assertEqual(dv.get_element(c, "design:2026-12-10:raycast-cmd")["status"], "favorite")
            self.assertEqual([x["item_id"] for x in feed_ranker.list_favorites(c, channel="design")], ["design:2026-12-10:raycast-cmd"])

            prefs.add_signal(c, {"source_type": "design", "action": "rate", "value": 3, "item_id": "design:2026-12-10:raycast-cmd", "occurred_at": "2026-12-10T02:00:00Z"})
            self.assertEqual(dv.get_element(c, "design:2026-12-10:raycast-cmd")["status"], "recommended")
            self.assertEqual(feed_ranker.list_favorites(c, channel="design"), [])

            # 显式 fav 后评 3★ 保持收藏；写短评后可检索到短评词
            prefs.add_signal(c, {"source_type": "design", "action": "fav", "item_id": "design:2026-12-10:raycast-cmd", "occurred_at": "2026-12-10T03:00:00Z"})
            prefs.add_signal(c, {"source_type": "design", "action": "rate", "value": 3, "item_id": "design:2026-12-10:raycast-cmd", "occurred_at": "2026-12-10T04:00:00Z"})
            prefs.add_signal(c, {"source_type": "design", "action": "comment", "note": "适合提示词快捷启动器", "item_id": "design:2026-12-10:raycast-cmd", "occurred_at": "2026-12-10T05:00:00Z"})
            self.assertEqual(dv.get_element(c, "design:2026-12-10:raycast-cmd")["status"], "favorite")
            self.assertIn("design:2026-12-10:raycast-cmd", [x["element_id"] for x in dv.search_elements(c, query="启动器")["items"]])
        finally:
            c.close()

    def test_api_design_endpoints_and_token_isolation(self):
        c = prefs.connect()
        try:
            dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"))
        finally:
            c.close()

        # 未鉴权拒绝
        st, _, _ = _call_api("GET", "/api/design/catalog")
        self.assertEqual(st, 401)

        # 只读 token 可读 catalog / search / match / element / media / export / usage
        st, _, raw = _call_api("GET", "/api/design/catalog", token="vault-readonly-token")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(json.loads(raw)["favorites"]["total"], 6)

        st, _, raw = _call_api("POST", "/api/design/search", body={"intent_query": "pill selector", "platform": "web"}, token="vault-readonly-token")
        self.assertEqual(st, 200)
        self.assertIn("design:2026-11-25:chatlab-pills", [x["element_id"] for x in json.loads(raw)["items"]])

        st, _, raw = _call_api("POST", "/api/design/match", body={"goal": "prompt page", "platform": "web", "slots": [{"slot": "filter", "query": "胶囊"}, {"slot": "card", "query": "阴影"}]}, token="vault-readonly-token")
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(raw)["slots"]), 2)

        st, _, raw = _call_api("GET", "/api/design/elements/token%3Athings-soft-shadow", token="vault-readonly-token")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["element_id"], "atom:things-soft-shadow")

        # .mp4.b64 自动解码返回 video/mp4
        st, hdrs, raw = _call_api("GET", "/api/design/media/design%3A2026-11-25%3Acrumbl-stepper/0", token="vault-readonly-token")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("content-type"), "video/mp4")
        self.assertEqual(raw, b"FAKE-MP4-BYTES")

        # usage 开关校验
        st, _, raw = _call_api("POST", "/api/design/usage", body={"element_id": "atom:things-soft-shadow", "project": "demo", "feature": "card"}, token="vault-readonly-token")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["usage_count"], 1)
        os.environ["DAILY_VAULT_ALLOW_USAGE"] = "0"
        st, _, _ = _call_api("POST", "/api/design/usage", body={"element_id": "atom:things-soft-shadow", "project": "demo", "feature": "card"}, token="vault-readonly-token")
        self.assertEqual(st, 403)

        # 只读 token 访问写端点 / unenriched 一律 401
        for method, path, body in (
            ("GET", "/api/design/elements/unenriched", None),
            ("POST", "/api/design/elements", {"title": "Manual Card"}),
            ("POST", "/api/design/elements/enrich", {"updates": []}),
            ("POST", "/api/design/reindex-embed", {}),
        ):
            st, _, _ = _call_api(method, path, body=body, token="vault-readonly-token")
            self.assertEqual(st, 401, f"{method} {path} should reject read-only token")

        # 完整 admin token 可手工入库并访问 unenriched
        st, _, raw = _call_api("POST", "/api/design/elements", body={"title": "Custom HUD Toast", "platform": "macos", "summary": "轻提示"}, token="admin-secret-token")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["ok"])
        st, _, _ = _call_api("GET", "/api/design/elements/unenriched", token="admin-secret-token")
        self.assertEqual(st, 200)


if __name__ == "__main__":
    unittest.main()
