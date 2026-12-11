#!/usr/bin/env python3
"""Design Vault 服务端三视角向量化与混合重排模块（零强制 pip 依赖）。

- HTTP 调用使用标准库 urllib.request，兼容 OpenAI POST /embeddings 协议：
  * 阿里百炼 DashScope compatible-mode/v1（如 text-embedding-v4, dimensions=1024）
  * 双 3090 自托管 OpenAI 兼容服务（vLLM / TEI / Ollama / SGLang，如 Qwen/Qwen3-Embedding-4B/8B）
- 所有密钥仅通过环境变量（VPS /etc/daily/api.env）注入，绝不写入代码或入库。
- 向量点乘优先走 numpy，未安装时自动回退至标准库 array('f') + struct。
- 预留 visual 槽位供后续接入 qwen3-vl-embedding 图文视频统一空间。
"""
from __future__ import annotations

from array import array
from collections import OrderedDict
import datetime
import hashlib
import json
import math
import os
import queue
import re
import sqlite3
import struct
import sys
import threading
import time
import urllib.error
import urllib.request

try:
    import numpy as _np
except ImportError:
    _np = None

try:
    import design_synonyms as dsyn
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import design_synonyms as dsyn

TEXT_SLOTS = ("intent", "mechanism", "vibe")
ALL_SLOTS = ("intent", "mechanism", "vibe", "visual")

WEIGHT_PRESETS: dict[str, dict[str, float]] = {
    "functional": {"intent": 0.55, "mechanism": 0.35, "vibe": 0.10},
    "visual": {"intent": 0.30, "mechanism": 0.25, "vibe": 0.45},
    "motion": {"intent": 0.25, "mechanism": 0.60, "vibe": 0.15},
}

# 开启 DAILY_EMBED_INSTRUCT=1 时（如自托管 Qwen3-Embedding-4B/8B），按槽位拼装查询指令
SLOT_INSTRUCTIONS: dict[str, str] = {
    "intent": "Given a UI feature requirement or UX problem, retrieve reusable design patterns and interaction atoms that solve this problem.",
    "mechanism": "Given an interaction mechanic, state transition, or motion curve description, retrieve UI atoms using a matching mechanism.",
    "vibe": "Given a visual aesthetic, surface tone, or tonal mood description, retrieve UI references with a compatible look and feel.",
    "visual": "Given a UI layout or visual aesthetic description, retrieve matching application screenshots or interface frames.",
}

_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_QUERY_CACHE_MAX = 128
_QUERY_CACHE_TTL = 600.0
_QUERY_CACHE: OrderedDict[tuple, tuple[float, tuple[float, ...]]] = OrderedDict()
_QUERY_CACHE_LOCK = threading.Lock()


def embed_config() -> dict:
    """动态读取服务端 Embedding 配置，未设置 BASE_URL 或 MODEL 时返回 enabled=False。"""
    base_url = (os.environ.get("DAILY_EMBED_BASE_URL") or "").strip().rstrip("/")
    api_key = (os.environ.get("DAILY_EMBED_API_KEY") or "").strip()
    model = (os.environ.get("DAILY_EMBED_MODEL") or "").strip()
    dim_raw = (os.environ.get("DAILY_EMBED_DIM") or "1024").strip()
    try:
        dim = max(0, int(dim_raw))
    except ValueError:
        dim = 1024
    instruct = (os.environ.get("DAILY_EMBED_INSTRUCT") or "0").strip().lower() in ("1", "true", "yes")
    try:
        timeout = max(0.2, min(30.0, float(os.environ.get("DAILY_EMBED_TIMEOUT") or "3.0")))
    except ValueError:
        timeout = 3.0
    dtype = (os.environ.get("DAILY_EMBED_DTYPE") or "float16").strip().lower()
    if dtype not in ("float16", "float32"):
        dtype = "float16"
    try:
        max_batch = max(1, min(64, int(os.environ.get("DAILY_EMBED_MAX_BATCH") or "10")))
    except ValueError:
        max_batch = 10
    return {
        "enabled": bool(base_url and model),
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "dim": dim,
        "instruct": instruct,
        "timeout": timeout,
        "dtype": dtype,
        "max_batch": max_batch,
    }


