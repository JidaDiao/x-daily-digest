#!/usr/bin/env python3
"""VPS 独立生产目录冒烟测试（脱离 src/dd_common 与 ../web/ 目录）。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class VpsStandaloneSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vps-smoke-"))
        self.bin_dir = self.tmp / "bin"
        self.www_dir = self.tmp / "www"
        self.etc_dir = self.tmp / "etc"
        self.data_dir = self.tmp / "data"
        self.fav_dir = self.tmp / "favorites"
        for d in (self.bin_dir, self.www_dir, self.www_dir / "themes", self.etc_dir, self.data_dir, self.fav_dir):
            d.mkdir(parents=True, exist_ok=True)

        # 仅复制部署到 VPS /srv/daily/ 的独立脚本，不复制 src/dd_common 与 ../web/
        for name in ("api.py", "build.py", "common.py", "design_collab.py", "design_embed.py", "design_synonyms.py", "design_vault.py", "feed_ranker.py", "learning.py", "prefs.py"):
            shutil.copy2(ROOT / "src" / "daily-portal" / "bin" / name, self.bin_dir / name)
        shutil.copy2(ROOT / "src" / "digests" / "lib" / "pref-summary.py", self.bin_dir / "pref-summary.py")
        shutil.copy2(ROOT / "src" / "daily-portal" / "collectors" / "collect.py", self.bin_dir / "collect.py")
        shutil.copy2(ROOT / "src" / "digests" / "lib" / "score.py", self.bin_dir / "score.py")

        for wname in ("feed.html", "vault.html", "design-stage.js"):
            shutil.copy2(ROOT / "src" / "daily-portal" / "web" / wname, self.www_dir / wname)
        for tp in (ROOT / "src" / "daily-portal" / "web" / "themes").glob("*.json"):
            shutil.copy2(tp, self.www_dir / "themes" / tp.name)
        shutil.copy2(ROOT / "src" / "daily-portal" / "etc" / "sources.yaml", self.etc_dir / "sources.yaml")

        self.db_path = self.data_dir / "prefs.db"
        self.env = {
            **os.environ,
            "DAILY_ROOT": str(self.tmp),
            "DAILY_DATA_DIR": str(self.data_dir),
            "DAILY_SITE_DIR": str(self.tmp / "site"),
            "DAILY_FAV_DIR": str(self.fav_dir),
            "DAILY_WWW_DIR": str(self.www_dir),
            "DAILY_SOURCES_YAML": str(self.etc_dir / "sources.yaml"),
            "PREFS_DB": str(self.db_path),
            "DAILY_SERVE_STATIC": "1",
            "DAILY_API_TOKEN": "vps-smoke-token",
        }
        self.env.pop("PYTHONPATH", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_v52_directory_fallback_without_design_yaml(self):
        import yaml
        catalog = yaml.safe_load((ROOT / "src/design/sources.yaml").read_text())
        expected = {s["url"]: s["source_type"] == "directory" for g in catalog["sources"].values()
                    for s in g.get("apps") or g.get("sites") or [g]}
        probe = """
import json, sys, prefs
for url, directory in json.load(sys.stdin).items():
    assert prefs.is_directory_homepage_url(url) == directory, url
