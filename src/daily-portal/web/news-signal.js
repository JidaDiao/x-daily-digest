/* DiaoDaily 叼报 · news-signal.js v2
 * 静态页轻互动（👍👎可撤销 + 快捷原因 Chips + ⭐ + 已读 + 可选短评 + 跨设备状态回显）→ VPS /api/signal
 * 图标：内联扁平 2D SVG（拇指上/下/星），默认描边圆半透明；[aria-pressed=true] 实心底 + 图标反白。 */
(function () {
  "use strict";
  var S = document.currentScript || {}, ds = (S.dataset || {});
  var DATE = ds.date || (location.pathname.match(/(\d{4}-\d{2}-\d{2})/) || [])[1] || "";
  var SRC = ds.source === "design" ? "design" : (ds.source === "blog" ? "blog" : "news");
  var API_ROOT = ds.endpoint ? ds.endpoint.replace(/\/api\/signal\/?$/, "") : (location.host === "daily.jidadiao.fun" || /^(127\.0\.0\.1|localhost)(:\d+)?$/.test(location.host) ? "" : "https://daily.jidadiao.fun");
  var API = API_ROOT + "/api/signal";
  var STATE_API = API_ROOT + "/api/signals/state";
  var KEY = "dd-sig:" + DATE, QK = "dd-sig-queue";
  function ld(k, d) { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } }
  function sv(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  var state = ld(KEY, {});
  var REASONS = {
    dislike: [["no_info_gap", "没信息差"], ["low_quality", "太水/AI味"], ["not_interested", "不关心这方向"], ["author_mute", "少推这作者"]],
    like: [["firsthand", "一手实测"], ["useful_tool", "工具实用"], ["deep_thinking", "深度好文"]]
  };
  function payload(el, action, extraMeta) {
    var d = el.dataset, tags = (d.sigTags || "").split(/[,，\s]+/).filter(Boolean).slice(0, 20);
    var o = {
      source_type: SRC, action: action, item_id: d.sigId, title: (d.sigTitle || "").slice(0, 300),
      tags: tags, meta: Object.assign({ date: DATE, page: location.pathname.slice(-80) }, extraMeta || {})
    };
    if (/^https?:\/\//.test(d.sigUrl || "")) o.item_url = d.sigUrl;
    if (d.sigAuthor) o.author = d.sigAuthor.slice(0, 120);
    if (d.sigTopic) o.topic = d.sigTopic.slice(0, 80);
    return o;
  }
  function post(o) {
    return fetch(API, {
      method: "POST", mode: "cors", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "text/plain;charset=UTF-8" }, body: JSON.stringify(o)
    }).then(function (r) {
      if (r.status >= 200 && r.status < 300) return r.status;
      var err = new Error("http " + r.status); err.status = r.status; throw err;
    });
  }
  var MAX_TRY = 5, MAX_TRY_403 = 3, MAX_Q = 50, flushing = false;
  function enqueue(o, err) {
    var st = err && err.status, n = (o._try || 0) + 1, lim = st === 403 ? MAX_TRY_403 : MAX_TRY;
    if (st && st >= 400 && st < 500 && st !== 403 && st !== 408 && st !== 429) return;
    if (n >= lim) return;
    o._try = n; var q = ld(QK, []); q.push(o); sv(QK, q.slice(-MAX_Q));
  }
  function send(o) { var t = o._try; delete o._try; return post(o).catch(function (err) { o._try = t; enqueue(o, err); }); }
  function pendingIds() {
    var m = {};
    ld(QK, []).forEach(function (o) { if (o && o.item_id) m[o.item_id] = true; });
    return m;
  }
  function flush() {
    if (flushing) return Promise.resolve();
    var q = ld(QK, []);
    if (!q.length) return Promise.resolve();
    flushing = true;
    sv(QK, []);
    return q.reduce(function (p, o) {
      return p.then(function () { return send(o); });
    }, Promise.resolve()).then(function () { flushing = false; }, function () { flushing = false; });
  }
  function mark(id, k, v) { var s = state[id] || (state[id] = {}); s[k] = v; sv(KEY, state); }

  var SVG_LIKE = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false"><path fill="currentColor" d="M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg>';
  var SVG_DISLIKE = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false"><path fill="currentColor" d="M15 3H6c-.83 0-1.54.5-1.84 1.22l-3.02 7.05c-.09.23-.14.47-.14.73v2c0 1.1.9 2 2 2h6.31l-.95 4.57-.03.32c0 .41.17.79.44 1.06L9.83 23l6.59-6.59c.36-.36.58-.86.58-1.41V5c0-1.1-.9-2-2-2zm4 0v12h4V3h-4z"/></svg>';
  var SVG_FAV = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false"><path fill="currentColor" d="M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z"/></svg>';
  var BTN = [["like", SVG_LIKE, "喜欢"], ["dislike", SVG_DISLIKE, "不感兴趣"], ["fav", SVG_FAV, "收藏"]];

  function paint(bar, id) {
    var s = state[id] || {};
    Array.prototype.forEach.call(bar.querySelectorAll("button[data-a]"), function (b) {
      var on = b.dataset.a === "fav" ? !!s.fav : s.vote === b.dataset.a;
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    var r = bar.querySelector(".dd-read"); if (r) r.textContent = s.read ? "已读" : "";
  }
  function closeNote(bar) { var n = bar.querySelector(".dd-note"); if (n) n.remove(); }
  function askNote(el, bar, vote) {
    closeNote(bar);
    var wrap = document.createElement("div");
    wrap.className = "dd-note"; wrap.setAttribute("role", "group"); wrap.setAttribute("aria-label", "快捷原因与短评");
    var chips = document.createElement("div"); chips.className = "dd-chips";
    var chosen = new Set((state[el.dataset.sigId] || {}).reasons || []);
    (REASONS[vote] || []).forEach(function (pair) {
      var cb = document.createElement("button"); cb.type = "button"; cb.className = "dd-chip"; cb.textContent = pair[1];
      if (chosen.has(pair[0])) cb.setAttribute("aria-pressed", "true");
      cb.addEventListener("click", function (ev) {
        ev.preventDefault(); ev.stopPropagation();
        if (chosen.has(pair[0])) chosen.delete(pair[0]); else chosen.add(pair[0]);
        cb.setAttribute("aria-pressed", chosen.has(pair[0]) ? "true" : "false");
        var arr = Array.from(chosen);
        mark(el.dataset.sigId, "reasons", arr);
        send(payload(el, vote, { reasons: arr }));
      });
      chips.appendChild(cb);
    });
    var row = document.createElement("div"); row.className = "dd-note-row";
    var inp = document.createElement("input");
    inp.type = "text"; inp.maxLength = 200; inp.placeholder = "为什么？（可不写）"; inp.autocomplete = "off";
    var ok = document.createElement("button"); ok.type = "button"; ok.textContent = "发送";
    function submit() {
      var note = (inp.value || "").trim().slice(0, 200);
      if (note) {
        var o = payload(el, "comment", { note: note, vote: vote }); o.note = note;
        send(o); mark(el.dataset.sigId, "noted", 1);
      }
      closeNote(bar);
    }
    ok.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); submit(); });
    inp.addEventListener("keydown", function (ev) { if (ev.key === "Enter") { ev.preventDefault(); submit(); } else if (ev.key === "Escape") { ev.preventDefault(); closeNote(bar); } });
    wrap.addEventListener("click", function (ev) { ev.stopPropagation(); });
    row.appendChild(inp); row.appendChild(ok);
    wrap.appendChild(chips); wrap.appendChild(row);
    bar.appendChild(wrap);
  }
  function click(el, bar, a) {
    var id = el.dataset.sigId, s = state[id] || {};
    if (a === "fav") { send(payload(el, s.fav ? "unfav" : "fav")); mark(id, "fav", !s.fav); paint(bar, id); }
    else if (s.vote === a) {
      send(payload(el, "unvote")); mark(id, "vote", null); mark(id, "reasons", []); closeNote(bar); paint(bar, id);
    } else {
      send(payload(el, a)); mark(id, "vote", a); mark(id, "reasons", []); paint(bar, id); askNote(el, bar, a);
    }
  }
  function syncRemote(bars) {
    if (!DATE) return flush();
    flush().then(function () {
      return fetch(STATE_API + "?date=" + encodeURIComponent(DATE) + "&source=" + encodeURIComponent(SRC), { mode: "cors", credentials: "omit" });
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.states) return;
        var pending = pendingIds();
        bars.forEach(function (p) {
          var id = p[1];
          if (pending[id]) return;
          var rs = d.states[id];
          if (rs) {
            state[id] = {
              vote: rs.vote || null,
              fav: !!rs.fav,
              read: rs.read ? 1 : 0,
              reasons: Array.isArray(rs.vote_reasons) ? rs.vote_reasons : (Array.isArray(rs.reasons) ? rs.reasons : []),
              noted: rs.comment ? 1 : 0
            };
          } else {
            delete state[id];
          }
        });
        sv(KEY, state);
        bars.forEach(function (p) { paint(p[0], p[1]); });
      }).catch(function () {});
  }
  function css() {
    if (document.getElementById("dd-sig-css")) return;
    var st = document.createElement("style"); st.id = "dd-sig-css";
    st.textContent = ".dd-sig{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px;font:13px/1.2 system-ui,sans-serif;position:relative;z-index:2}" +
      ".dd-sig button[data-a]{all:unset;cursor:pointer;box-sizing:border-box;display:inline-flex;align-items:center;justify-content:center;" +
      "width:44px;height:44px;min-width:44px;min-height:44px;padding:0;border:1.5px solid currentColor;border-radius:999px;" +
      "background:transparent;opacity:.5;color:inherit;touch-action:manipulation;-webkit-tap-highlight-color:transparent}" +
      ".dd-sig button[data-a] svg{display:block;width:20px;height:20px;pointer-events:none}" +
      ".dd-sig button[data-a][aria-pressed=true]{opacity:1;background:currentColor;border-color:currentColor}" +
      ".dd-sig button[data-a][aria-pressed=true] svg,.dd-sig button[data-a][aria-pressed=true] svg path{fill:var(--bg,#fff);color:var(--bg,#fff)}" +
      ".dd-sig button:focus-visible{outline:2px solid currentColor;outline-offset:2px}" +
      ".dd-sig .dd-read{opacity:.5;font-size:12px;margin-left:4px}" +
      ".dd-sig .dd-note{display:flex;flex-direction:column;flex:1 1 100%;gap:6px;margin-top:4px;max-width:100%}" +
      ".dd-sig .dd-chips{display:flex;flex-wrap:wrap;gap:6px}" +
      ".dd-sig .dd-chip{all:unset;cursor:pointer;padding:6px 11px;min-height:32px;border:1px solid currentColor;border-radius:999px;font-size:12px;opacity:.7;touch-action:manipulation}" +
      ".dd-sig .dd-chip[aria-pressed=true]{opacity:1;background:currentColor;color:var(--bg,#fff)}" +
      ".dd-sig .dd-note-row{display:flex;gap:6px;align-items:center}" +
      ".dd-sig .dd-note input{flex:1 1 auto;min-width:0;min-height:44px;box-sizing:border-box;padding:8px 10px;border:1px solid currentColor;border-radius:8px;background:transparent;color:inherit;font:16px/1.3 system-ui,sans-serif}" +
      ".dd-sig .dd-note button:not(.dd-chip){all:unset;cursor:pointer;min-width:44px;min-height:44px;padding:0 12px;border:1px solid currentColor;border-radius:8px;opacity:.8;display:inline-flex;align-items:center;justify-content:center;touch-action:manipulation;flex:0 0 auto}" +
      "@media (prefers-color-scheme:dark){" +
      ".dd-sig button[data-a][aria-pressed=true] svg,.dd-sig button[data-a][aria-pressed=true] svg path{fill:var(--bg,#111);color:var(--bg,#111)}" +
      ".dd-sig .dd-chip[aria-pressed=true]{color:var(--bg,#111)}" +
      "}";
    document.head.appendChild(st);
  }
  function init() {
    css();
    var els = document.querySelectorAll("[data-sig-id]"), bars = [];
    var io = "IntersectionObserver" in window ? new IntersectionObserver(function (es) {
      es.forEach(function (e) {
        var el = e.target;
        if (e.isIntersecting) el._t = setTimeout(function () {
          var id = el.dataset.sigId;
          if (!(state[id] || {}).read) { send(payload(el, "read")); mark(id, "read", 1); paint(el._bar, id); }
          io.unobserve(el);
        }, 2000); else clearTimeout(el._t);
      });
    }, { threshold: 0.6 }) : null;
    Array.prototype.forEach.call(els, function (el) {
      var id = el.dataset.sigId; if (!/^[A-Za-z0-9][A-Za-z0-9._:\/@#+\-]{0,199}$/.test(id)) return;
      var bar = el.querySelector("[data-sig-bar]") || el.appendChild(document.createElement("div"));
      bar.classList.add("dd-sig"); bar.setAttribute("role", "group"); bar.setAttribute("aria-label", "反馈");
      BTN.forEach(function (x) {
        var b = document.createElement("button"); b.type = "button"; b.dataset.a = x[0];
        b.innerHTML = x[1]; b.title = x[2]; b.setAttribute("aria-label", x[2]);
        b.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); click(el, bar, x[0]); });
        bar.appendChild(b);
      });
      var r = document.createElement("span"); r.className = "dd-read"; bar.appendChild(r);
      el._bar = bar; paint(bar, id); bars.push([bar, id]);
      Array.prototype.forEach.call(el.querySelectorAll("a[href^='http']"), function (a) {
        a.addEventListener("click", function () { if (!(state[id] || {}).open) { send(payload(el, "open")); mark(id, "open", 1); } });
      });
      if (io) io.observe(el);
    });
    syncRemote(bars);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