def resolve_weights(preset: str = "auto", category: str | None = None, focus: str | None = None, queries_by_slot: dict[str, str] | None = None) -> tuple[str, dict[str, float]]:
    p = (preset or "auto").strip().lower()
    if p in WEIGHT_PRESETS:
        return p, dict(WEIGHT_PRESETS[p])
    cat = (category or "").strip().lower()
    foc = (focus or "").strip().lower()
    if cat == "motion":
        return "motion", dict(WEIGHT_PRESETS["motion"])
    if foc in ("ui", "界面", "visual") or cat in ("card", "color_surface", "typography"):
        return "visual", dict(WEIGHT_PRESETS["visual"])
    qs = queries_by_slot or {}
    if qs.get("vibe") and not qs.get("intent") and not qs.get("mechanism"):
        return "visual", dict(WEIGHT_PRESETS["visual"])
    if qs.get("mechanism") and not qs.get("intent") and not qs.get("vibe"):
        return "motion", dict(WEIGHT_PRESETS["motion"])
    return "functional", dict(WEIGHT_PRESETS["functional"])


def _jlist(val) -> list[str]:
    if not val:
        return []
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except Exception:
            return []
    if not isinstance(val, list):
        return []
    return [str(x).strip() for x in val if str(x).strip()]


def _hash_text(model: str, dim: int, slot: str, text: str) -> str:
    raw = f"{model}|{dim}|{slot}|{text}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def build_aspect_cards(row: dict, model: str = "", dim: int = 0) -> dict[str, tuple[str, str]]:
    """构造去品牌、零原始 CSS/JS 样板的三视角纯语义卡：{slot: (card_text, text_hash)}。"""
    brand = str(row.get("brand") or "").strip()
    raw_title = str(row.get("title") or "").strip()
    clean_title = dsyn.strip_brand_prefix(raw_title, brand) or raw_title
    # 从功能意图卡剥离品牌名与具体十六进制色值，防止跨功能匹配被配色/站点粘连带偏
    def _debrand(s: str) -> str:
        out = _HEX_COLOR_RE.sub("", s or "")
        if brand and len(brand) >= 2:
            # 英文/数字品牌名加词边界，防止 On/Arc 等短品牌截坏 button/motion/search 等词
            pat = re.escape(brand)
            if brand[0].isascii() and brand[0].isalnum():
                pat = r"(?<![A-Za-z0-9])" + pat
            if brand[-1].isascii() and brand[-1].isalnum():
                pat = pat + r"(?![A-Za-z0-9])"
            out = re.sub(pat, "", out, flags=re.I)
        return re.sub(r"\s+", " ", out).strip()

    subtitle = str(row.get("subtitle") or "").strip()
    summary = str(row.get("summary") or "").strip()
    principle = str(row.get("design_principle") or "").strip()
    how = str(row.get("how") or "").strip()
    fresh = str(row.get("fresh") or "").strip()
    adapt = str(row.get("adapt_notes") or "").strip()
    platform = str(row.get("platform") or "web").strip()
    category = str(row.get("category") or "component").strip()
    focus = str(row.get("focus") or "interaction").strip()
    atom_role = str(row.get("atom_role") or "").strip()
    motion_level = str(row.get("motion_level") or "subtle").strip()
    surface_tone = str(row.get("surface_tone") or "any").strip()
    granularity = str(row.get("granularity") or "entry").strip()

    patterns = _jlist(row.get("patterns"))
    use_cases = _jlist(row.get("use_cases"))
    retrieval_qs = _jlist(row.get("retrieval_queries"))
    aesthetic = _jlist(row.get("aesthetic"))
    tags = [t for t in _jlist(row.get("tags")) if not t.startswith(("format:", "elem:", "src:"))]
    code_hints = str(row.get("code_hints") or "").strip()

    intent_parts = [
        f"platform:{platform} category:{category}",
        _debrand(clean_title),
        _debrand(subtitle),
        "tasks: " + " ; ".join(_debrand(q) for q in retrieval_qs) if retrieval_qs else "",
        "use cases: " + ", ".join(_debrand(u) for u in use_cases) if use_cases else "",
        "patterns: " + ", ".join(patterns) if patterns else "",
        _debrand(principle),
        _debrand(summary) if not retrieval_qs else "",
        "tags: " + ", ".join(_debrand(t) for t in tags[:10]) if tags else "",
    ]
    mech_parts = [
        f"{granularity} role:{atom_role or dsyn.CATEGORY_DEFAULT_ROLE.get(category, 'affordance')} focus:{focus} motion:{motion_level}",
        _debrand(clean_title),
        _debrand(principle),
        f"how: {_debrand(how)}" if how else "",
        f"fresh: {_debrand(fresh)}" if fresh else "",
        f"adapt: {_debrand(adapt)}" if adapt else "",
        "patterns: " + ", ".join(patterns) if patterns else "",
        f"techniques: {code_hints}" if code_hints else "",
        _debrand(summary) if not (principle or how) else "",
    ]
    vibe_parts = [
        f"surface:{surface_tone} motion:{motion_level} category:{category} platform:{platform}",
        "aesthetic: " + ", ".join(aesthetic) if aesthetic else "",
        _debrand(subtitle),
        _debrand(summary),
        "tags: " + ", ".join(_debrand(t) for t in tags[:10]) if tags else "",
    ]

    out: dict[str, tuple[str, str]] = {}
    for slot, parts in (("intent", intent_parts), ("mechanism", mech_parts), ("vibe", vibe_parts)):
        text = " | ".join(p.strip() for p in parts if p and p.strip())[:1200]
        if text:
            out[slot] = (text, _hash_text(model, dim, slot, text))
    return out


