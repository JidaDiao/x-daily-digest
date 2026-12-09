/* DiaoDaily 设计灵感反馈脚本 v2 — 统一对接 VPS /api/signal + /api/signals/state（已移除 Cloudflare Worker 与 GitHub Issues）。
   Markup per design:
   <article class="block design" data-sig-id="design:2026-12-10:dub" data-site="Dub" data-url="https://dub.co" data-kind="Web" data-focus="交互" data-tags="motion,blur">
     <div class="act"><span class="df-stars"></span> <button class="df-fav"></button></div>
   </article> */
(function () {
  "use strict";
  var s = document.currentScript || {}, ds = s.dataset || {};
  var DATE = ds.date || (location.pathname.match(/\d{4}-\d{2}-\d{2}/) || [""])[0];
  var API_ROOT = ds.endpoint ? ds.endpoint.replace(/\/api\/signal\/?$/, "") : (location.host === "daily.jidadiao.fun" || /^(127\.0\.0\.1|localhost)(:\d+)?$/.test(location.host) ? "" : "https://daily.jidadiao.fun");
  var SIG_API = API_ROOT + "/api/signal";
  var STATE_API = API_ROOT + "/api/signals/state";
  var KEY = "design-feedback:" + DATE, QK = "df-sig-queue";
  function ld(k, d) { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } }
  function sv(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  var state = ld(KEY, {});
  var els = [];
  var NEG_REASONS = [["generic", "太常规"], ["too_flashy", "太花哨/太AI"], ["weak_ux", "交互没新意"], ["style_mismatch", "风格不合"]];
  var POS_REASONS = [["great_ux", "交互惊艳"], ["great_ui", "视觉高级"], ["great_motion", "微动效好"], ["great_card", "卡片好看"]];
  var MAX_TRY = 5, MAX_TRY_403 = 3, MAX_Q = 50, flushing = false;

  function save() { sv(KEY, state); }
  function itemIdOf(el) {
    if (el.dataset.sigId) return el.dataset.sigId;
    var site = (el.dataset.site || "item").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "item";
    return "design:" + (DATE || "live") + ":" + site;
  }
  function postRaw(o) {
    return fetch(SIG_API, {
      method: "POST", mode: "cors", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "text/plain;charset=UTF-8" }, body: JSON.stringify(o)
    }).then(function (r) {
      if (r.status >= 200 && r.status < 300) return r.status;
      var err = new Error("http " + r.status); err.status = r.status; throw err;
    });
  }
  function enqueue(o, err) {
    var st = err && err.status, n = (o._try || 0) + 1, lim = st === 403 ? MAX_TRY_403 : MAX_TRY;
    if (st && st >= 400 && st < 500 && st !== 403 && st !== 408 && st !== 429) return;
    if (n >= lim) return;
    o._try = n;
    var q = ld(QK, []);
    q.push(o);
    sv(QK, q.slice(-MAX_Q));
  }
  function send(o) {
    var t = o._try;
    delete o._try;
    return postRaw(o).catch(function (err) { o._try = t; enqueue(o, err); });
  }
  function flush() {
    if (flushing) return Promise.resolve();
    var q = ld(QK, []);
    if (!q.length) return Promise.resolve();
    flushing = true;
    sv(QK, []);
    return q.reduce(function (p, item) {
      return p.then(function () { return send(item); });
    }, Promise.resolve()).then(function () { flushing = false; }, function () { flushing = false; });
  }
  function pendingIds() {
    var m = {};
    ld(QK, []).forEach(function (o) { if (o && o.item_id) m[o.item_id] = true; });
    return m;
  }
  function post(el, action, value, reasons, extraMeta) {
    var d = el.dataset;
    var tags = (d.tags || d.sigTags || "").split(/[,，\s]+/).filter(Boolean).slice(0, 15);
    var meta = Object.assign({ date: DATE, kind: (d.kind || "Web").toLowerCase(), focus: d.focus || "" }, extraMeta || {});
    if (reasons !== undefined) meta.reasons = reasons || [];
    var body = {
      source_type: "design",
      action: action,
      item_id: itemIdOf(el),
      title: (d.site || d.sigTitle || "").slice(0, 280),
      author: (d.site || "").split("·")[0].trim().slice(0, 120),
      topic: "design:" + (d.kind || "web").toLowerCase(),
      tags: tags,
      meta: meta
    };
    if (/^https?:\/\//.test(d.url || "")) body.item_url = d.url;
    if (value !== undefined && value !== null) body.value = value;
    return send(body);
  }
  function renderReasons(el, st) {
    var box = el.querySelector(".df-reasons");
    if (!box) {
      var act = el.querySelector(".act");
      if (!act) return;
      box = document.createElement("div");
      box.className = "df-reasons";
      box.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;flex:1 1 100%;margin-top:6px";
      act.appendChild(box);
    }
    box.innerHTML = "";
    if (!st.rating || st.rating === 3) return;
    var list = st.rating <= 2 ? NEG_REASONS : POS_REASONS;
    var chosen = new Set(st.reasons || []);
    list.forEach(function (pair) {
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = pair[1];
      var on = chosen.has(pair[0]);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.style.cssText = "border:1px solid " + (on ? "var(--fg,#111)" : "currentColor") + ";border-radius:999px;padding:4px 10px;font-size:12px;min-height:30px;cursor:pointer;background:" + (on ? "var(--fg,#111)" : "transparent") + ";color:" + (on ? "var(--bg,#fff)" : "inherit") + ";opacity:" + (on ? "1" : ".65");
      b.onclick = function () {
        if (chosen.has(pair[0])) chosen.delete(pair[0]); else chosen.add(pair[0]);
        st.reasons = Array.from(chosen);
        save(); render(el);
        post(el, "rate", st.rating, st.reasons);
      };
      box.appendChild(b);
    });
  }
  function render(el) {
    var key = itemIdOf(el), st = state[key] = state[key] || {};
    var stars = el.querySelector(".df-stars"), fav = el.querySelector(".df-fav");
    if (stars) {
      stars.innerHTML = "";
      for (var i = 1; i <= 5; i++) {
        (function (starVal) {
          var b = document.createElement("button");
          b.type = "button";
          b.textContent = starVal <= (st.rating || 0) ? "★" : "☆";
          b.title = starVal + " 星";
          b.setAttribute("aria-pressed", starVal <= (st.rating || 0) ? "true" : "false");
          b.style.cssText = "border:0;background:none;cursor:pointer;font-size:20px;color:#f5a623";
          b.onclick = function () {
            var was = st.rating;
            st.rating = was === starVal ? null : starVal;
            st.reasons = [];
            save(); render(el);
            if (st.rating) {
              post(el, "rate", st.rating, []);
            } else if (was) {
              post(el, "unvote", null, [], { target: "rate" });
            }
          };
          stars.appendChild(b);
        })(i);
      }
    }
    if (fav) {
      fav.type = "button";
      fav.textContent = st.fav ? "♥ 已收藏" : "♡ 收藏";
      fav.setAttribute("aria-pressed", st.fav ? "true" : "false");
      fav.onclick = function () {
        st.fav = !st.fav;
        save(); render(el);
        post(el, st.fav ? "fav" : "unfav");
      };
    }
    renderReasons(el, st);
  }
  function pullState() {
    if (!DATE) return;
    flush().then(function () {
      return fetch(STATE_API + "?date=" + encodeURIComponent(DATE) + "&source=design", { mode: "cors", credentials: "omit" });
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.states) return;
        var pending = pendingIds();
        els.forEach(function (el) {
          var id = itemIdOf(el);
          if (pending[id]) return;
          var rs = d.states[id];
          if (rs) {
            state[id] = {
              rating: rs.rating || null,
              fav: !!rs.fav,
              reasons: Array.isArray(rs.rate_reasons) ? rs.rate_reasons : (Array.isArray(rs.reasons) ? rs.reasons : [])
            };
          } else {
            delete state[id];
          }
        });
        save();
        els.forEach(render);
      }).catch(function () {});
  }
  function init() {
    els = [].slice.call(document.querySelectorAll("[data-site]"));
    els.forEach(render);
    if (DATE) pullState(); else flush();
  }
  document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", init) : init();
})();
