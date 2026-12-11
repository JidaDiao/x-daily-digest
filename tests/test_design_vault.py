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
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(raw, b"FAKE-MP4-BYTES")

        # 非媒体后缀拒绝读取
        c = prefs.connect()
        try:
            dv.upsert_element(c, {
                "element_id": "design:2026-11-25:html-probe", "title": "Probe", "status": "favorite",
                "media": [{"kind": "image", "src": "/design/2026-11-25.html"}],
            }, commit=True)
        finally:
            c.close()
        st, _, _ = _call_api("GET", "/api/design/media/design%3A2026-11-25%3Ahtml-probe/0", token="vault-readonly-token")
        self.assertEqual(st, 404)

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

        # reindex-embed 非法 batch_size 返回 400
        st, _, _ = _call_api("POST", "/api/design/reindex-embed", body={"sync": True, "batch_size": "oops"}, token="admin-secret-token")
        self.assertEqual(st, 400)

    def test_alias_isolation_same_brand_chinese_and_atom_namespace(self):
        c = prefs.connect()
        try:
            for title in ("Linear · 筛选栏", "Linear · 命令面板", "毛玻璃顶栏", "弹簧底部弹窗"):
                dt = "2026-12-01"
                eid = dv.py_design_item_id(dt, title)
                dv.upsert_element(c, {
                    "element_id": eid,
                    "canonical_key": dv.canonical_key_for_entry(dt, title, None),
                    "granularity": "entry",
                    "source_origin": "gh_pages",
                    "title": title,
                    "brand": dv.brand_of(title),
                    "date": dt,
                    "status": "favorite",
                }, aliases=dv.aliases_for_entry(dt, title, item_id=eid), commit=False)
            c.commit()
            rows = c.execute("SELECT element_id, title FROM design_elements WHERE granularity='entry' AND date='2026-12-01'").fetchall()
            self.assertEqual(len(rows), 4)

            p1, p2 = rows[0]["element_id"], rows[1]["element_id"]
            r1 = dv.apply_enrichment(c, [{"element_id": p1, "atoms": [
                {"id": "1", "title": "原子甲", "atom_role": "motion", "design_principle": "p1", "pairs_with": ["中文"]},
                {"id": "中文", "title": "原子乙", "atom_role": "state_cue", "design_principle": "p2"},
            ]}])
            r2 = dv.apply_enrichment(c, [{"element_id": p2, "atoms": [
                {"id": "1", "title": "原子丙", "atom_role": "motion", "design_principle": "p3"},
                {"id": "中文", "title": "原子丁", "atom_role": "state_cue", "design_principle": "p4"},
            ]}])
            c1 = [r["element_id"] for r in c.execute("SELECT element_id FROM design_elements WHERE parent_id=?", (p1,))]
            c2 = [r["element_id"] for r in c.execute("SELECT element_id FROM design_elements WHERE parent_id=?", (p2,))]
            self.assertEqual(len(c1), 2)
            self.assertEqual(len(c2), 2)
            self.assertTrue(set(c1).isdisjoint(set(c2)))
            self.assertEqual(len(r1["touched_ids"]), 3)
            self.assertEqual(len(r2["touched_ids"]), 3)
            first_atom = dv.get_element(c, c1[0])
            self.assertIn(c1[1], first_atom["pairs_with"])
        finally:
            c.close()

    def test_enrichment_preserved_on_backfill_and_repeat_feed_ingest_keeps_atom_fav(self):
        c = prefs.connect()
        try:
            dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"), fav_dir=str(TMP_ROOT / "favorites"))
            dv.apply_enrichment(c, [{
                "element_id": "design:2026-11-25:chatlab-pills",
                "title": "精修胶囊筛选栏",
                "summary": "精修摘要",
                "design_principle": "平铺低选项替代下拉",
                "adapt_notes": "对齐主题主色",
                "avoid_when": "超过 8 项勿用",
                "category": "navigation",
                "motion_level": "expressive",
                "surface_tone": "dark",
            }])
            # 添加 manual 条目与已被 feedback.json 标为 avoid 但残留 favorites 目录的条目
            dv.upsert_element(c, {
                "element_id": "design:2026-11-25:manual-keep",
                "canonical_key": "entry:2026-11-25:url:https://manual.example",
                "source_origin": "manual", "title": "手工保留", "url": "https://manual.example",
                "date": "2026-11-25", "status": "favorite", "explicit_fav": 1, "enriched_by": "manual",
            }, commit=True)
            fb_path = TMP_ROOT / "data" / "feedback.json"
            fb = json.loads(fb_path.read_text(encoding="utf-8"))
            down_slug = dv.legacy_slug("2026-11-25", "OldFav · 已降级卡片")
            fb["2026-11-25|OldFav · 已降级卡片"] = {
                "date": "2026-11-25", "site": "OldFav · 已降级卡片", "url": "https://oldfav.example",
                "rating": 2, "fav": False, "slug": down_slug,
            }
            fb["2026-11-25|ManualOverride"] = {
                "date": "2026-11-25", "site": "手工保留", "url": "https://manual.example",
                "rating": 1, "fav": False,
            }
            fb_path.write_text(json.dumps(fb, ensure_ascii=False), encoding="utf-8")
            (TMP_ROOT / "favorites" / down_slug).mkdir(parents=True, exist_ok=True)
            (TMP_ROOT / "favorites" / down_slug / "meta.json").write_text(
                json.dumps({"site": "OldFav · 已降级卡片", "date": "2026-11-25", "url": "https://oldfav.example"}, ensure_ascii=False),
                encoding="utf-8",
            )

            dv.backfill(c, data_dir=str(TMP_ROOT / "data"), site_dir=str(TMP_ROOT / "site"), fav_dir=str(TMP_ROOT / "favorites"))
            el = dv.get_element(c, "design:2026-11-25:chatlab-pills")
            self.assertEqual(el["title"], "精修胶囊筛选栏")
            self.assertEqual(el["summary"], "精修摘要")
            self.assertEqual(el["design_principle"], "平铺低选项替代下拉")
            self.assertEqual(el["adapt_notes"], "对齐主题主色")
            self.assertEqual(el["avoid_when"], "超过 8 项勿用")
            self.assertEqual(el["category"], "navigation")
            self.assertEqual(el["motion_level"], "expressive")
            self.assertEqual(el["surface_tone"], "dark")
            self.assertEqual(dv.get_element(c, dv.py_design_item_id("2026-11-25", "OldFav · 已降级卡片"))["status"], "avoid")
            self.assertEqual(dv.get_element(c, "design:2026-11-25:manual-keep")["status"], "favorite")

            # 先到 signal fav，再重复 ingest 带 atoms 的 feed 条目，子原子保持 favorite/explicit_fav=1
            prefs.add_signal(c, {"source_type": "design", "action": "fav", "item_id": "design:2026-12-10:early-sig", "occurred_at": "2026-12-10T01:00:00Z"})
            feed_item = {
                "item_id": "design:2026-12-10:early-sig", "title": "Linear · 提前收藏条目", "date": "2026-12-10",
                "url": "https://linear.app/early", "atoms": [{"id": "lift", "title": "轻抬反馈", "atom_role": "motion", "summary": "hover 上浮"}],
            }
            dv.upsert_entry_from_feed(c, feed_item, commit=True)
            dv.upsert_entry_from_feed(c, feed_item, commit=True)
            child = c.execute("SELECT status, explicit_fav FROM design_elements WHERE parent_id='design:2026-12-10:early-sig'").fetchone()
            self.assertEqual(child["status"], "favorite")
            self.assertEqual(child["explicit_fav"], 1)
        finally:
            c.close()

    def test_sync_signal_state_clears_avoid_reason_and_child_pref_fields(self):
        c = prefs.connect()
        try:
            dv.upsert_entry_from_feed(c, {
                "item_id": "design:2026-12-10:sig-card", "title": "Acme · 状态同步卡", "date": "2026-12-10",
                "atoms": [
                    {"id": "active-a", "title": "活跃原子", "atom_role": "motion", "summary": "弹簧"},
                    {"id": "arch-a", "title": "归档原子", "atom_role": "surface", "summary": "旧版", "status": "archived"},
                ],
            }, commit=True)
            prefs.add_signal(c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-10:sig-card", "meta": {"reasons": ["太花哨"]}, "occurred_at": "2026-12-10T01:00:00Z"})
            self.assertEqual(dv.get_element(c, "design:2026-12-10:sig-card")["avoid_reason"], "太花哨")
            prefs.add_signal(c, {"source_type": "design", "action": "dislike", "item_id": "design:2026-12-10:sig-card", "meta": {"reasons": ["卡顿"]}, "occurred_at": "2026-12-10T02:00:00Z"})
            self.assertEqual(dv.get_element(c, "design:2026-12-10:sig-card")["avoid_reason"], "卡顿")
            prefs.add_signal(c, {"source_type": "design", "action": "fav", "item_id": "design:2026-12-10:sig-card", "occurred_at": "2026-12-10T03:00:00Z"})
            self.assertIsNone(dv.get_element(c, "design:2026-12-10:sig-card")["avoid_reason"])
            prefs.add_signal(c, {"source_type": "design", "action": "unfav", "item_id": "design:2026-12-10:sig-card", "occurred_at": "2026-12-10T04:00:00Z"})
            prefs.add_signal(c, {"source_type": "design", "action": "unvote", "item_id": "design:2026-12-10:sig-card", "occurred_at": "2026-12-10T05:00:00Z"})
            active = c.execute("SELECT status, explicit_fav, rating, fav_at FROM design_elements WHERE element_id LIKE '%active-a'").fetchone()
            archived = c.execute("SELECT status FROM design_elements WHERE element_id LIKE '%arch-a'").fetchone()
            self.assertEqual((active["status"], active["explicit_fav"], active["rating"], active["fav_at"]), ("recommended", 0, None, None))
            self.assertEqual(archived["status"], "archived")
        finally:
            c.close()

    def test_ensure_schema_preserves_transaction_and_pattern_prefilter(self):
        c = prefs.connect()
        try:
            c.execute("INSERT INTO design_elements(element_id, canonical_key, granularity, source_origin, title, status, updated_at) VALUES('atom:tx-probe','atom:tx-probe','atom','manual','tx','favorite','2026-12-10T00:00:00Z')")
            self.assertTrue(c.in_transaction)
            dv.ensure_schema(c, commit=False)
            self.assertTrue(c.in_transaction)
            c.rollback()
            self.assertIsNone(dv.get_element(c, "atom:tx-probe"))

            for i in range(64):
                dv.upsert_element(c, {
                    "element_id": f"atom:bulk-{i:02d}", "granularity": "atom", "title": f"普通原子 {i}",
                    "status": "favorite", "explicit_fav": 1, "rating": 5, "date": "2026-12-09",
                }, commit=False)
            dv.upsert_element(c, {
                "element_id": "atom:rare-65", "granularity": "atom", "title": "尾位稀缺模式",
                "status": "favorite", "explicit_fav": 0, "rating": 4, "date": "2026-11-01",
                "patterns": ["rare-pattern"],
            }, commit=False)
            c.commit()
            res = dv.search_elements(c, pattern="rare-pattern", granularity="ATOM", limit=5)
            self.assertEqual([x["element_id"] for x in res["items"]], ["atom:rare-65"])
            empty_res = dv.search_elements(c, pattern="nonexistent-pattern", query="胶囊", limit=5)
            self.assertEqual(empty_res["mode"], "empty")

            # avoid_guardrails 仅纳设计域记忆，排除资讯类 scope='item'（note:x:/note:blog:/note:gh:）
            c.execute("INSERT INTO memories(text, polarity, scope, key, status, source) VALUES('不要用霓虹胶囊','avoid','design','h:design-rule','active','manual')")
            c.execute("INSERT INTO memories(text, polarity, scope, key, status, source) VALUES('设计条目太吵','avoid','item','note:design:2026-12-10:noisy','active','manual')")
            c.execute("INSERT INTO memories(text, polarity, scope, key, status, source) VALUES('不喜欢某胶囊新闻','avoid','item','note:x:12345','active','manual')")
            c.commit()
            rules = dv.catalog(c)["avoid_guardrails"]["manual_rules"]
            self.assertIn("不要用霓虹胶囊", rules)
            self.assertIn("设计条目太吵", rules)
            self.assertNotIn("不喜欢某胶囊新闻", rules)
            av_texts = [a.get("avoid_reason", "") for a in dv.search_elements(c, pattern="nonexistent-pattern", query="胶囊")["avoid_matches"]]
            self.assertIn("不要用霓虹胶囊", av_texts)
            self.assertNotIn("不喜欢某胶囊新闻", av_texts)
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