def l2_normalize(vec: list[float] | tuple[float, ...], target_dim: int = 0) -> tuple[float, ...]:
    if vec is None or isinstance(vec, (str, bytes)):
        raise ValueError("embedding must be numeric sequence")
    raw = list(vec)
    if target_dim:
        if len(raw) < target_dim:
            raise ValueError(f"embedding dimension {len(raw)} < target_dim {target_dim}")
        raw = raw[:target_dim]
    vals = [float(x) for x in raw]
    if not vals:
        return ()
    if not all(math.isfinite(x) for x in vals):
        raise ValueError("embedding contains non-finite value")
    norm = math.hypot(*vals)
    if not math.isfinite(norm):
        raise ValueError("embedding norm is non-finite")
    if norm <= 1e-12:
        return tuple(0.0 for _ in vals)
    inv = 1.0 / norm
    return tuple(x * inv for x in vals)


def pack_vec(vec: list[float] | tuple[float, ...], dtype: str = "float16") -> bytes:
    fmt = f"<{len(vec)}{'e' if dtype == 'float16' else 'f'}"
    return struct.pack(fmt, *vec)


def unpack_vec_py(blob: bytes, dim: int, dtype: str = "float16") -> array:
    if dtype == "float16":
        return array("f", struct.unpack(f"<{dim}e", blob))
    arr = array("f")
    arr.frombytes(blob)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def dot_matrix_py(blobs: list[bytes], dim: int, dtype: str, q_vec: list[float] | tuple[float, ...]) -> list[float]:
    """纯 Python 标准库精确余弦点乘（兜底实现）。"""
    if not blobs or dim <= 0:
        return []
    q = tuple(float(x) for x in q_vec[:dim])
    scores: list[float] = []
    if dtype == "float16":
        fmt = f"<{dim}e"
        for b in blobs:
            v = struct.unpack(fmt, b)
            scores.append(sum(a * c for a, c in zip(v, q)))
    else:
        fmt = f"<{dim}f"
        for b in blobs:
            v = struct.unpack(fmt, b)
            scores.append(sum(a * c for a, c in zip(v, q)))
    return scores


def dot_matrix(blobs: list[bytes], dim: int, dtype: str, q_vec: list[float] | tuple[float, ...]) -> list[float]:
    if not blobs or dim <= 0:
        return []
    if _np is not None:
        dt = _np.dtype("<f2" if dtype == "float16" else "<f4")
        raw = b"".join(blobs)
        mat = _np.frombuffer(raw, dtype=dt).reshape(len(blobs), dim).astype(_np.float32, copy=False)
        q = _np.asarray(q_vec[:dim], dtype=_np.float32)
        return (mat @ q).tolist()
    return dot_matrix_py(blobs, dim, dtype, q_vec)