assert prefs.is_directory_homepage_url('https://60fps.design/motion')
assert prefs.is_directory_homepage_url('https://rauno.me/craft')
assert not prefs.is_directory_homepage_url('https://rauno.me/craft/interaction-design')
"""
        proc = subprocess.run([sys.executable, "-c", probe], cwd=self.bin_dir,
                              env={**self.env, "DESIGN_SOURCES_YAML": str(self.tmp / "absent.yaml")},
                              input=json.dumps(expected), text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_standalone_pref_summary_collect_build_and_api(self):
        # 1) 初始化 DB 并灌入测试信号与流条目
        seed_code = (
            "import prefs\n"
            "c = prefs.connect()\n"
            "prefs.add_signal(c, {'source_type':'news','action':'like','item_id':'x:1','title':'好文','author':'dev1','meta':{'reasons':['firsthand']}})\n"
            "prefs.ingest_feed_items(c, [{'item_id':'x:2','channel':'news','source':'x','title':'独立目录测试卡片','url':'https://x.com/dev2/status/2','author':'dev2','base_score':75}])\n"
            "c.close()\n"
        )
        p_seed = subprocess.run([sys.executable, "-c", seed_code], cwd=str(self.bin_dir), env=self.env, capture_output=True, text=True)
        self.assertEqual(p_seed.returncode, 0, p_seed.stdout + p_seed.stderr)

        # 2) pref-summary.py 脱离 dd_common 独立运行
        p_sum = subprocess.run(
            [sys.executable, str(self.bin_dir / "pref-summary.py"), "--local", "--db", str(self.db_path)],
            cwd=str(self.bin_dir), env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(p_sum.returncode, 0, p_sum.stdout + p_sum.stderr)
        sum_doc = json.loads(p_sum.stdout)
        self.assertIn("like_reason_counts", sum_doc)

        # 3) collect.py & score.py 脱离 dd_common 正常加载 sources.yaml 与 prefs
        p_col = subprocess.run(
            [sys.executable, "-c", "import collect, score; y = collect._load_sources_yaml(); assert y.get('ai_feeds'); print('OK')"],
            cwd=str(self.bin_dir), env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(p_col.returncode, 0, p_col.stdout + p_col.stderr)
        self.assertIn("OK", p_col.stdout)

        # 4) build.py 脱离 ../web/ 探测 ../www/feed.html 与 ../www/themes/ 生成 index.html
        p_bld = subprocess.run(
            [sys.executable, str(self.bin_dir / "build.py")],
            cwd=str(self.bin_dir), env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(p_bld.returncode, 0, p_bld.stdout + p_bld.stderr)
        idx_html = (self.www_dir / "index.html").read_text(encoding="utf-8")
        self.assertIn("2026-W50", idx_html)
        self.assertIn("scroll-snap-type", idx_html)
        self.assertNotIn("reason-toast", idx_html)
        self.assertIn(".reason-tray.is-open", idx_html)
        self.assertEqual(idx_html.count('id="new-feed-pill"'), 1)
        self.assertIn('"/api/feed/peek"', idx_html)
        self.assertIn("后台每隔几小时自动收集新料，随时回来刷", idx_html)

        # 5) api.py 在独立目录处理 /api/health, /api/theme/current, /api/feed, /
        api_probe = """
import io, json, api
class S:
    def __init__(self, raw): self._r, self._w = io.BytesIO(raw), io.BytesIO()
    def makefile(self, m, *a, **kw): return self._r if "r" in m else self._w
    def sendall(self, d): self._w.write(d)
    def close(self): pass
class D:
    server_name, server_port = "127.0.0.1", 9090
def req(path):
    raw = f"GET {path} HTTP/1.1\\r\\nHost: 127.0.0.1:9090\\r\\nOrigin: http://127.0.0.1:9090\\r\\nUser-Agent: Mozilla/5.0\\r\\n\\r\\n".encode()
    s = S(raw); api.H(s, ("127.0.0.1", 50001), D())
    hb, _, bb = s._w.getvalue().partition(b"\\r\\n\\r\\n")
    return int(hb.decode().splitlines()[0].split()[1]), bb.decode("utf-8")

c1, b1 = req("/api/health"); assert c1 == 200 and json.loads(b1)["ok"]
c2, b2 = req("/api/theme/current"); th = json.loads(b2); assert c2 == 200 and len(th["themes"]) >= 3
c3, b3 = req("/api/feed?limit=5"); fd = json.loads(b3); assert c3 == 200 and len(fd["items"]) == 1
c4, b4 = req("/"); assert c4 == 200 and "DiaoDaily" in b4
print("API_OK")
"""
        p_api = subprocess.run([sys.executable, "-c", api_probe], cwd=str(self.bin_dir), env=self.env, capture_output=True, text=True)
        self.assertEqual(p_api.returncode, 0, p_api.stdout + p_api.stderr)
        self.assertIn("API_OK", p_api.stdout)


if __name__ == "__main__":
    unittest.main()
