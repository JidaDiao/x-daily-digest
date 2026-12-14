"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STAGE_PATH = path.resolve(__dirname, "../src/daily-portal/web/design-stage.js");
const DS = require(STAGE_PATH);

const SAMPLE_DEMO = '<div class="demo"><style>.demo{padding:20px;border-radius:12px}</style><button>Go</button></div>';
const VALID_PALETTE = ["#123", { hex: "#f5f5f7", role: "surface" }, "#fb0"];
const VALID_SCALE = [
  { label: "H1", size: "24px", weight: 700, font: "Inter", tracking: "-0.02em", line_height: "1.15" },
  { label: "Body", size: "16px", weight: 400 },
];

const MEDIA_DEMO = [{ id: "media", label: "原站" }, { id: "demo", label: "复刻" }];
const MEDIA_TOKEN = [{ id: "media", label: "原站" }, { id: "token", label: "色板", kind: "palette" }];
const MEDIA_TYPE = [{ id: "media", label: "原站" }, { id: "token", label: "字阶", kind: "type" }];
const ALL_PALETTE = [...MEDIA_DEMO, { id: "token", label: "色板", kind: "palette" }];
const ALL_TYPE = [...MEDIA_DEMO, { id: "token", label: "字阶", kind: "type" }];

test("browser script loading exposes window.DiaoDesignStage without CommonJS globals", () => {
  const code = fs.readFileSync(STAGE_PATH, "utf8");
  const sandbox = { window: {} };
  vm.runInNewContext(code, sandbox, { filename: "design-stage.js" });
  const api = sandbox.window.DiaoDesignStage;
  assert.ok(api, "window.DiaoDesignStage should be defined");
  for (const key of [
    "CATEGORY_ORDER", "CATEGORY_META", "pickDefaultTrack", "hasValidTokenStage",
    "createStage", "buildDemoSrcdoc", "formatCraftBadge", "buildAiPrompt",
  ]) {
    assert.ok(key in api, `expected window.DiaoDesignStage.${key}`);
  }
  assert.deepEqual(Array.from(api.CATEGORY_ORDER), [
    "motion", "interaction", "card", "color_surface",
    "typography", "layout", "navigation", "component",
  ]);
});

test("dual-model verified replicas default to demo across Web/macOS and all 8 categories", () => {
  const modes = ["dual_bakeoff", "dual_critic", "dual_review"];
  const cats = [
    "motion", "interaction", "card", "color_surface",
    "typography", "layout", "navigation", "component",
  ];
  cats.forEach((category, idx) => {
    const mode = modes[idx % modes.length];
    const kind = idx % 2 === 0 ? "Web" : "macOS";
    const tracks = category === "color_surface" ? ALL_PALETTE : (category === "typography" ? ALL_TYPE : MEDIA_DEMO);
    const item = {
      kind,
      category,
      payload: {
        demo_html: SAMPLE_DEMO,
        fidelity: "verified",
        fidelity_issues: [],
        default_view: "demo",
        palette: category === "color_surface" ? VALID_PALETTE : undefined,
        type_scale: category === "typography" ? VALID_SCALE : undefined,
        craft_meta: { mode, winner: "grok", hard_pass: true, scores: { final: 84 } },
      },
    };
    assert.equal(DS.pickDefaultTrack(item, tracks), "demo", `${kind}/${category}/${mode}`);
  });
});