def _format_input(slot: str | None, text: str, is_query: bool, instruct: bool) -> str:
    if is_query and instruct and slot in SLOT_INSTRUCTIONS:
        return f"Instruct: {SLOT_INSTRUCTIONS[slot]}\nQuery: {text}"
    return text


def clear_query_cache() -> None:
    with _QUERY_CACHE_LOCK:
        _QUERY_CACHE.clear()


def _http_embed(inputs: list[str], cfg: dict) -> list[list[float]]:
    url = cfg["base_url"]
    if not url.endswith("/embeddings"):
        url = url + "/embeddings"
    body: dict = {
        "model": cfg["model"],
        "input": inputs,
        "encoding_format": "float",
    }
    if cfg.get("dim"):
        body["dimensions"] = int(cfg["dim"])
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    rows = data.get("data")
    if not isinstance(rows, list) or len(rows) != len(inputs):
        raise ValueError("embedding response length mismatch")
    if not all(isinstance(r, dict) and "index" in r and "embedding" in r for r in rows):
        raise ValueError("embedding response item malformed")
    rows_sorted = sorted(rows, key=lambda r: int(r["index"]))
    if [int(r["index"]) for r in rows_sorted] != list(range(len(inputs))):
        raise ValueError("embedding response indices invalid")
    return [r["embedding"] for r in rows_sorted]


def embed_batch(
    items: list[tuple[str | None, str]],
    is_query: bool = False,
    cfg: dict | None = None,
    transport=None,
) -> list[tuple[float, ...]] | None:
    """批量调用 OpenAI 兼容 /embeddings 接口；查询侧自动去重并命中内存 LRU 缓存。"""
    if not items:
        return []
    cf = cfg if cfg is not None else embed_config()
    if not cf.get("enabled"):
        return None
    fn = transport or _http_embed
    now_ts = time.monotonic()
    results: list[tuple[float, ...] | None] = [None] * len(items)
    pending_keys: list[tuple[str | None, str]] = []
    pending_pos: dict[tuple[str | None, str], list[int]] = {}

    for idx, (slot, raw_text) in enumerate(items):
        text = (raw_text or "").strip()
        if not text:
            continue
        if is_query:
            ck = (cf["base_url"], cf["model"], cf["dim"], cf["instruct"], slot, text)
            with _QUERY_CACHE_LOCK:
                hit = _QUERY_CACHE.get(ck)
                if hit and (now_ts - hit[0]) <= _QUERY_CACHE_TTL:
                    _QUERY_CACHE.move_to_end(ck)
                    results[idx] = hit[1]
                    continue
                if hit:
                    _QUERY_CACHE.pop(ck, None)
        pk = (slot, text)
        if pk not in pending_pos:
            pending_keys.append(pk)
            pending_pos[pk] = []
        pending_pos[pk].append(idx)

    if pending_keys:
        formatted = [_format_input(slot, text, is_query, bool(cf.get("instruct"))) for slot, text in pending_keys]
        max_batch = max(1, int(cf.get("max_batch") or 10))
        target_dim = int(cf.get("dim") or 0)
        normalized: list[tuple[float, ...]] = []
        try:
            for start in range(0, len(formatted), max_batch):
                sub = formatted[start : start + max_batch]
                raw_vecs = fn(sub, cf)
                if not isinstance(raw_vecs, list) or len(raw_vecs) != len(sub):
                    raise ValueError("embedding batch response length mismatch")
                for rv in raw_vecs:
                    normalized.append(l2_normalize(rv, target_dim=target_dim))
        except Exception as ex:
            sys.stderr.write(f"design_embed: fallback to lexical ({type(ex).__name__}: {ex})\n")
            return None
        for (slot, text), nv in zip(pending_keys, normalized):
            for pos in pending_pos[(slot, text)]:
                results[pos] = nv
            if is_query:
                ck = (cf["base_url"], cf["model"], cf["dim"], cf["instruct"], slot, text)
                with _QUERY_CACHE_LOCK:
                    _QUERY_CACHE[ck] = (now_ts, nv)
                    _QUERY_CACHE.move_to_end(ck)
                    while len(_QUERY_CACHE) > _QUERY_CACHE_MAX:
                        _QUERY_CACHE.popitem(last=False)

    return [r for r in results]  # type: ignore[return-value]


