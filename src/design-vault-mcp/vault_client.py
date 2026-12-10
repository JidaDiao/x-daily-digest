#!/usr/bin/env python3
"""Design Vault 极薄客户端（默认 remote 直连 VPS HTTPS API，无本地模型或 DB 同步）。

也保留 local SQLite 模式供离线单元测试与本地快照干跑。
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

_DEFAULT_MEDIA_DIR = os.path.expanduser("~/.cache/diaodaily/media")
_BIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "daily-portal", "bin"))
_ALLOWED_MEDIA_EXTS = (".mp4", ".webm", ".mov", ".webp", ".png", ".jpg", ".jpeg", ".gif", ".mp4.b64", ".webm.b64")


def _decode_json(raw: bytes) -> dict:
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        return {"error": raw.decode("utf-8", errors="replace")[:300]}


def _safe_dir_name(element_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", (element_id or "item").strip())[:100].strip("._") or "item"


def _ext_for_mime(ctype: str, fallback: str = ".bin") -> str:
    base = (ctype or "").split(";", 1)[0].strip().lower()
    mapping = {
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "image/webp": ".webp",
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/gif": ".gif",
        "image/svg+xml": ".svg",
    }
    if base in mapping:
        return mapping[base]
    return mimetypes.guess_extension(base) or fallback


def _extract_keyframes(video_path: str, out_dir: str, prefix: str) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not os.path.isfile(video_path):
        return []
    duration = 3.0
    if ffprobe:
        try:
            pr = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", video_path],
                capture_output=True, text=True, timeout=10,
            )
            if pr.returncode == 0:
                duration = max(0.3, float(pr.stdout.strip()))
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
    stamps = [round(duration * r, 2) for r in (0.1, 0.5, 0.88)]
    frames: list[str] = []
    for i, ts in enumerate(stamps, start=1):
        out_p = os.path.join(out_dir, f"{prefix}-kf{i}.webp")
        if os.path.isfile(out_p) and os.path.getsize(out_p) > 0:
            frames.append(out_p)
            continue
        fd, tmp_p = tempfile.mkstemp(dir=out_dir, prefix=f".{prefix}-kf{i}-", suffix=".webp")
        os.close(fd)
        try:
            cmd = [ffmpeg, "-y", "-v", "error", "-ss", str(ts), "-i", video_path, "-frames:v", "1", "-vf", "scale='min(480,iw)':-2", "-f", "webp", tmp_p]
            rr = subprocess.run(cmd, capture_output=True, timeout=15)
            if rr.returncode == 0 and os.path.isfile(tmp_p) and os.path.getsize(tmp_p) > 0:
                os.replace(tmp_p, out_p)
                frames.append(out_p)
        except (subprocess.TimeoutExpired, OSError):
            pass
        finally:
            if os.path.exists(tmp_p):
                try:
                    os.unlink(tmp_p)
                except OSError:
                    pass
    return frames


def _safe_under(root_dir: str, rel: str) -> str | None:
    if not root_dir or not rel or ".." in rel or "\x00" in rel:
        return None
    real_root = os.path.realpath(root_dir)
    real_cand = os.path.realpath(os.path.join(real_root, rel.lstrip("/")))
    if real_cand != real_root and real_cand.startswith(real_root + os.sep) and os.path.isfile(real_cand):
        return real_cand
    return None


class VaultClient:
    def __init__(
        self,
        mode: str | None = None,
        base_url: str | None = None,
        token: str | None = None,
        db_path: str | None = None,
        media_dir: str | None = None,
        site_dir: str | None = None,
        fav_dir: str | None = None,
        timeout: float = 15.0,
        opener=None,
    ):
        env_url = (os.environ.get("DESIGN_VAULT_URL") or "").strip()
        env_db = (os.environ.get("DESIGN_VAULT_DB") or "").strip()
        env_mode = (os.environ.get("DESIGN_VAULT_MODE") or "").strip().lower()
        self.db_path = db_path or env_db
        self.base_url = (base_url or env_url or "https://daily.jidadiao.fun").rstrip("/")
        if mode:
            self.mode = mode.strip().lower()
        elif env_mode in ("remote", "local"):
            self.mode = env_mode
        elif self.db_path and not (base_url or env_url):
            self.mode = "local"
        else:
            self.mode = "remote"
        self.token = (token if token is not None else (os.environ.get("DESIGN_VAULT_TOKEN") or os.environ.get("DAILY_VAULT_TOKEN") or "")).strip()
        self.media_dir = os.path.expanduser(media_dir or os.environ.get("DESIGN_VAULT_MEDIA_DIR") or _DEFAULT_MEDIA_DIR)
        self.site_dir = site_dir or os.environ.get("DAILY_SITE_DIR", "")
        self.fav_dir = fav_dir or os.environ.get("DAILY_FAV_DIR", "")
        self.timeout = float(timeout)
        self._opener = opener or urllib.request.urlopen
        self._dv = None

    def _vault_mod(self):
        if self._dv is None:
            if _BIN_DIR not in sys.path:
                sys.path.insert(0, _BIN_DIR)
            import design_vault  # noqa: E402
            self._dv = design_vault
        return self._dv

    def _connect_local(self) -> sqlite3.Connection:
        if not self.db_path:
            raise ValueError("DESIGN_VAULT_DB is required in local mode")
        c = sqlite3.connect(self.db_path, timeout=10)
        c.row_factory = sqlite3.Row
        self._vault_mod().ensure_schema(c, commit=True)
        return c

    def _request_raw(self, method: str, path: str, body: dict | None = None) -> tuple[int, str, bytes]:
        url = self.base_url + path
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                ctype = resp.headers.get("Content-Type", "application/octet-stream") if getattr(resp, "headers", None) else "application/json"
                return int(getattr(resp, "status", 200)), ctype, resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return int(e.code), e.headers.get("Content-Type", "application/json") if e.headers else "application/json", e.read()

    def _request_json(self, method: str, path: str, body: dict | None = None) -> dict:
        code, _ctype, raw = self._request_raw(method, path, body=body)
        doc = _decode_json(raw)
        if code >= 400:
            raise RuntimeError(f"HTTP {code}: {doc.get('error', doc)}")
        return doc

    def get_catalog(self, platform: str | None = None) -> dict:
        if self.mode == "local":
            c = self._connect_local()
            try:
                return self._vault_mod().catalog(c, platform=platform)
            finally:
                c.close()
        qs = f"?platform={urllib.parse.quote(platform)}" if platform else ""
        return self._request_json("GET", f"/api/design/catalog{qs}")

    def search(
        self,
        query: str = "",
        intent_query: str = "",
        mechanism_query: str = "",
        vibe_query: str = "",
        weight_preset: str = "auto",
        diversity: float = 0.28,
        platform: str | None = None,
        category: str | None = None,
        atom_role: str | None = None,
        pattern: str | None = None,
        focus: str | None = None,
        motion_level: str | None = None,
        surface_tone: str | None = None,
        granularity: str = "all",
        has_code: bool | None = None,
        include_recommended: bool = False,
        max_per_parent: int = 2,
        limit: int = 6,
    ) -> dict:
        payload = {
            "query": query,
            "intent_query": intent_query,
            "mechanism_query": mechanism_query,
            "vibe_query": vibe_query,
            "weight_preset": weight_preset,
            "diversity": diversity,
            "platform": platform,
            "category": category,
            "atom_role": atom_role,
            "pattern": pattern,
            "focus": focus,
            "motion_level": motion_level,
            "surface_tone": surface_tone,
            "granularity": granularity,
            "has_code": has_code,
            "include_recommended": include_recommended,
            "max_per_parent": max_per_parent,
            "limit": limit,
        }
        if self.mode == "local":
            c = self._connect_local()
            try:
                return self._vault_mod().search_elements(c, **payload)
            finally:
                c.close()
        return self._request_json("POST", "/api/design/search", body={k: v for k, v in payload.items() if v is not None and v != ""})

    def match_slots(
        self,
        goal: str,
        platform: str,
        slots: list[dict],
        surface_tone: str | None = None,
        motion_level: str | None = None,
        diversity: float = 0.28,
        include_recommended: bool = False,
        limit_per_slot: int = 3,
    ) -> dict:
        payload = {
            "goal": goal,
            "platform": platform,
            "slots": slots,
            "surface_tone": surface_tone,
            "motion_level": motion_level,
            "diversity": diversity,
            "include_recommended": include_recommended,
            "limit_per_slot": limit_per_slot,
        }
        if self.mode == "local":
            c = self._connect_local()
            try:
                return self._vault_mod().match_slots(c, **payload)
            finally:
                c.close()
        return self._request_json("POST", "/api/design/match", body={k: v for k, v in payload.items() if v is not None})

    def _materialize_media(self, detail: dict) -> list[dict]:
        media = detail.get("media") or ((detail.get("parent") or {}).get("media") or [])
        if not media:
            return []
        eid = detail["element_id"]
        out_dir = os.path.join(self.media_dir, _safe_dir_name(eid))
        os.makedirs(out_dir, exist_ok=True)
        saved: list[dict] = []
        for idx, entry in enumerate(media[:4]):
            if entry.get("inline"):
                continue
            raw_bytes: bytes | None = None
            ctype = ""
            if self.mode == "local":
                fp = None
                if entry.get("fav_file") and self.fav_dir:
                    fp = _safe_under(self.fav_dir, str(entry["fav_file"]))
                src = str(entry.get("src") or "")
                if not fp and src.startswith("/favorites/") and self.fav_dir:
                    fp = _safe_under(self.fav_dir, src[len("/favorites/"):])
                if not fp and src.startswith("/design/") and self.site_dir:
                    fp = _safe_under(os.path.join(self.site_dir, "design"), src[len("/design/"):])
                if not fp or not fp.lower().endswith(_ALLOWED_MEDIA_EXTS):
                    continue
                with open(fp, "rb") as mf:
                    buf = mf.read()
                is_b64 = fp.lower().endswith(".b64") or entry.get("encoded") == "b64"
                if is_b64:
                    st = buf.strip()
                    if st.startswith(b"data:") and b"," in st[:120]:
                        st = st.split(b",", 1)[1]
                    raw_bytes = base64.b64decode(st)
                    guess_name = fp[:-4] if fp.lower().endswith(".b64") else fp + ".mp4"
                else:
                    raw_bytes = buf
                    guess_name = fp
                ctype = mimetypes.guess_type(guess_name)[0] or ("video/mp4" if is_b64 else "application/octet-stream")
            else:
                quoted = urllib.parse.quote(eid, safe="")
                code, ctype, raw_bytes = self._request_raw("GET", f"/api/design/media/{quoted}/{idx}")
                if code != 200 or not raw_bytes:
                    continue
            ext = _ext_for_mime(ctype, ".mp4" if entry.get("kind") == "video" else ".webp")
            dest = os.path.join(out_dir, f"media-{idx}{ext}")
            fd, tmp = tempfile.mkstemp(dir=out_dir, prefix=f".media-{idx}-", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as wf:
                    wf.write(raw_bytes)
                os.replace(tmp, dest)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            rec: dict = {"index": idx, "kind": entry.get("kind") or ("video" if ext in (".mp4", ".webm") else "image"), "path": dest}
            if rec["kind"] == "video":
                kfs = _extract_keyframes(dest, out_dir, f"media-{idx}")
                if kfs:
                    rec["keyframes"] = kfs
            saved.append(rec)
        return saved

    def get_element(self, element_id: str, include_demo: bool = False, download_media: bool = False) -> dict:
        if self.mode == "local":
            c = self._connect_local()
            try:
                el = self._vault_mod().get_element(c, element_id, include_demo=include_demo)
            finally:
                c.close()
            if not el:
                raise RuntimeError(f"not found: {element_id}")
        else:
            quoted = urllib.parse.quote(element_id.strip(), safe="")
            qs = "?include_demo=1" if include_demo else ""
            el = self._request_json("GET", f"/api/design/elements/{quoted}{qs}")
        if download_media:
            el["local_media"] = self._materialize_media(el)
        return el

    def record_usage(self, element_id: str, project: str, feature: str, note: str | None = None) -> dict:
        if self.mode == "local":
            c = self._connect_local()
            try:
                return self._vault_mod().record_usage(c, element_id, project, feature, note=note)
            finally:
                c.close()
        code, _ctype, raw = self._request_raw(
            "POST",
            "/api/design/usage",
            body={"element_id": element_id, "project": project, "feature": feature, **({"note": note} if note else {})},
        )
        doc = _decode_json(raw)
        if code == 403:
            return {"ok": False, "skipped": True, "reason": doc.get("error", "disabled")}
        if code >= 400:
            raise RuntimeError(f"HTTP {code}: {doc.get('error', doc)}")
        return doc


def format_taste_markdown(cat: dict) -> str:
    fav = cat.get("favorites") or {}
    av = cat.get("avoid_guardrails") or {}
    lines = [
        "# Design Vault · 个人设计品味与红线",
        "",
        f"- 有效收藏总量：{fav.get('total', 0)}（{', '.join(f'{k}:{v}' for k, v in (fav.get('by_granularity') or {}).items()) or '暂无'}）",
        f"- 平台分布：{', '.join(f'{k}:{v}' for k, v in (fav.get('by_platform') or {}).items()) or '暂无'}",
        f"- 动效倾向：{', '.join(f'{k}:{v}' for k, v in (fav.get('by_motion_level') or {}).items()) or '暂无'}",
        f"- 底色倾向：{', '.join(f'{k}:{v}' for k, v in (fav.get('by_surface_tone') or {}).items()) or '暂无'}",
        "",
        "## 高频偏爱标签",
        ", ".join(f"`{k}` ({v})" for k, v in (fav.get("top_tags") or [])[:15]) or "（暂无）",
        "",
        "## 明确回避（Avoid Guardrails）",
    ]
    for r in av.get("manual_rules") or []:
        lines.append(f"- [规则] {r}")
    for el in av.get("elements") or []:
        lines.append(f"- [低分] **{el.get('title')}** (`{el.get('element_id')}`)：{el.get('avoid_reason')}")
    if not (av.get("manual_rules") or av.get("elements")):
        lines.append("- （暂无记录）")
    return "\n".join(lines) + "\n"


def format_catalog_markdown(cat: dict) -> str:
    fav = cat.get("favorites") or {}
    emb = cat.get("embedding") or {}
    emb_line = (
        f"已启用 {emb.get('model')} ({emb.get('covered_elements', 0)} 条 / {emb.get('vectors', 0)} 向量)"
        if emb.get("enabled")
        else "未启用（纯 FTS5 词法模式）"
    )
    lines = [
        "# Design Vault · 类目与模式索引",
        "",
        f"- 状态总计：{cat.get('counts_by_status')}",
        f"- 服务端向量状态：{emb_line}",
        "",
        "## 分类分布（8 标准类）",
    ]
    for k, v in (fav.get("by_category") or {}).items():
        lines.append(f"- `{k}`: {v}")
    roles = fav.get("by_atom_role") or {}
    if roles:
        lines += ["", "## 原子件设计角色（atom_role）"]
        for k, v in roles.items():
            lines.append(f"- `{k}`: {v}")
    pats = fav.get("top_patterns") or []
    lines += ["", "## 高频 Patterns", ", ".join(f"`{k}` ({v})" for k, v in pats) or "（待补标）"]
    return "\n".join(lines) + "\n"