test("muse_only high-score verified replicas default to demo and are not locked back to media", () => {
  const cases = [
    {
      name: "feed payload shape with stale default_view=media",
      item: {
        kind: "Web",
        category: "interaction",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          default_view: "media",
          craft_meta: { mode: "muse_only", winner: "muse", hard_pass: true, scores: { final: 75 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "vault top-level shape on macOS visual category (layout) with stale default_view=media",
      item: {
        platform: "macOS",
        category: "layout",
        demo_html: SAMPLE_DEMO,
        fidelity: "verified",
        default_view: "media",
        craft_meta: { mode: "muse_only", winner: "muse", hard_pass: true, scores: { final: 82 } },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "historical muse_only verified record without fidelity field and old default_view=media",
      item: {
        kind: "Web",
        category: "card",
        payload: {
          demo_html: SAMPLE_DEMO,
          default_view: "media",
          craft_meta: { mode: "muse_only", winner: "muse", hard_pass: true, scores: { final: 79 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "verified muse_only color_surface with palette still prefers demo over media and token",
      item: {
        kind: "Web",
        category: "color_surface",
        payload: {
          demo_html: SAMPLE_DEMO,
          palette: VALID_PALETTE,
          fidelity: "verified",
          default_view: "media",
          craft_meta: { mode: "muse_only", winner: "muse", hard_pass: true, scores: { final: 80 } },
        },
      },
      tracks: ALL_PALETTE,
    },
  ];

  for (const tc of cases) {
    assert.equal(DS.pickDefaultTrack(tc.item, tc.tracks), "demo", tc.name);
  }
});

test("color_surface and typography prefer demo when verified replica exists, token when only compliant stage exists", () => {
  // With verified demo (even if incoming default_view=token, aligned with backend default_design_view)
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { demo_html: SAMPLE_DEMO, palette: VALID_PALETTE, fidelity: "verified", default_view: "token" },
    }, ALL_PALETTE),
    "demo",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "typography",
      payload: { demo_html: SAMPLE_DEMO, type_scale: VALID_SCALE, fidelity: "verified", default_view: "token" },
    }, ALL_TYPE),
    "demo",
  );

  // Without verified demo, compliant palette / type_scale -> token (even with stale default_view=media)
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { palette: VALID_PALETTE, fidelity: "verified", default_view: "media" },
    }, MEDIA_TOKEN),
    "token",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "typography",
      payload: { type_scale: VALID_SCALE, fidelity: "verified", default_view: "token" },
    }, MEDIA_TYPE),
    "token",
  );
  // Explicit whitespace demo_html counts as no demo -> token
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { demo_html: "   ", palette: VALID_PALETTE, fidelity: "verified" },
    }, ALL_PALETTE),
    "token",
  );
  // Same numeric size with distinct font weights counts as 2 distinct type_scale steps
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "typography",
      payload: {
        type_scale: [{ size: "16px", weight: 400 }, { size: "16px", weight: 700 }],
        fidelity: "verified",
      },
    }, MEDIA_TYPE),
    "token",
  );

  // Non-compliant palette / type_scale must fall back to media
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { palette: ["#123", "#112233", "#fff"], fidelity: "verified", default_view: "token" },
    }, MEDIA_TOKEN),
    "media",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { palette: ["#111", "#222", "#333", "rgb(0,0,0)"], fidelity: "verified" },
    }, MEDIA_TOKEN),
    "media",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "typography",
      payload: { type_scale: [{ size: "0px" }, { size: "16px" }], fidelity: "verified", default_view: "token" },
    }, MEDIA_TYPE),
    "media",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "typography",
      payload: { type_scale: [{ size: "16px" }, { size: "16" }], fidelity: "verified" },
    }, MEDIA_TYPE),
    "media",
  );
  // Non-token category with palette array does not auto-select token
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "card",
      payload: { palette: VALID_PALETTE, fidelity: "verified" },
    }, MEDIA_TOKEN),
    "media",
  );
});