def sync_embeddings(
    c: sqlite3.Connection,
    element_ids: list[str] | None = None,
    batch_size: int | None = None,
    statuses: tuple[str, ...] | None = None,
    cfg: dict | None = None,
    transport=None,
) -> dict:
    """增量同步 design_element_embeddings（按 element_id, slot, model, dim 的 text_hash 跳过未变更项）。"""
    cf = cfg if cfg is not None else embed_config()
    if not cf.get("enabled"):
        return {"enabled": False, "embedded": 0, "skipped": 0, "deleted": 0, "errors": 0}
    model = cf["model"]
    dtype = cf.get("dtype", "float16")
    req_dim = int(cf.get("dim") or 0)

    sql = "SELECT * FROM design_elements WHERE status != 'archived'"
    args: list = []
    if element_ids is not None:
        ids = list(dict.fromkeys(x for x in element_ids if x))
        if not ids:
            return {"enabled": True, "model": model, "dim": req_dim, "embedded": 0, "skipped": 0, "deleted": 0, "errors": 0}
        sql += " AND element_id IN (" + ",".join("?" for _ in ids) + ")"
        args.extend(ids)
    if statuses:
        sql += " AND status IN (" + ",".join("?" for _ in statuses) + ")"
        args.extend(statuses)
    rows = [dict(r) for r in c.execute(sql, args).fetchall()]

    existing: dict[tuple[str, str], tuple[str, int]] = {}
    if element_ids is not None:
        ph = ",".join("?" for _ in ids)
        eq = f"SELECT element_id, slot, text_hash, dim FROM design_element_embeddings WHERE model=? AND element_id IN ({ph})"
        eargs = [model, *ids]
    else:
        eq = "SELECT element_id, slot, text_hash, dim FROM design_element_embeddings WHERE model=?"
        eargs = [model]
    if req_dim:
        eq += " AND dim=?"
        eargs.append(req_dim)
    for r in c.execute(eq, eargs).fetchall():
        existing[(r["element_id"], r["slot"])] = (r["text_hash"], int(r["dim"]))

    dirty: list[tuple[str, str, str, str]] = []
    skipped = 0
    for row in rows:
        eid = row["element_id"]
        cards = build_aspect_cards(row, model=model, dim=req_dim)
        for slot, (text, thash) in cards.items():
            prev = existing.get((eid, slot))
            if prev and prev[0] == thash:
                skipped += 1
            else:
                dirty.append((eid, slot, text, thash))

    embedded = 0
    errors = 0
    actual_dim = req_dim
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    default_batch = max(1, int(cf.get("max_batch") or 10))
    step = max(1, int(batch_size)) if batch_size is not None else default_batch
    for i in range(0, len(dirty), step):
        chunk = dirty[i : i + step]
        vecs = embed_batch([(s, t) for _, s, t, _ in chunk], is_query=False, cfg=cf, transport=transport)
        if vecs is None:
            errors += len(chunk)
            continue
        wrote = False
        for (eid, slot, _text, thash), vec in zip(chunk, vecs):
            if not vec or not any(vec):
                errors += 1
                continue
            vdim = len(vec)
            actual_dim = vdim
            # 若配置未显式指定 dim（dim=0），按实际维度补记 hash 保持幂等
            c.execute(
                """INSERT INTO design_element_embeddings(element_id, slot, model, dim, dtype, text_hash, vec, updated_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(element_id, slot, model, dim) DO UPDATE SET
                  dtype=excluded.dtype, text_hash=excluded.text_hash, vec=excluded.vec, updated_at=excluded.updated_at""",
                (eid, slot, model, vdim, dtype, thash, pack_vec(vec, dtype=dtype), ts),
            )
            embedded += 1
            wrote = True
        # 每批落库后立即提交，避免跨 HTTP 请求持续持有 WAL 写锁
        if wrote:
            c.commit()

    deleted = c.execute(
        "DELETE FROM design_element_embeddings WHERE element_id NOT IN (SELECT element_id FROM design_elements WHERE status != 'archived')"
    ).rowcount
    c.commit()
    return {"enabled": True, "model": model, "dim": actual_dim, "embedded": embedded, "skipped": skipped, "deleted": deleted, "errors": errors}


