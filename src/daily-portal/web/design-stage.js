(() => {
  "use strict";

  const CATEGORY_ORDER = [
    "motion", "interaction", "card", "color_surface",
    "typography", "layout", "navigation", "component",
  ];
  const CATEGORY_META = {
    motion: { label: "动效转场", short: "动效" },
    interaction: { label: "交互手势", short: "交互" },
    card: { label: "卡片容器", short: "卡片" },
    color_surface: { label: "配色材质", short: "配色材质" },
    typography: { label: "字体排版", short: "排版" },
    layout: { label: "版式整屏", short: "版式" },
    navigation: { label: "导航层级", short: "导航" },
    component: { label: "控件反馈", short: "控件" },
  };
  const KNOB_VAR_RE = /^--?[a-zA-Z0-9_-]+$/;
  const LOCAL_PATH_RE = /^\/(?:design|favorites|api\/vault\/media(?:-file)?)\/[^\s"'<>]+$/i;
  const HEX_COLOR_RE = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
  const TYPE_SIZE_RE = /^(\d*\.?\d+)(px|r?em|pt|%)?$/i;

  const ICONS = {
    expand: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M2 14h4M10 8h4M18 16h4"/>',
    copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    external: '<path d="M7 17 17 7M7 7h10v10"/>',
    back: '<path d="M15 18l-6-6 6-6"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    close: '<path d="M18 6 6 18M6 6l12 12"/>',
    filter: '<path d="M3 6h18M7 12h10M10 18h4"/>',
    restore: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    trash: '<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>',
    play: '<polygon points="6 4 20 12 6 20 6 4" fill="currentColor" stroke="none"/>',
    palette: '<circle cx="13.5" cy="6.5" r=".6" fill="currentColor"/><circle cx="17.5" cy="10.5" r=".6" fill="currentColor"/><circle cx="8.5" cy="7.5" r=".6" fill="currentColor"/><circle cx="6.5" cy="12.5" r=".6" fill="currentColor"/><path d="M12 2a10 10 0 0 0 0 20c.9 0 1.6-.7 1.6-1.6 0-.4-.2-.8-.4-1.1-.3-.3-.4-.7-.4-1.1 0-.9.7-1.6 1.6-1.6H16c3.3 0 6-2.7 6-6 0-4.9-4.5-8.6-10-8.6Z"/>',
    star: '<path d="M12 17.27 18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21Z" fill="currentColor" stroke="none"/>',
    starLine: '<path d="m12 2 2.9 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l7.1-1.01L12 2Z"/>',
    comment: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    chevronDown: '<path d="m6 9 6 6 6-6"/>',
    sparkles: '<path d="m12 3-1.6 4.4L6 9l4.4 1.6L12 15l1.6-4.4L18 9l-4.4-1.6L12 3Z"/><path d="M5 18l.8 2.2L8 21l-2.2.8L5 24l-.8-2.2L2 21l2.2-.8L5 18Z" transform="translate(0 -2) scale(.85)"/>',
    code: '<path d="m8 6-6 6 6 6M16 6l6 6-6 6"/>',
  };

  function icon(name, size = 16) {
    const body = ICONS[name] || "";
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  function safeUrl(u, allowLocal = false) {
    const s = String(u || "").trim();
    if (!s || /[\u0000-\u001f\u007f]/.test(s)) return "";
    if (/^https?:\/\//i.test(s)) {
      try {
        const parsed = new URL(s);
        return (parsed.protocol === "http:" || parsed.protocol === "https:") ? parsed.href : "";
      } catch (_) {
        return "";
      }
    }
    if (allowLocal && LOCAL_PATH_RE.test(s) && !/(?:\.\.|%2e|\\|%5c)/i.test(s)) return s;
    return "";
  }

  function safeCssBg(val, fallback = "#f3f4f6") {
    const s = String(val || "").trim();
    if (!s || /[;"<>\\{}]|\/\*|(?:url|image-set|cross-fade)\s*\(|<\/style/i.test(s)) return fallback;
    return s;
  }

  function categoryLabel(cat, short = false) {
    const info = CATEGORY_META[String(cat || "").trim().toLowerCase()];
    if (!info) return "";
    return short ? info.short : info.label;
  }

  function normalizeKnobs(rawKnobs) {
    if (!Array.isArray(rawKnobs)) return [];
    const out = [];
    for (const k of rawKnobs) {
      if (!k || typeof k !== "object") continue;
      let v = String(k.var || k.name || "").trim();
      if (!v || !KNOB_VAR_RE.test(v)) continue;
      if (!v.startsWith("--")) v = "--" + v.replace(/^-+/, "");
      out.push({
        var: v,
        label: String(k.label || v),
        type: k.type === "color" ? "color" : (k.type === "select" ? "select" : "range"),
        min: k.min ?? 0,
        max: k.max ?? 100,
        step: k.step ?? 1,
        value: k.value ?? k.default ?? (k.type === "color" ? "#181715" : 50),
        unit: String(k.unit || ""),
        options: Array.isArray(k.options) ? k.options : [],
      });
    }
    return out;
  }

  function contrastOn(hex) {
    const m = String(hex || "").trim().match(/^#?([0-9a-f]{6}|[0-9a-f]{3})$/i);
    if (!m) return { fg: "#181715", ratio: null };
    let h = m[1];
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    const ch = [0, 2, 4].map(i => {
      const v = parseInt(h.slice(i, i + 2), 16) / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    const lum = 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
    const rWhite = 1.05 / (lum + 0.05);
    const rDark = (lum + 0.05) / 0.068;
    return rWhite >= rDark
      ? { fg: "#fbfbfa", ratio: rWhite.toFixed(1) }
      : { fg: "#151514", ratio: rDark.toFixed(1) };
  }

  function extractMedia(item) {
    const p = item.payload || {};
    const raw = [];
    if (Array.isArray(item.media) && item.media.length) raw.push(...item.media);
    else if (Array.isArray(p.media) && p.media.length) raw.push(...p.media);
    else if (Array.isArray(item.parent_media) && item.parent_media.length) raw.push(...item.parent_media);
    else if (item.parent && Array.isArray(item.parent.media) && item.parent.media.length) raw.push(...item.parent.media);

    const out = [];
    const seen = new Set();
    const push = (kind, src, poster, encoded) => {
      const s = safeUrl(src, true);
      const po = safeUrl(poster, true);
      const key = `${kind}:${s || po}`;
      if ((!s && !po) || seen.has(key)) return;
      seen.add(key);
      const isVaultStream = /^\/api\/vault\/media(?:-file)?\//i.test(s);
      out.push({ kind, src: s, poster: po, encoded: isVaultStream ? "" : (encoded || "") });
    };
    for (const m of raw) {
      if (!m || typeof m !== "object") continue;
      const src = m.signed_src || m.src || "";
      const poster = m.signed_poster || m.poster || "";
      const isVid = m.kind === "video" || /\.(?:mp4|webm|mov)(?:\.b64)?(?:\?|$)/i.test(src) || m.encoded === "b64";
      push(isVid ? "video" : "image", src, poster, m.encoded || (src.includes(".b64") ? "b64" : ""));
    }
    if (!out.length) {
      if (p.video_src) push("video", p.video_src, p.poster || p.preview_img || "");
      else if (p.video_b64) push("video", p.video_b64, p.poster || p.preview_img || "", "b64");
      for (const k of ["preview_img", "poster", "thumb"]) {
        if (p[k]) push("image", p[k], "");
      }
    }
    return out;
  }

  function getField(item, key) {
    if (item[key] !== undefined && item[key] !== null) return item[key];
    if (item.payload && item.payload[key] !== undefined && item.payload[key] !== null) return item.payload[key];
    return null;
  }

  function buildDemoSrcdoc(item, opts = {}) {
    const html = String(getField(item, "demo_html") || "").trim();
    const kind = String(item.kind || item.platform || "web").toLowerCase();
    const isMac = kind === "macos";
    const isFull = /data-stage\s*=\s*["']full["']/i.test(html);
    const hasOwnFrame = isFull || /\bmac-win\b/i.test(html) || /border-radius\s*:\s*(?:1[0-9]|2[0-9])\s*px/i.test(html);
    const inner = isMac && !hasOwnFrame
      ? `<div class="mac-win"><div class="mac-bar"><i></i><i></i><i></i><span>${esc(item.brand || item.author || item.title)}</span></div><div class="mac-body">${html}</div></div>`
      : html;
    const bg = safeCssBg(getField(item, "stage_bg"), "#f3f4f6");
    const dwRaw = Number(getField(item, "design_width") || 0);
    const designW = Number.isFinite(dwRaw) && dwRaw >= 260 && dwRaw <= 960 ? dwRaw : 0;
    const fixedScaleRaw = Number(getField(item, "demo_scale") || 0);
    const fixedScale = Number.isFinite(fixedScaleRaw) && fixedScaleRaw >= 0.35 && fixedScaleRaw <= 1.2 ? fixedScaleRaw : 0;
    const itemIdJson = JSON.stringify(item.item_id || item.element_id || "").replace(/</g, "\\u003c");
    const fitCard = !opts.thumbnail && !!opts.fitCard;
    const isCompact = !!opts.thumbnail || fitCard;
    const pad = isFull ? "0" : (isCompact ? "10px" : "14px");
    const ov = isCompact ? "hidden" : "auto";
    const fitCardRule = fitCard ? "\nhtml,body{overflow:hidden!important;overscroll-behavior:auto}" : "";
    return `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}
html{margin:0;width:100%;height:100%;background:${bg}}
body{margin:0;width:100%;min-height:100%;height:${isCompact ? "100%" : "auto"};display:flex;flex-direction:column;padding:${pad};overflow-x:hidden;overflow-y:${ov};font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Noto Sans SC",sans-serif;background:${bg};color:#151514;-webkit-font-smoothing:antialiased}${fitCardRule}
.ds-stage-box{position:relative;flex:none;width:100%;margin:auto;display:flex;align-items:center;justify-content:center}
.ds-scale-host{flex:none;width:${designW ? designW + "px" : "100%"};max-width:${designW ? "none" : "100%"};display:grid;place-items:center;transform-origin:top left}
.mac-win{width:min(100%,420px);border-radius:14px;background:rgba(255,255,255,.94);border:1px solid rgba(0,0,0,.09);box-shadow:0 2px 6px rgba(0,0,0,.05),0 16px 36px -20px rgba(0,0,0,.28);overflow:hidden}
.mac-bar{height:30px;padding:0 12px;display:flex;align-items:center;gap:6px;background:rgba(244,244,246,.92);border-bottom:1px solid rgba(0,0,0,.07);font-size:11.5px;color:#52525b}
.mac-bar i{width:10px;height:10px;border-radius:999px;display:inline-block;background:#ff5f57}
.mac-bar i:nth-child(2){background:#febc2e}.mac-bar i:nth-child(3){background:#28c840}
.mac-bar span{margin-left:6px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mac-body{padding:14px}
.replay{position:fixed;right:10px;bottom:10px;z-index:20;border:1px solid rgba(24,23,21,.16);background:rgba(255,255,255,.88);color:#181715;border-radius:999px;padding:6px 12px;font:500 12px/1 inherit;cursor:pointer;-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px)}
@media (prefers-reduced-motion:reduce){*{animation-duration:.01ms!important;transition-duration:.01ms!important}}
</style></head><body><div class="ds-stage-box" id="ds-box"><div class="ds-scale-host" id="ds-host">${inner}</div></div>
<script>
const ITEM_ID=${itemIdJson};
const DESIGN_W=${designW};
const FIXED_SCALE=${fixedScale};
const FIT_BOUNDS=${isCompact ? "true" : "false"};
let fitting=false;
function fitHost(){
  if(fitting)return;
  fitting=true;
  try{
    const box=document.getElementById("ds-box");
    const host=document.getElementById("ds-host");
    if(!box||!host)return;
    box.style.width="";
    box.style.height="";
    host.style.position="";
    host.style.left="";
    host.style.top="";
    host.style.width="";
    host.style.maxWidth="";
    host.style.transform="";
    const pad=${isFull ? 0 : (isCompact ? 20 : 28)};
    const vw=document.documentElement.clientWidth||window.innerWidth;
    const vh=document.documentElement.clientHeight||window.innerHeight;
    if(vw<1||vh<1)return;
    const aw=Math.max(120,vw-pad);
    const ah=Math.max(120,vh-pad);
    const r=host.getBoundingClientRect();
    const baseW=DESIGN_W||r.width;
    let cw=0;
    for(const el of host.children||[]){
      if(!el||typeof el.getBoundingClientRect!=="function")continue;
      if(typeof getComputedStyle==="function"&&getComputedStyle(el).position==="fixed")continue;
      const cr=el.getBoundingClientRect();
      if(cr.width>cw)cw=cr.width;
    }
    const childW=cw>baseW+0.05?Math.ceil(cw):0;
    const sw=host.scrollWidth>Math.ceil(baseW)?host.scrollWidth:0;
    const nw=Math.max(1,baseW,sw,childW);
    const nh=Math.max(1,Math.max(r.height,host.scrollHeight));
    let sc=FIXED_SCALE||1;
    if(nw>aw)sc=Math.min(sc,aw/nw);
    if(FIT_BOUNDS&&nh>ah)sc=Math.min(sc,ah/nh);
    if(sc<0.995){
      box.style.width=(nw*sc).toFixed(2)+"px";
      box.style.height=(nh*sc).toFixed(2)+"px";
      host.style.position="absolute";
      host.style.left="0";
      host.style.top="0";
      host.style.width=nw+"px";
      host.style.maxWidth="none";
      host.style.transform="scale("+sc.toFixed(4)+")";
    }else if(baseW>0&&nw>baseW+0.5){
      host.style.width=nw+"px";
      host.style.maxWidth="none";
    }
  }finally{
    fitting=false;
  }
}
if(typeof ResizeObserver!=="undefined")new ResizeObserver(fitHost).observe(document.documentElement);
window.addEventListener("resize",fitHost);
window.addEventListener("load",fitHost);
if(document.fonts&&document.fonts.ready)document.fonts.ready.then(fitHost);
if(typeof requestAnimationFrame==="function")requestAnimationFrame(fitHost);
setTimeout(fitHost,40);
document.addEventListener("pointerdown",()=>{try{parent.postMessage({type:"engaged",id:ITEM_ID},"*")}catch(_){}},{passive:true});
window.addEventListener("message",e=>{
  if(e.source!==window.parent)return;
  if(!e.data||e.data.type!=="knob")return;
  const r=document.querySelector(".demo")||document.body;
  Object.entries(e.data.vars||{}).forEach(([k,v])=>{
    if(/^--[a-zA-Z0-9_-]+$/.test(k))r.style.setProperty(k,String(v));
  });
  r.dispatchEvent(new CustomEvent("knob",{bubbles:true}));
  requestAnimationFrame(fitHost);
});
document.querySelectorAll(".replay").forEach(b=>b.addEventListener("click",()=>{
  const r=document.querySelector("[data-replay]")||document.body;
  r.classList.remove("play");void r.offsetWidth;r.classList.add("play");
  r.dispatchEvent(new Event("replay"));
}));
setTimeout(()=>{const r=document.querySelector("[data-replay]");if(r){r.classList.add("play");r.dispatchEvent(new Event("replay"));}},120);
<\/script></body></html>`;
  }

  function injectStyles() {
    if (document.getElementById("dd-design-stage-css")) return;
    const st = document.createElement("style");
    st.id = "dd-design-stage-css";
    st.textContent = `
.ds-wrap{position:relative;width:100%;height:100%;display:flex;align-items:center;justify-content:center;overflow:hidden;background:color-mix(in srgb,var(--fg) 4%,var(--surface))}
.ds-pane{width:100%;height:100%;display:flex;align-items:center;justify-content:center;position:relative}
.ds-pane[hidden]{display:none}
.ds-demo-frame{width:100%;height:100%;border:0;display:block;background:transparent}
.ds-wrap.is-thumb .ds-demo-frame{pointer-events:none}
.ds-media-web{width:100%;height:100%;position:relative;display:flex;align-items:center;justify-content:center;background:color-mix(in srgb,var(--fg) 5%,var(--bg))}
.ds-media-web img,.ds-media-web video{width:100%;height:100%;object-fit:contain;display:block}
.ds-wrap.is-thumb .ds-media-web img,.ds-wrap.is-thumb .ds-media-web video{object-fit:cover;object-position:top center}
.ds-app-frame{height:calc(100% - 16px);max-height:100%;width:auto;max-width:100%;aspect-ratio:9/19.5;border-radius:24px;overflow:hidden;background:#111;position:relative;box-shadow:0 14px 36px -18px rgba(0,0,0,.45),0 0 0 1px rgba(128,128,128,.22)}
.ds-wrap.is-thumb .ds-app-frame{height:calc(100% - 14px);border-radius:16px}
.ds-app-frame img,.ds-app-frame video{width:100%;height:100%;object-fit:cover;display:block}
.ds-vid-tap{position:absolute;inset:0;border:0;background:transparent;cursor:pointer;display:grid;place-items:center}
.ds-vid-tap span{display:inline-flex;align-items:center;gap:6px;padding:8px 14px;border-radius:999px;font:600 12px/1 inherit;background:rgba(24,23,21,.78);color:#fff;-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px);opacity:0;transition:opacity .2s var(--ease)}
.ds-paused .ds-vid-tap span{opacity:1}
.ds-play-pip{position:absolute;right:8px;bottom:8px;width:28px;height:28px;border-radius:999px;background:rgba(24,23,21,.72);color:#fff;display:grid;place-items:center;pointer-events:none}
.ds-hud{position:absolute;top:10px;right:10px;z-index:12;display:flex;align-items:center;gap:6px}
.ds-seg{display:inline-flex;align-items:center;padding:2px;border-radius:999px;background:color-mix(in srgb,var(--surface) 88%,transparent);border:1px solid var(--border);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);box-shadow:0 6px 18px -12px rgba(0,0,0,.35)}
.ds-seg button{border:0;background:transparent;color:var(--muted);font:600 11.5px/1 inherit;padding:6px 10px;min-height:28px;border-radius:999px;cursor:pointer;transition:background .18s var(--ease),color .18s var(--ease)}
.ds-seg button[aria-selected="true"]{background:var(--fg);color:var(--surface)}
.ds-expand{width:34px;height:34px;border-radius:999px;border:1px solid var(--border);background:color-mix(in srgb,var(--surface) 88%,transparent);color:var(--fg);display:inline-flex;align-items:center;justify-content:center;cursor:pointer;-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);box-shadow:0 6px 18px -12px rgba(0,0,0,.35);transition:transform .16s var(--ease)}
.ds-expand:active{transform:scale(.93)}
.ds-palette{width:100%;height:100%;display:flex;align-items:stretch}
.ds-swatch{flex:1 1 0;min-width:0;border:0;padding:12px 10px;display:flex;flex-direction:column;justify-content:flex-end;align-items:flex-start;gap:2px;cursor:pointer;text-align:left;font-family:inherit;transition:flex-grow .28s var(--ease)}
.ds-swatch:hover{flex-grow:1.45}
.ds-swatch strong{font-size:12px;font-weight:600;line-height:1.2;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.ds-swatch code{font:500 11px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace;opacity:.88;font-variant-numeric:tabular-nums}
.ds-swatch small{font-size:10px;opacity:.72;font-variant-numeric:tabular-nums}
.ds-wrap.is-thumb .ds-swatch{cursor:default;padding:8px 6px}
.ds-wrap.is-thumb .ds-swatch strong,.ds-wrap.is-thumb .ds-swatch small{display:none}
.ds-type{width:100%;height:100%;padding:20px 22px;display:flex;flex-direction:column;justify-content:center;gap:12px;overflow:auto;background:var(--surface);color:var(--fg)}
.ds-wrap.is-card-fit .ds-type{overflow:hidden;justify-content:flex-start;padding:14px 16px;gap:8px}
.ds-type-row{display:flex;flex-direction:column;gap:2px;padding-bottom:10px;border-bottom:1px solid var(--border)}
.ds-type-row:last-child{border-bottom:0;padding-bottom:0}
.ds-type-meta{font:500 11px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);font-variant-numeric:tabular-nums}
.ds-atom-art{width:100%;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;padding:18px;background:color-mix(in srgb,var(--fg) 3%,var(--surface));color:var(--fg)}
.ds-atom-aa{font-size:52px;font-weight:700;letter-spacing:-.04em;line-height:1}
.ds-atom-sub{font:500 11px/1.3 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ds-atom-sheet{width:62%;height:56%;border-radius:14px;background:var(--surface);border:1px solid var(--border);box-shadow:0 2px 4px rgba(0,0,0,.05),0 12px 24px -12px rgba(0,0,0,.22)}
.ds-atom-code{width:100%;max-height:100%;overflow:hidden;font:500 11px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);white-space:pre-wrap;word-break:break-word;margin:0}
.ds-curve{width:116px;height:78px;color:var(--fg)}
`;
    document.head.appendChild(st);
  }

  // 收藏馆缩略 iframe 懒挂载与并发上限控制（避免多 iframe 卡顿）
  const MAX_THUMB_IFRAMES = 8;
  const activeThumbs = [];
  let thumbIO = null;
  function ensureThumbIO() {
    if (thumbIO || typeof IntersectionObserver === "undefined") return thumbIO;
    thumbIO = new IntersectionObserver(entries => {
      for (const e of entries) {
        const ifr = e.target;
        if (e.isIntersecting) {
          if (!ifr.getAttribute("srcdoc") && ifr._lazySrcdoc) {
            ifr.setAttribute("srcdoc", ifr._lazySrcdoc);
            const pos = activeThumbs.indexOf(ifr);
            if (pos >= 0) activeThumbs.splice(pos, 1);
            activeThumbs.push(ifr);
            while (activeThumbs.length > MAX_THUMB_IFRAMES) {
              const old = activeThumbs.shift();
              if (old && old !== ifr) old.removeAttribute("srcdoc");
            }
          }
        } else if (ifr.getAttribute("srcdoc")) {
          ifr.removeAttribute("srcdoc");
          const pos = activeThumbs.indexOf(ifr);
          if (pos >= 0) activeThumbs.splice(pos, 1);
        }
      }
    }, { rootMargin: "140px 0px" });
    return thumbIO;
  }

  function releaseMedia(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("video").forEach(v => {
      v._disposed = true;
      v._loadingB64 = false;
      try { v.pause(); } catch (_) {}
      if (v._blobUrl) {
        try { URL.revokeObjectURL(v._blobUrl); } catch (_) {}
        v._blobUrl = null;
      }
      if (v.hasAttribute("src")) {
        v.removeAttribute("src");
        try { v.load(); } catch (_) {}
      }
    });
  }

  function cleanupStage(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("iframe.ds-demo-frame").forEach(ifr => {
      if (thumbIO) thumbIO.unobserve(ifr);
      const pos = activeThumbs.indexOf(ifr);
      if (pos >= 0) activeThumbs.splice(pos, 1);
      ifr.removeAttribute("srcdoc");
    });
    releaseMedia(root);
  }

  function renderPaletteEl(palette, isThumb, onEngage) {
    const box = document.createElement("div");
    box.className = "ds-palette";
    palette.slice(0, 6).forEach(entry => {
      const hex = String(typeof entry === "string" ? entry : (entry.hex || "")).trim();
      if (!hex) return;
      const c = contrastOn(hex);
      const btn = document.createElement(isThumb ? "div" : "button");
      if (!isThumb) btn.type = "button";
      btn.className = "ds-swatch";
      btn.style.background = safeCssBg(hex, "#e5e5e5");
      btn.style.color = c.fg;
      const role = typeof entry === "object" && entry.role ? entry.role : "";
      const name = typeof entry === "object" && entry.name ? entry.name : role;
      btn.innerHTML = `${name ? `<strong>${esc(name)}</strong>` : ""}<code>${esc(hex.toUpperCase())}</code>${c.ratio ? `<small>${c.ratio}:1</small>` : ""}`;
      if (!isThumb) {
        const hexUpper = hex.toUpperCase();
        btn.title = `复制 ${hexUpper}`;
        btn.onclick = async () => {
          if (onEngage) onEngage("palette_copy");
          const codeEl = btn.querySelector("code");
          try {
            await navigator.clipboard.writeText(hexUpper);
            if (codeEl) {
              clearTimeout(btn._copyTimer);
              codeEl.textContent = "已复制";
              btn._copyTimer = setTimeout(() => { codeEl.textContent = hexUpper; }, 1200);
            }
          } catch (_) {}
        };
      }
      box.appendChild(btn);
    });
    return box;
  }

  function renderTypeScaleEl(scale, isThumb) {
    const box = document.createElement("div");
    box.className = "ds-type";
    const rows = isThumb ? scale.slice(0, 3) : scale.slice(0, 5);
    rows.forEach(r => {
      if (!r || typeof r !== "object") return;
      const row = document.createElement("div");
      row.className = "ds-type-row";
      const sample = document.createElement("div");
      sample.textContent = r.sample || r.label || "Design Hierarchy 排版层级";
      const sz = isThumb ? `min(${r.size || "18px"}, 22px)` : (r.size || "18px");
      sample.style.fontSize = sz;
      if (r.weight) sample.style.fontWeight = String(r.weight);
      if (r.tracking) sample.style.letterSpacing = String(r.tracking);
      if (r.line_height) sample.style.lineHeight = String(r.line_height);
      const meta = document.createElement("span");
      meta.className = "ds-type-meta";
      meta.textContent = [r.label, r.font, r.size, r.weight ? `w${r.weight}` : "", r.tracking].filter(Boolean).join(" · ");
      row.append(sample, meta);
      box.appendChild(row);
    });
    return box;
  }

  function renderAtomThumbEl(item) {
    const swatches = Array.isArray(item.color_swatches) ? item.color_swatches : [];
    const cat = String(item.category || "").toLowerCase();
    const blob = [item.css || "", item.code || "", ...(item.params || [])].join(" ");
    if (swatches.length >= 2 || (cat === "color_surface" && swatches.length >= 1)) {
      return renderPaletteEl(swatches, true);
    }
    const art = document.createElement("div");
    art.className = "ds-atom-art";
    if (cat === "motion") {
      const bm = blob.match(/cubic-bezier\(\s*([\d.-]+)\s*,\s*([\d.-]+)\s*,\s*([\d.-]+)\s*,\s*([\d.-]+)\s*\)/i);
      const x1 = bm ? Math.max(0, Math.min(1, parseFloat(bm[1]))) : 0.22;
      const y1 = bm ? Math.max(-0.4, Math.min(1.4, parseFloat(bm[2]))) : 1;
      const x2 = bm ? Math.max(0, Math.min(1, parseFloat(bm[3]))) : 0.36;
      const y2 = bm ? Math.max(-0.4, Math.min(1.4, parseFloat(bm[4]))) : 1;
      const px = v => (12 + v * 92).toFixed(1);
      const py = v => (64 - v * 50).toFixed(1);
      art.innerHTML = `<svg class="ds-curve" viewBox="0 0 116 78" fill="none" aria-hidden="true">
        <line x1="12" y1="64" x2="104" y2="14" stroke="currentColor" stroke-opacity=".16" stroke-dasharray="3 3"/>
        <path d="M12 64 C ${px(x1)} ${py(y1)}, ${px(x2)} ${py(y2)}, 104 14" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
        <circle cx="12" cy="64" r="3" fill="currentColor"/><circle cx="104" cy="14" r="3" fill="currentColor"/>
      </svg><span class="ds-atom-sub">${esc(bm ? bm[0] : (item.motion_level || "subtle") + " motion")}</span>`;
      return art;
    }
    if (cat === "typography") {
      const sz = (blob.match(/clamp\([^)]+\)|\d+(?:\.\d+)?(?:px|rem)/i) || [""])[0];
      art.innerHTML = `<div class="ds-atom-aa">Aa</div><span class="ds-atom-sub">${esc(sz || (item.params && item.params[0]) || "Typography")}</span>`;
      return art;
    }
    if (cat === "card" || /box-shadow/i.test(blob)) {
      art.innerHTML = `<div class="ds-atom-sheet"></div><span class="ds-atom-sub">${esc((item.params && item.params[0]) || categoryLabel(cat, true) || "Surface")}</span>`;
      return art;
    }
    const snippet = (item.code || item.css || (item.params || []).join(" · ") || item.design_principle || item.summary || "").slice(0, 180);
    art.innerHTML = `<pre class="ds-atom-code">${esc(snippet)}</pre>`;
    return art;
  }

  function renderMediaEl(mediaList, item, isThumb, onEngage) {
    const first = mediaList[0];
    const kind = String(item.kind || item.platform || "web").toLowerCase();
    const isApp = kind === "app" || kind === "ios";
    const host = document.createElement("div");
    host.className = isApp ? "ds-app-frame" : "ds-media-web";
    if (first.kind === "video") {
      if (isThumb && first.poster) {
        const img = document.createElement("img");
        img.src = first.poster;
        img.alt = item.title || "";
        img.loading = "lazy";
        const pip = document.createElement("span");
        pip.className = "ds-play-pip";
        pip.innerHTML = icon("play", 12);
        host.append(img, pip);
        return host;
      }
      const v = document.createElement("video");
      v.muted = true;
      v.loop = true;
      v.playsInline = true;
      v.preload = "metadata";
      if (first.poster) v.poster = first.poster;
      if (first.encoded === "b64") v.dataset.b64 = first.src;
      else v.dataset.src = first.src;
      if (isThumb) {
        if (!first.poster && first.encoded !== "b64" && first.src) {
          v.src = first.src.includes("#") ? first.src : `${first.src}#t=0.1`;
        }
        const pip = document.createElement("span");
        pip.className = "ds-play-pip";
        pip.innerHTML = icon("play", 12);
        host.append(v, pip);
        return host;
      }
      host.classList.add("ds-paused");
      const tap = document.createElement("button");
      tap.type = "button";
      tap.className = "ds-vid-tap";
      tap.innerHTML = `<span>${icon("play", 12)} 播放 / 暂停</span>`;
      tap.onclick = () => {
        if (onEngage) onEngage("video");
        if (!v.src) {
          activateVideo(v, item, true);
          return;
        }
        if (v.paused) v.play().catch(() => {}); else v.pause();
        host.classList.toggle("ds-paused", v.paused);
      };
      v.addEventListener("play", () => host.classList.remove("ds-paused"));
      v.addEventListener("pause", () => host.classList.add("ds-paused"));
      host.append(v, tap);
      return host;
    }
    const img = document.createElement("img");
    img.src = first.src || first.poster;
    img.alt = item.title || "";
    img.loading = "lazy";
    host.appendChild(img);
    return host;
  }

  function activateVideo(vid, holder, shouldPlay = true) {
    if (!vid) return;
    vid._disposed = false;
    const wantPlay = () => (typeof shouldPlay === "function" ? !!shouldPlay() : shouldPlay !== false);
    if (vid.src) {
      if (vid.isConnected && wantPlay()) vid.play().catch(() => {});
      return;
    }
    const vSrc = safeUrl(vid.dataset.src, true);
    const vB64 = safeUrl(vid.dataset.b64, true);
    if (vSrc) {
      vid.src = vSrc;
      if (vid.isConnected && wantPlay()) vid.play().catch(() => {});
    } else if (vB64) {
      if (vid._loadingB64) return;
      vid._loadingB64 = true;
      fetch(vB64).then(r => {
        if (!r.ok) throw new Error("video fetch failed");
        return r.text();
      }).then(t => {
        vid._loadingB64 = false;
        if (!vid.isConnected || vid._disposed) return;
        const cleaned = t.replace(/^data:[^,]*,/, "").replace(/\s+/g, "");
        const s = atob(cleaned);
        const u = new Uint8Array(s.length);
        for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
        const bUrl = URL.createObjectURL(new Blob([u], { type: "video/mp4" }));
        if (!vid.isConnected || vid._disposed) {
          URL.revokeObjectURL(bUrl);
          return;
        }
        if (vid._blobUrl) URL.revokeObjectURL(vid._blobUrl);
        vid._blobUrl = bUrl;
        vid.src = bUrl;
        if (wantPlay()) vid.play().catch(() => {});
      }).catch(() => {
        vid._loadingB64 = false;
      });
    }
  }

  function pickTextField(item, key) {
    if (!item || typeof item !== "object") return "";
    const top = item[key];
    if (top !== undefined && top !== null && String(top).trim() !== "") return String(top).trim();
    const p = item.payload && typeof item.payload === "object" ? item.payload[key] : null;
    if (p !== undefined && p !== null && String(p).trim() !== "") return String(p).trim();
    return "";
  }

  // 与后端 design_collab.has_token_stage 保持同一校验口径，只接受可实际渲染的色板或字阶
  function hasValidTokenStage(item) {
    const cat = pickTextField(item, "category").toLowerCase();
    if (cat === "color_surface") {
      const palette = getField(item, "palette");
      if (!Array.isArray(palette)) return false;
      const colors = new Set();
      for (const entry of palette) {
        const raw = (entry && typeof entry === "object" && !Array.isArray(entry)) ? entry.hex : entry;
        if (typeof raw !== "string") return false;
        const trimmed = raw.trim();
        if (!HEX_COLOR_RE.test(trimmed)) return false;
        const rgb = trimmed.slice(1).toLowerCase();
        colors.add(rgb.length === 3 ? (rgb[0] + rgb[0] + rgb[1] + rgb[1] + rgb[2] + rgb[2]) : rgb);
      }
      return colors.size >= 3;
    }
    if (cat === "typography") {
      const scale = getField(item, "type_scale");
      if (!Array.isArray(scale)) return false;
      const steps = new Set();
      for (const row of scale) {
        if (!row || typeof row !== "object" || Array.isArray(row)) return false;
        const size = String(row.size ?? "").trim().toLowerCase();
        const match = size.match(TYPE_SIZE_RE);
        if (!match) return false;
        const num = Number(match[1]);
        if (!Number.isFinite(num) || num <= 0) return false;
        const unit = match[2] || "px";
        const weight = String(row.weight || "");
        steps.add(`${num}|${unit}|${weight}`);
      }
      return steps.size >= 2;
    }
    return false;
  }

  function hasExplicitKey(obj, key) {
    return Boolean(
      obj && typeof obj === "object" && !Array.isArray(obj)
      && Object.prototype.hasOwnProperty.call(obj, key) && obj[key] !== undefined,
    );
  }

  function hasHardFidelityDefect(item) {
    if (!item || typeof item !== "object") return false;
    const rawIssues = getField(item, "fidelity_issues");
    if (Array.isArray(rawIssues) && rawIssues.some(x => String(x || "").trim() !== "")) return true;
    const payload = item.payload && typeof item.payload === "object" ? item.payload : null;
    const rawCm = getField(item, "craft_meta");
    const cm = rawCm && typeof rawCm === "object" && !Array.isArray(rawCm) ? rawCm : null;
    const scores = cm && cm.scores && typeof cm.scores === "object" && !Array.isArray(cm.scores) ? cm.scores : null;
    for (const box of [item, payload, cm, scores]) {
      if (!box) continue;
      if (Array.isArray(box.hard_failures)
        ? box.hard_failures.some(x => String(x || "").trim() !== "")
        : Boolean(box.hard_failures)) {
        return true;
      }
      if (hasExplicitKey(box, "hard_pass") && box.hard_pass !== true) {
        return true;
      }
    }
    return false;
  }

  // 与后端 design_collab.demo_verification_issues 保持同一口径：
  // 未提供 craft_meta 返回 "none"（兼容未接入协作流程的复刻）；提供 craft_meta 时必须同时具备
  // 非 media_fallback、显式布尔 hard_pass===true 与达标分数（单模型 75–100，双模型 78–100）。
  function craftVerificationState(item, rawCm) {
    if (rawCm === null || rawCm === undefined) return "none";
    const cm = typeof rawCm === "object" && !Array.isArray(rawCm) ? rawCm : null;
    if (!cm) return "unverified";
    if (String(cm.winner || "").trim().toLowerCase() === "media_fallback") return "fallback";
    const scores = cm.scores && typeof cm.scores === "object" && !Array.isArray(cm.scores) ? cm.scores : {};
    const hasScoresFinal = hasExplicitKey(scores, "final");
    const hasCmFinal = hasExplicitKey(cm, "final");
    if (!hasScoresFinal && !hasCmFinal) return "unverified";
    const rawFinal = hasScoresFinal ? scores.final : cm.final;
    if (typeof rawFinal !== "number" && (typeof rawFinal !== "string" || rawFinal.trim() === "" || /^0[xbo]/i.test(rawFinal.trim()))) {
      return "invalid";
    }
    const finalScore = Number(rawFinal);
    if (!Number.isFinite(finalScore)) return "invalid";
    const mode = String(cm.mode || "").trim().toLowerCase();
    const threshold = mode === "muse_only" ? 75 : 78;
    if (finalScore < threshold || finalScore > 100) return "below_threshold";
    const payload = item && item.payload && typeof item.payload === "object" ? item.payload : null;
    const hasHardPass = [cm, scores, payload, item].some(
      box => hasExplicitKey(box, "hard_pass") && box.hard_pass === true,
    );
    if (!hasHardPass) return "unverified";
    return "verified";
  }

  function pickDefaultTrack(item, tracks) {
    if (!Array.isArray(tracks) || !tracks.length) return "";
    if (tracks.length === 1) return tracks[0].id;
    const src = item && typeof item === "object" ? item : {};
    const has = id => tracks.some(t => t && t.id === id);
    const kind = pickTextField(src, "kind").toLowerCase();
    const platform = pickTextField(src, "platform").toLowerCase();
    const isApp = kind === "app" || kind === "ios" || platform === "app" || platform === "ios";
    const fid = pickTextField(src, "fidelity").toLowerCase();
    const dview = pickTextField(src, "default_view").toLowerCase();
    const cm = getField(src, "craft_meta");
    const craftState = craftVerificationState(src, cm);
    const rawDemo = getField(src, "demo_html");
    const hasDemoContent = rawDemo === null ? has("demo") : String(rawDemo).trim().length > 0;
    const hasHardDefect = hasHardFidelityDefect(src);

    // 1. App/iOS、未验真草图/纯参考、失败、存在硬缺陷，或带复刻但协作验真未通过/缺失/回落 -> 强制首选 media
    if (
      isApp
      || fid === "sketch"
      || fid === "reference_only"
      || fid === "rejected"
      || hasHardDefect
      || (hasDemoContent && craftState !== "none" && craftState !== "verified")
    ) {
      return has("media") ? "media" : tracks[0].id;
    }

    // 2. Web / macOS 已验真复刻（含视觉类与 muse_only 高分验真）-> 首选 demo，
    //    不因旧 default_view="media" 或 craft_meta.mode="muse_only" 锁死回原图。
    if ((fid === "verified" || (!fid && craftState === "verified")) && has("demo") && hasDemoContent) {
      return "demo";
    }

    // 3. 无已验真复刻时，合规 color_surface.palette / typography.type_scale -> 首选 token
    if ((fid === "verified" || !fid) && has("token") && hasValidTokenStage(src)) {
      return "token";
    }

    // 4. 兼容未标注 fidelity 且未接入协作验真的历史条目：无硬缺陷时尊重原 default_view 或可用 demo
    if (!fid) {
      if (dview === "demo" && has("demo") && hasDemoContent) return "demo";
      if (dview === "media" && has("media")) return "media";
      if (has("demo") && hasDemoContent) return "demo";
    }

    // 5. 仅有原图/录像或不符合上述优先条件 -> 首选 media，缺失则回退实际可用轨
    return has("media") ? "media" : tracks[0].id;
  }

  function createStage(item, options = {}) {
    injectStyles();
    const isThumb = !!options.thumbnail;
    const fitCard = !isThumb && !!options.fitCard;
    const wrap = document.createElement("div");
    wrap.className = "ds-wrap" + (isThumb ? " is-thumb" : "") + (fitCard ? " is-card-fit" : "");
    const mediaList = extractMedia(item);
    const demoHtml = String(getField(item, "demo_html") || "").trim();
    const palette = getField(item, "palette");
    const typeScale = getField(item, "type_scale");
    const hasPalette = Array.isArray(palette) && palette.length > 0;
    const hasType = Array.isArray(typeScale) && typeScale.length > 0;

    const tracks = [];
    if (mediaList.length) tracks.push({ id: "media", label: "原站" });
    if (demoHtml) tracks.push({ id: "demo", label: "复刻" });
    if (hasPalette) tracks.push({ id: "token", label: "色板", kind: "palette" });
    else if (hasType) tracks.push({ id: "token", label: "字阶", kind: "type" });

    if (!tracks.length) {
      wrap.appendChild(renderAtomThumbEl(item));
      return { el: wrap, getIframe: () => null, setTrack: () => {}, postKnobs: () => {} };
    }

    const activeId = pickDefaultTrack(item, tracks);
    const panes = new Map();
    let iframeEl = null;
    let iframeLoaded = false;
    let pendingKnobs = null;

    const mountIframe = pane => {
      if (pane._mounted) return;
      pane._mounted = true;
      const ifr = document.createElement("iframe");
      ifr.className = "ds-demo-frame";
      ifr.setAttribute("sandbox", "allow-scripts");
      ifr.setAttribute("title", item.title || "设计演示");
      const srcdoc = buildDemoSrcdoc(item, { thumbnail: isThumb, fitCard });
      if (isThumb) {
        ifr.tabIndex = -1;
        ifr._lazySrcdoc = srcdoc;
        const io = ensureThumbIO();
        if (io) io.observe(ifr); else ifr.setAttribute("srcdoc", srcdoc);
      } else {
        ifr.addEventListener("load", () => {
          iframeLoaded = true;
          if (pendingKnobs && ifr.contentWindow) {
            ifr.contentWindow.postMessage({ type: "knob", vars: pendingKnobs }, "*");
          }
        });
        ifr.setAttribute("srcdoc", srcdoc);
        ifr.addEventListener("pointerdown", () => { if (options.onEngage) options.onEngage("demo"); });
      }
      pane.appendChild(ifr);
      iframeEl = ifr;
      if (options.onIframe) options.onIframe(ifr);
    };

    const setTrack = id => {
      if (!panes.has(id)) return;
      for (const t of tracks) {
        const pEl = panes.get(t.id);
        const on = t.id === id;
        pEl.hidden = !on;
        if (on && t.id === "demo") mountIframe(pEl);
        if (!on && t.id === "media") {
          const v = pEl.querySelector("video");
          if (v) try { v.pause(); } catch (_) {}
        }
      }
      wrap.querySelectorAll(".ds-seg button").forEach(b => {
        b.setAttribute("aria-selected", b.dataset.track === id ? "true" : "false");
      });
    };

    const postKnobs = vars => {
      if (!vars || !panes.has("demo")) return;
      pendingKnobs = { ...vars };
      setTrack("demo");
      if (iframeEl && iframeLoaded && iframeEl.contentWindow) {
        iframeEl.contentWindow.postMessage({ type: "knob", vars: pendingKnobs }, "*");
      }
    };

    for (const t of tracks) {
      if (isThumb && t.id !== activeId) continue;
      const pane = document.createElement("div");
      pane.className = "ds-pane";
      if (t.id === "media") pane.appendChild(renderMediaEl(mediaList, item, isThumb, options.onEngage));
      else if (t.id === "token") pane.appendChild(t.kind === "palette" ? renderPaletteEl(palette, isThumb, options.onEngage) : renderTypeScaleEl(typeScale, isThumb));
      panes.set(t.id, pane);
      wrap.appendChild(pane);
    }

    if (isThumb) {
      const pEl = panes.get(activeId);
      if (activeId === "demo") mountIframe(pEl);
      return { el: wrap, getIframe: () => iframeEl, setTrack: () => {}, postKnobs: () => {} };
    }

    if (tracks.length > 1 || options.onExpand) {
      const hud = document.createElement("div");
      hud.className = "ds-hud";
      if (tracks.length > 1) {
        const seg = document.createElement("div");
        seg.className = "ds-seg";
        seg.setAttribute("role", "tablist");
        seg.setAttribute("aria-label", "视图切换");
        for (const t of tracks) {
          const b = document.createElement("button");
          b.type = "button";
          b.setAttribute("role", "tab");
          b.dataset.track = t.id;
          b.textContent = t.label;
          b.setAttribute("aria-selected", t.id === activeId ? "true" : "false");
          b.onclick = e => {
            e.stopPropagation();
            if (options.onEngage) options.onEngage("switch_" + t.id);
            setTrack(t.id);
          };
          seg.appendChild(b);
        }
        hud.appendChild(seg);
      }
      if (options.onExpand) {
        const eb = document.createElement("button");
        eb.type = "button";
        eb.className = "ds-expand";
        eb.setAttribute("aria-label", "放大检视");
        eb.title = "放大检视";
        eb.innerHTML = icon("expand", 15);
        eb.onclick = e => {
          e.stopPropagation();
          if (options.onEngage) options.onEngage("expand");
          options.onExpand(item);
        };
        hud.appendChild(eb);
      }
      wrap.appendChild(hud);
    }

    setTrack(activeId);
    return { el: wrap, getIframe: () => iframeEl, setTrack, postKnobs };
  }

  function formatCraftBadge(craftMeta, fidelity) {
    const cm = craftMeta && typeof craftMeta === "object" ? craftMeta : null;
    const fid = String(fidelity || "").toLowerCase();
    if (cm && cm.mode) {
      const sc = cm.scores && cm.scores.final != null ? ` · ${Math.round(cm.scores.final)}` : "";
      if (cm.mode === "muse_only") return { text: "单模型待复核", tone: "warn" };
      if (cm.winner === "media_fallback") return { text: "原站实拍", tone: "neutral" };
      if (String(cm.mode).startsWith("dual")) return { text: `双模型${sc}`, tone: "good" };
    }
    if (fid === "sketch") return { text: "概念草图", tone: "warn" };
    if (fid === "reference_only") return { text: "原站实拍", tone: "neutral" };
    return null;
  }

  function cleanSummary(summary, title) {
    let s = String(summary || "").replace(/\s+/g, " ").trim();
    if (!s) return "";
    // 剥离历史 gh-pages HTML 粗回填自带的 "Web 交互 <title>" 重复前缀
    s = s.replace(/^(?:Web|App|macOS)\s+(?:交互|界面|兼具)\s+/i, "");
    const t = String(title || "").trim();
    if (t && s.startsWith(t)) {
      s = s.slice(t.length).replace(/^[\s·—:-]+/, "");
    }
    return s;
  }

  function buildAiPrompt(item) {
    const lines = [`请参考以下收藏设计元素，将其设计思路与质感适配到当前项目的 theme tokens 中实现「${item.title || ""}」：`];
    const plat = item.platform || item.kind;
    const cat = categoryLabel(getField(item, "category"));
    if (plat || cat) lines.push(`- 平台与类型：${[plat, cat].filter(Boolean).join(" / ")}`);
    if (item.url) lines.push(`- 参考来源：${item.url}`);
    const principle = getField(item, "design_principle");
    if (principle) lines.push(`- 设计原理：${principle}`);
    const how = getField(item, "how");
    if (how) lines.push(`- 交互方式：${how}`);
    const params = getField(item, "params");
    if (Array.isArray(params) && params.length) lines.push(`- 关键参数：${params.join("；")}`);
    const palette = getField(item, "palette");
    if (Array.isArray(palette) && palette.length) {
      lines.push("- 色板参考：" + palette.map(c => (typeof c === "string" ? c : `${c.role || c.name || "color"} ${c.hex || ""}`.trim())).filter(Boolean).join("，"));
    }
    const typeScale = getField(item, "type_scale");
    if (Array.isArray(typeScale) && typeScale.length) {
      lines.push("- 字阶参考：" + typeScale.map(t => `${t.label}: ${t.size}/${t.weight || 400} ${t.tracking || ""}`.trim()).join("；"));
    }
    const adapt = getField(item, "adapt_notes");
    if (adapt) lines.push(`- 迁移建议：${adapt}`);
    const avoid = getField(item, "avoid_when");
    if (avoid) lines.push(`- 避免场景：${avoid}`);
    const code = getField(item, "code") || [item.css, item.js].filter(Boolean).join("\n\n");
    if (code) lines.push("", "参考代码：", "```", String(code).trim(), "```");
    return lines.join("\n");
  }

  const api = {
    CATEGORY_ORDER,
    CATEGORY_META,
    icon,
    esc,
    safeUrl,
    categoryLabel,
    normalizeKnobs,
    extractMedia,
    buildDemoSrcdoc,
    hasValidTokenStage,
    pickDefaultTrack,
    createStage,
    activateVideo,
    releaseMedia,
    cleanupStage,
    formatCraftBadge,
    cleanSummary,
    buildAiPrompt,
  };
  if (typeof window !== "undefined") window.DiaoDesignStage = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