test("App/iOS, sketch, reference_only, rejected, and hard defects always fall back to media", () => {
  const cases = [
    {
      name: "App kind even with verified demo and default_view=demo",
      item: { kind: "App", category: "interaction", payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", default_view: "demo" } },
      tracks: MEDIA_DEMO,
    },
    {
      name: "iOS platform even with Web kind and verified demo",
      item: { kind: "Web", platform: "iOS", category: "motion", payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", default_view: "demo" } },
      tracks: MEDIA_DEMO,
    },
    {
      name: "payload.platform=ios with compliant color palette",
      item: { category: "color_surface", payload: { platform: "ios", palette: VALID_PALETTE, fidelity: "verified", default_view: "token" } },
      tracks: MEDIA_TOKEN,
    },
    {
      name: "sketch fidelity stays media even with default_view=demo",
      item: { kind: "Web", category: "motion", payload: { demo_html: SAMPLE_DEMO, fidelity: "sketch", default_view: "demo" } },
      tracks: MEDIA_DEMO,
    },
    {
      name: "reference_only fidelity stays media even with compliant palette",
      item: { kind: "Web", category: "color_surface", payload: { palette: VALID_PALETTE, fidelity: "reference_only", default_view: "token" } },
      tracks: MEDIA_TOKEN,
    },
    {
      name: "rejected fidelity stays media",
      item: { kind: "Web", category: "component", payload: { demo_html: SAMPLE_DEMO, fidelity: "rejected" } },
      tracks: MEDIA_DEMO,
    },
    {
      name: "non-empty fidelity_issues forces media",
      item: {
        kind: "Web",
        category: "interaction",
        payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", fidelity_issues: ["horizontal_overflow"], default_view: "demo" },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "craft_meta.hard_pass=false forces media",
      item: {
        kind: "Web",
        category: "interaction",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "muse_only", hard_pass: false, scores: { final: 88 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "hard_failures array forces media",
      item: {
        kind: "Web",
        category: "component",
        payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", hard_failures: ["pageerror"] },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "craft_meta.winner=media_fallback forces media",
      item: {
        kind: "Web",
        category: "layout",
        payload: { demo_html: SAMPLE_DEMO, craft_meta: { mode: "dual_critic", winner: "media_fallback" } },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "legacy item with below-threshold muse_only score stays media",
      item: {
        kind: "Web",
        category: "motion",
        payload: { demo_html: SAMPLE_DEMO, craft_meta: { mode: "muse_only", hard_pass: true, scores: { final: 74.9 } } },
      },
      tracks: MEDIA_DEMO,
    },
  ];

  for (const tc of cases) {
    assert.equal(DS.pickDefaultTrack(tc.item, tc.tracks), "media", tc.name);
  }
});

test("missing preferred track falls back cleanly to available tracks", () => {
  // Verified color_surface wants demo, demo missing -> falls back to compliant token
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { demo_html: SAMPLE_DEMO, palette: VALID_PALETTE, fidelity: "verified" },
    }, MEDIA_TOKEN),
    "token",
  );
  // Verified layout wants demo, demo missing -> falls back to media
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "layout",
      payload: { demo_html: SAMPLE_DEMO, fidelity: "verified" },
    }, MEDIA_TOKEN),
    "media",
  );
  // Single track always returns that track
  assert.equal(
    DS.pickDefaultTrack({ kind: "Web", category: "motion", payload: { fidelity: "verified" } }, [{ id: "media" }]),
    "media",
  );
  assert.equal(
    DS.pickDefaultTrack({ kind: "Web", category: "color_surface", payload: { palette: VALID_PALETTE, fidelity: "verified" } }, [{ id: "media" }]),
    "media",
  );
  // App / sketch when media track missing -> falls back to first available track
  assert.equal(
    DS.pickDefaultTrack({ kind: "App", payload: { fidelity: "verified" } }, [{ id: "demo" }, { id: "token" }]),
    "demo",
  );
  assert.equal(
    DS.pickDefaultTrack({ kind: "Web", payload: { fidelity: "sketch" } }, [{ id: "token" }, { id: "demo" }]),
    "token",
  );
  // Empty tracks safely returns empty string
  assert.equal(DS.pickDefaultTrack({}, []), "");
});

test("createStage preserves full hybrid track switcher and manual tab switching", () => {
  // Minimal DOM mock to verify createStage wiring without mutating layout/CSS
  class FakeEl {
    constructor(tag) {
      this.tagName = tag.toUpperCase();
      this.children = [];
      this.attributes = {};
      this.dataset = {};
      this.style = {};
      this.className = "";
      this.hidden = false;
      this.textContent = "";
      this.innerHTML = "";
      this._listeners = {};
      this.classList = {
        add: () => {},
        remove: () => {},
        toggle: () => {},
      };
    }
    appendChild(child) {
      this.children.push(child);
      return child;
    }
    append(...nodes) {
      this.children.push(...nodes);
    }
    setAttribute(k, v) {
      this.attributes[k] = String(v);
    }
    getAttribute(k) {
      return this.attributes[k] ?? null;
    }
    addEventListener(ev, fn) {
      (this._listeners[ev] ||= []).push(fn);
    }
    querySelectorAll(sel) {
      const out = [];
      const walk = node => {
        for (const c of node.children || []) {
          if (sel === ".ds-seg button" && node.className === "ds-seg" && c.tagName === "BUTTON") out.push(c);
          if (sel === "video" && c.tagName === "VIDEO") out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
  }

  const head = new FakeEl("head");
  const prevDoc = global.document;
  global.document = {
    head,
    getElementById: id => head.children.find(c => c.id === id) || null,
    createElement: tag => new FakeEl(tag),
  };

  try {
    const engaged = [];
    const item = {
      item_id: "design:2026-12-14:hybrid-palette",
      title: "Palette Hybrid",
      kind: "Web",
      category: "color_surface",
      payload: {
        poster: "/api/vault/media-file/2026-12-14/ref.png",
        demo_html: SAMPLE_DEMO,
        palette: VALID_PALETTE,
        fidelity: "verified",
        default_view: "media",
        craft_meta: { mode: "muse_only", winner: "muse", hard_pass: true, scores: { final: 81 } },
      },
    };
    const stage = DS.createStage(item, { onEngage: ev => engaged.push(ev) });
    const tabs = stage.el.querySelectorAll(".ds-seg button");
    assert.deepEqual(
      tabs.map(b => [b.dataset.track, b.textContent, b.getAttribute("aria-selected")]),
      [
        ["media", "原站", "false"],
        ["demo", "复刻", "true"],
        ["token", "色板", "false"],
      ],
    );
    const panes = stage.el.children.filter(c => c.className === "ds-pane");
    assert.deepEqual(panes.map(p => p.hidden), [true, false, true]);
    assert.ok(stage.getIframe(), "active demo track should mount iframe");

    // Clicking 原站 switches manually to media track
    tabs[0].onclick({ stopPropagation() {} });
    assert.deepEqual(tabs.map(b => b.getAttribute("aria-selected")), ["true", "false", "false"]);
    assert.deepEqual(panes.map(p => p.hidden), [false, true, true]);
    assert.deepEqual(engaged, ["switch_media"]);

    // Clicking 色板 switches manually to token track
    tabs[2].onclick({ stopPropagation() {} });
    assert.deepEqual(tabs.map(b => b.getAttribute("aria-selected")), ["false", "false", "true"]);
    assert.deepEqual(panes.map(p => p.hidden), [true, true, false]);
    assert.deepEqual(engaged, ["switch_media", "switch_token"]);
  } finally {
    if (prevDoc === undefined) delete global.document;
    else global.document = prevDoc;
  }
});