def _load_slot_vectors(
    c: sqlite3.Connection,
    element_ids: list[str],
    slot: str,
    model: str,
    dim: int,
) -> tuple[list[str], list[bytes], int, str]:
    if not element_ids:
        return [], [], 0, "float16"
    ids_out: list[str] = []
    blobs: list[bytes] = []
    found_dim = dim
    found_dtype = ""
    chunk_sz = 400
    for i in range(0, len(element_ids), chunk_sz):
        sub = element_ids[i : i + chunk_sz]
        ph = ",".join("?" for _ in sub)
        sql = f"SELECT element_id, dim, dtype, vec FROM design_element_embeddings WHERE model=? AND slot=? AND element_id IN ({ph})"
        args: list = [model, slot, *sub]
        if dim:
            sql += " AND dim=?"
            args.append(dim)
        for r in c.execute(sql, args).fetchall():
            rdim = int(r["dim"])
            rdt = str(r["dtype"] or "float16")
            if not found_dim:
                found_dim = rdim
            if not found_dtype:
                found_dtype = rdt
            if rdim != found_dim or rdt != found_dtype:
                continue
            ids_out.append(r["element_id"])
            blobs.append(bytes(r["vec"]))
    return ids_out, blobs, found_dim, (found_dtype or "float16")


def load_mechanism_vectors(
    c: sqlite3.Connection,
    element_ids: list[str],
    cfg: dict | None = None,
) -> dict[str, tuple[float, ...]]:
    """读取候选条目的 mechanism 归一化向量，用于 MMR 解法多样性重排。"""
    cf = cfg if cfg is not None else embed_config()
    if not cf.get("enabled") or not element_ids:
        return {}
    ids_out, blobs, dim, dtype = _load_slot_vectors(c, element_ids, "mechanism", cf["model"], int(cf.get("dim") or 0))
    if not ids_out or dim <= 0:
        return {}
    return {eid: tuple(unpack_vec_py(b, dim, dtype)) for eid, b in zip(ids_out, blobs)}


def multi_aspect_search(
    c: sqlite3.Connection,
    queries_by_slot: dict[str, str],
    weights: dict[str, float],
    candidate_ids: list[str],
    cfg: dict | None = None,
    precomputed_qvecs: dict[tuple[str, str], tuple[float, ...]] | None = None,
    transport=None,
    top_k: int = 30,
) -> tuple[list[tuple[str, float]], dict[str, dict[str, float]]] | None:
    """在 SQL 过滤后的 candidate_ids 上执行三视角加权精确余弦检索。"""
    cf = cfg if cfg is not None else embed_config()
    if not cf.get("enabled") or not candidate_ids:
        return None
    active_slots = [(s, (queries_by_slot.get(s) or "").strip()) for s in ALL_SLOTS if (queries_by_slot.get(s) or "").strip() and weights.get(s, 0.0) > 0]
    if not active_slots:
        return None

    qvecs: dict[str, tuple[float, ...]] = {}
    to_fetch: list[tuple[str, str]] = []
    for s, qt in active_slots:
        if precomputed_qvecs and (s, qt) in precomputed_qvecs:
            qvecs[s] = precomputed_qvecs[(s, qt)]
        else:
            to_fetch.append((s, qt))
    if to_fetch:
        fetched = embed_batch(to_fetch, is_query=True, cfg=cf, transport=transport)
        if fetched is None:
            return None
        for (s, _qt), vec in zip(to_fetch, fetched):
            if vec:
                qvecs[s] = vec

    slot_scores: dict[str, dict[str, float]] = {}
    any_loaded = False
    model = cf["model"]
    req_dim = int(cf.get("dim") or 0)
    for s, _qt in active_slots:
        qv = qvecs.get(s)
        if not qv:
            continue
        ids_out, blobs, dim, dtype = _load_slot_vectors(c, candidate_ids, s, model, req_dim or len(qv))
        if not ids_out or dim != len(qv):
            continue
        any_loaded = True
        sims = dot_matrix(blobs, dim, dtype, qv)
        for eid, sim in zip(ids_out, sims):
            slot_scores.setdefault(eid, {})[s] = float(sim)

    if not any_loaded:
        return None

    combined: list[tuple[str, float]] = []
    for eid, sdict in slot_scores.items():
        wsum = sum(weights.get(s, 0.0) for s in sdict)
        if wsum <= 0:
            continue
        val = sum(weights.get(s, 0.0) * sim for s, sim in sdict.items()) / wsum
        combined.append((eid, val))
    combined.sort(key=lambda kv: -kv[1])
    return combined[:top_k], slot_scores


def vibe_avoid_penalties(
    c: sqlite3.Connection,
    candidate_ids: list[str],
    avoid_ids: list[str],
    cfg: dict | None = None,
    threshold: float = 0.82,
) -> dict[str, tuple[float, str]]:
    """仅计算未打分候选与 avoid 项在 vibe 槽位的最大余弦相似度（绝不排斥 intent 功能本身）。"""
    cf = cfg if cfg is not None else embed_config()
    if not cf.get("enabled") or not candidate_ids or not avoid_ids:
        return {}
    model = cf["model"]
    req_dim = int(cf.get("dim") or 0)
    c_ids, c_blobs, c_dim, c_dt = _load_slot_vectors(c, candidate_ids, "vibe", model, req_dim)
    a_ids, a_blobs, a_dim, a_dt = _load_slot_vectors(c, avoid_ids, "vibe", model, c_dim or req_dim)
    if not c_ids or not a_ids or c_dim != a_dim or c_dim <= 0:
        return {}
    out: dict[str, tuple[float, str]] = {}
    if _np is not None:
        c_mat = _np.frombuffer(b"".join(c_blobs), dtype=_np.dtype("<f2" if c_dt == "float16" else "<f4")).reshape(len(c_ids), c_dim).astype(_np.float32)
        a_mat = _np.frombuffer(b"".join(a_blobs), dtype=_np.dtype("<f2" if a_dt == "float16" else "<f4")).reshape(len(a_ids), a_dim).astype(_np.float32)
        sims = c_mat @ a_mat.T
        best_idx = sims.argmax(axis=1)
        for i, cid in enumerate(c_ids):
            j = int(best_idx[i])
            mx = float(sims[i, j])
            if mx >= threshold:
                out[cid] = (round(mx, 4), a_ids[j])
        return out
    a_vecs = [tuple(unpack_vec_py(b, a_dim, a_dt)) for b in a_blobs]
    for cid, cb in zip(c_ids, c_blobs):
        cv = tuple(unpack_vec_py(cb, c_dim, c_dt))
        best_sim, best_aid = -1.0, ""
        for aid, av in zip(a_ids, a_vecs):
            s = sum(x * y for x, y in zip(cv, av))
            if s > best_sim:
                best_sim, best_aid = s, aid
        if best_sim >= threshold:
            out[cid] = (round(best_sim, 4), best_aid)
    return out


def rrf_fuse(rank_lists: list[list[str]], weights: list[float] | None = None, k: int = 60) -> dict[str, float]:
    """倒数排名融合（Reciprocal Rank Fusion），避免 BM25 与余弦相似度量纲漂移。"""
    scores: dict[str, float] = {}
    ws = weights or [1.0] * len(rank_lists)
    for rlist, w in zip(rank_lists, ws):
        if w <= 0 or not rlist:
            continue
        for rank, eid in enumerate(rlist, start=1):
            scores[eid] = scores.get(eid, 0.0) + float(w) / (k + rank)
    return scores


def _pair_sim(a: dict, b: dict, mech_vecs: dict[str, tuple[float, ...]]) -> float:
    va = mech_vecs.get(a["element_id"])
    vb = mech_vecs.get(b["element_id"])
    if va is not None and vb is not None and len(va) == len(vb):
        return max(0.0, sum(x * y for x, y in zip(va, vb)))
    pa = a.get("parent_id") or a["element_id"]
    pb = b.get("parent_id") or b["element_id"]
    if pa == pb:
        return 0.7
    psa = set(a.get("patterns") or ())
    psb = set(b.get("patterns") or ())
    if psa and psb:
        return len(psa & psb) / len(psa | psb)
    return 0.0


def mmr_rerank(
    candidates: list[dict],
    mech_vecs: dict[str, tuple[float, ...]] | None = None,
    limit: int = 6,
    diversity: float = 0.28,
    max_per_parent: int = 2,
) -> list[dict]:
    """基于 mechanism 向量相似度的 MMR 多样性重排 + 同源父级折叠。"""
    if not candidates or limit <= 0:
        return []
    mvecs = mech_vecs or {}
    div = max(0.0, min(0.85, float(diversity)))
    lam = 1.0 - div
    pool = [dict(c) for c in candidates]
    mx = max((float(c.get("score") or 0.0) for c in pool), default=1.0) or 1.0
    mn = min((float(c.get("score") or 0.0) for c in pool), default=0.0)
    span = (mx - mn) or 1.0

    def norm_rel(it: dict) -> float:
        return (float(it.get("score") or 0.0) - mn) / span if len(pool) > 1 else 1.0

    picked: list[dict] = []
    parent_counts: dict[str, int] = {}
    cap = max(1, int(max_per_parent)) if max_per_parent and max_per_parent > 0 else 999

    while pool and len(picked) < limit:
        best_idx = -1
        best_val = -1e9
        for i, cand in enumerate(pool):
            pkey = cand.get("parent_id") or cand["element_id"]
            if parent_counts.get(pkey, 0) >= cap:
                continue
            rel = norm_rel(cand)
            red = max((_pair_sim(cand, s, mvecs) for s in picked), default=0.0)
            val = lam * rel - div * red
            if val > best_val:
                best_val = val
                best_idx = i
        if best_idx < 0:
            break
        chosen = pool.pop(best_idx)
        picked.append(chosen)
        pkey = chosen.get("parent_id") or chosen["element_id"]
        parent_counts[pkey] = parent_counts.get(pkey, 0) + 1
    return picked


class AsyncEmbedQueue:
    """进程内轻量后台单 worker，避免 POST /api/signal 或 ingest 阻塞等待 Embedding API。"""

    def __init__(self, connect_fn):
        self._connect_fn = connect_fn
        self._q: queue.Queue[str | None] = queue.Queue(maxsize=2000)
        self._lock = threading.Lock()
        self._pending: set[str] = set()
        self._started = False

    def _ensure_started(self) -> None:
        if self._started:
            return
        t = threading.Thread(target=self._run, name="design-embed-worker", daemon=True)
        t.start()
        self._started = True

    def enqueue(self, element_ids: list[str] | None = None) -> int:
        if not embed_config().get("enabled"):
            return 0
        added = 0
        with self._lock:
            self._ensure_started()
            if element_ids is None:
                if "*" not in self._pending:
                    try:
                        self._q.put_nowait("*")
                        self._pending.add("*")
                        added = 1
                    except queue.Full:
                        pass
            else:
                for eid in element_ids:
                    if eid and eid not in self._pending:
                        try:
                            self._q.put_nowait(eid)
                            self._pending.add(eid)
                            added += 1
                        except queue.Full:
                            break
        return added

    def _run(self) -> None:
        while True:
            first = self._q.get()
            if first is None:
                return
            batch = [first]
            deadline = time.monotonic() + 0.15
            while len(batch) < 24:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                try:
                    nxt = self._q.get(timeout=rem)
                    if nxt is None:
                        return
                    batch.append(nxt)
                except queue.Empty:
                    break
            with self._lock:
                for x in batch:
                    self._pending.discard(x)
            try:
                c = self._connect_fn()
                try:
                    if "*" in batch:
                        sync_embeddings(c, element_ids=None)
                    else:
                        sync_embeddings(c, element_ids=batch)
                finally:
                    c.close()
            except Exception as ex:
                sys.stderr.write(f"design_embed worker: {ex!r}\n")
