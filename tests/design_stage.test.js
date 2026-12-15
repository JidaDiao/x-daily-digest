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
  // Explicit whitespace demo_html counts as no demo -> token (even with unverified craft_meta, aligned with P3-1)
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: { demo_html: "   ", palette: VALID_PALETTE, fidelity: "verified" },
    }, ALL_PALETTE),
    "token",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: {
        demo_html: "   ",
        palette: VALID_PALETTE,
        fidelity: "verified",
        craft_meta: { mode: "dual_critic", scores: {} },
      },
    }, ALL_PALETTE),
    "token",
  );
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "typography",
      payload: {
        demo_html: " \n\t ",
        type_scale: VALID_SCALE,
        fidelity: "verified",
        craft_meta: { mode: "dual_critic", scores: {} },
      },
    }, MEDIA_TYPE),
    "token",
  );
  // Finalized token-only job (no demo_html, craft_meta.winner="token", scores={}) stays token
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "color_surface",
      payload: {
        palette: VALID_PALETTE,
        fidelity: "verified",
        craft_meta: { mode: "dual_critic", winner: "token", scores: {} },
      },
    }, MEDIA_TOKEN),
    "token",
  );
  // Whitespace demo_html without compliant token stage falls back to media
  assert.equal(
    DS.pickDefaultTrack({
      kind: "Web",
      category: "component",
      payload: { demo_html: "   ", fidelity: "verified", craft_meta: { mode: "dual_critic", scores: {} } },
    }, MEDIA_DEMO),
    "media",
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

test("P1-2 & P2-3: unverified craft_meta, media_fallback, and legacy 60-77 verified records fall back to media", () => {
  const mustMedia = [
    {
      name: "qa0: missing fidelity with empty scores craft_meta (dual_critic)",
      item: {
        kind: "Web",
        category: "component",
        payload: {
          poster: "/api/vault/media-file/2026-12-14/ref.png",
          demo_html: SAMPLE_DEMO,
          craft_meta: { mode: "dual_critic", scores: {} },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "qa0 variant: empty craft_meta object without fidelity",
      item: {
        kind: "Web",
        category: "interaction",
        payload: { demo_html: SAMPLE_DEMO, craft_meta: {} },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "qa0 variant: verified fidelity with missing scores and hard_pass",
      item: {
        kind: "Web",
        category: "color_surface",
        payload: {
          demo_html: SAMPLE_DEMO,
          palette: VALID_PALETTE,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", scores: {} },
        },
      },
      tracks: ALL_PALETTE,
    },
    {
      name: "qa1: winner=media_fallback without fidelity and empty scores",
      item: {
        kind: "Web",
        category: "component",
        payload: {
          poster: "/api/vault/media-file/2026-12-14/ref.png",
          demo_html: SAMPLE_DEMO,
          craft_meta: { mode: "dual_critic", winner: "media_fallback", scores: {} },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "qa1 high-score: winner=media_fallback even with verified fidelity, hard_pass=true, and final=94",
      item: {
        kind: "Web",
        category: "interaction",
        payload: {
          poster: "/api/vault/media-file/2026-12-14/ref.png",
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          default_view: "demo",
          craft_meta: { mode: "dual_critic", winner: "media_fallback", hard_pass: true, scores: { final: 94 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "P2-3: legacy 68-score dual_critic persisted as fidelity=verified + default_view=media stays media",
      item: {
        kind: "Web",
        category: "interaction",
        payload: {
          poster: "/api/vault/media-file/2026-12-12/ref.png",
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          default_view: "media",
          craft_meta: { mode: "dual_critic", winner: "muse", scores: { final: 68 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "P2-3 with hard_pass=true: dual_critic score=68 below 78 stays media even with fidelity=verified",
      item: {
        kind: "Web",
        category: "interaction",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          default_view: "media",
          craft_meta: { mode: "dual_critic", winner: "muse", hard_pass: true, scores: { final: 68 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "P2-3 boundary: dual_critic score=77.9 with fidelity=verified stays media",
      item: {
        kind: "Web",
        category: "layout",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", winner: "grok", hard_pass: true, scores: { final: 77.9 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "P2-3 invalid score: NaN / boolean / non-numeric final stays media even with fidelity=verified",
      item: {
        kind: "Web",
        category: "component",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", hard_pass: true, scores: { final: "NaN" } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "boolean scores.final=true rejected as invalid score",
      item: {
        kind: "Web",
        category: "component",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", hard_pass: true, scores: { final: true } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "truthy non-boolean hard_pass=1 rejected as hard defect",
      item: {
        kind: "Web",
        category: "component",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", hard_pass: 1, scores: { final: 88 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
    {
      name: "explicit hard_pass=null rejected as hard defect",
      item: {
        kind: "Web",
        category: "component",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", hard_pass: null, scores: { final: 88 } },
        },
      },
      tracks: MEDIA_DEMO,
    },
  ];

  for (const mode of ["muse_only", "dual_bakeoff", "dual_critic", "dual_review"]) {
    const threshold = mode === "muse_only" ? 75 : 78;
    mustMedia.push(
      {
        name: `${mode}: missing hard_pass despite passing score ${threshold}`,
        item: {
          kind: "Web",
          category: "component",
          payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", craft_meta: { mode, scores: { final: threshold } } },
        },
        tracks: MEDIA_DEMO,
      },
      {
        name: `${mode}: hard_pass=true but missing scores.final`,
        item: {
          kind: "Web",
          category: "component",
          payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", craft_meta: { mode, hard_pass: true, scores: {} } },
        },
        tracks: MEDIA_DEMO,
      },
    );
  }

  for (const tc of mustMedia) {
    assert.equal(DS.pickDefaultTrack(tc.item, tc.tracks), "media", tc.name);
  }

  // Fallback when media track is absent on qa0 / qa1 -> first available track
  assert.equal(
    DS.pickDefaultTrack(
      { kind: "Web", category: "color_surface", payload: { demo_html: SAMPLE_DEMO, craft_meta: { mode: "dual_critic", scores: {} } } },
      [{ id: "token" }, { id: "demo" }],
    ),
    "token",
  );
  assert.equal(
    DS.pickDefaultTrack(
      { kind: "Web", category: "component", payload: { demo_html: SAMPLE_DEMO, craft_meta: { mode: "dual_critic", winner: "media_fallback" } } },
      [{ id: "demo" }, { id: "token" }],
    ),
    "demo",
  );

  // Compat fields: scores.hard_pass, payload.hard_pass, craft_meta.final, and non-collab verified replica
  const mustDemo = [
    {
      name: "compat scores.hard_pass=true + scores.final=78",
      item: {
        kind: "Web",
        category: "layout",
        payload: {
          demo_html: SAMPLE_DEMO,
          fidelity: "verified",
          craft_meta: { mode: "dual_critic", scores: { hard_pass: true, final: 78 } },
        },
      },
    },
    {
      name: "compat payload.hard_pass=true + craft_meta.final=75 (muse_only)",
      item: {
        kind: "Web",
        category: "interaction",
        payload: {
          demo_html: SAMPLE_DEMO,
          hard_pass: true,
          default_view: "media",
          craft_meta: { mode: "muse_only", winner: "muse", final: 75 },
        },
      },
    },
    {
      name: "verified replica without craft_meta remains demo",
      item: {
        kind: "Web",
        category: "component",
        payload: { demo_html: SAMPLE_DEMO, fidelity: "verified", default_view: "media" },
      },
    },
  ];
  for (const tc of mustDemo) {
    assert.equal(DS.pickDefaultTrack(tc.item, MEDIA_DEMO), "demo", tc.name);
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

    // fitCard mode marks wrapper as is-card-fit without breaking multi-track switcher
    const fitStage = DS.createStage(item, { fitCard: true });
    assert.ok(fitStage.el.className.split(/\s+/).includes("is-card-fit"));
    assert.ok(!fitStage.el.className.split(/\s+/).includes("is-thumb"));
    const fitIframe = fitStage.getIframe();
    assert.ok(fitIframe, "fitCard demo track should mount iframe");
    const fitDoc = fitIframe.getAttribute("srcdoc") || "";
    assert.match(fitDoc, /overflow:hidden!important;overscroll-behavior:auto/);
    assert.match(fitDoc, /const FIT_BOUNDS=true;/);
  } finally {
    if (prevDoc === undefined) delete global.document;
    else global.document = prevDoc;
  }
});

test("buildDemoSrcdoc supports fitCard scroll lock while preserving default zoom scrolling", () => {
  const item = {
    item_id: "design:2026-12-15:gsap-fit",
    title: "GSAP Fit",
    kind: "Web",
    payload: { demo_html: SAMPLE_DEMO },
  };
  const defaultDoc = DS.buildDemoSrcdoc(item);
  assert.match(defaultDoc, /height:auto;display:flex;flex-direction:column;padding:14px;overflow-x:hidden;overflow-y:auto/);
  assert.match(defaultDoc, /const FIT_BOUNDS=false;/);
  assert.doesNotMatch(defaultDoc, /overflow:hidden!important/);

  const fitDoc = DS.buildDemoSrcdoc(item, { fitCard: true });
  assert.match(fitDoc, /height:100%;display:flex;flex-direction:column;padding:10px;overflow-x:hidden;overflow-y:hidden/);
  assert.match(fitDoc, /overflow:hidden!important;overscroll-behavior:auto/);
  assert.match(fitDoc, /const FIT_BOUNDS=true;/);

  const thumbDoc = DS.buildDemoSrcdoc(item, { thumbnail: true, fitCard: true });
  assert.match(thumbDoc, /height:100%;display:flex;flex-direction:column;padding:10px;overflow-x:hidden;overflow-y:hidden/);
  assert.match(thumbDoc, /const FIT_BOUNDS=true;/);
  assert.doesNotMatch(thumbDoc, /overflow:hidden!important/);
});

test("buildDemoSrcdoc emits Flex stage-box wrapper, top-left scale origin, font/knob reflow hooks, and mode compatibility", () => {
  const item = {
    item_id: "design:2026-12-15:clerk-460",
    title: "Clerk Tabs",
    kind: "Web",
    payload: {
      demo_html: SAMPLE_DEMO,
      design_width: 460,
      stage_bg: "#f7f7f8",
    },
  };
  const doc = DS.buildDemoSrcdoc(item, { fitCard: true });
  assert.match(doc, /html\{margin:0;width:100%;height:100%;background:#f7f7f8\}/);
  assert.match(doc, /\.ds-stage-box\{position:relative;flex:none;width:100%;margin:auto;display:flex;align-items:center;justify-content:center\}/);
  assert.match(doc, /\.ds-scale-host\{flex:none;width:460px;max-width:none;display:grid;place-items:center;transform-origin:top left\}/);
  assert.match(doc, /<div class="ds-stage-box" id="ds-box"><div class="ds-scale-host" id="ds-host">/);
  assert.match(doc, /overflow-x:hidden/);
  assert.match(doc, /document\.fonts&&document\.fonts\.ready/);
  assert.match(doc, /requestAnimationFrame\(fitHost\)/);

  // Full-bleed stage keeps zero padding; macOS without own frame wraps with .mac-win
  const fullDoc = DS.buildDemoSrcdoc({
    item_id: "design:2026-12-15:full",
    kind: "Web",
    payload: { demo_html: '<div class="demo" data-stage="full">Full</div>' },
  });
  assert.match(fullDoc, /padding:0;/);
  assert.match(fullDoc, /const pad=0;/);
  assert.match(fullDoc, /\.ds-scale-host\{flex:none;width:100%;max-width:100%;display:grid;place-items:center;transform-origin:top left\}/);

  const macDoc = DS.buildDemoSrcdoc({
    item_id: "design:2026-12-15:mac",
    title: "Linear",
    kind: "macOS",
    payload: { demo_html: '<div class="demo"><span>Window</span></div>', demo_scale: 0.85 },
  });
  assert.match(macDoc, /<div class="ds-stage-box" id="ds-box"><div class="ds-scale-host" id="ds-host"><div class="mac-win">/);
  assert.match(macDoc, /const FIXED_SCALE=0\.85;/);
});

test("buildDemoSrcdoc fitHost scales stage-box accurately and re-fits after knob messages", () => {
  const extractScript = html => {
    const m = html.match(/<script>([\s\S]*?)<\/script>/);
    assert.ok(m, "expected embedded script in buildDemoSrcdoc");
    return m[1];
  };

  function runSrcdocScript(doc, env) {
    const listeners = {};
    const rafQueue = [];
    const box = { style: {} };
    const demoStyles = {};
    let knobEvents = 0;
    const demoEl = {
      style: { setProperty(k, v) { demoStyles[k] = v; } },
      dispatchEvent(ev) { if (ev && ev.type === "knob") knobEvents += 1; },
    };
    const host = {
      style: {},
      get children() { return typeof env.hostChildren === "function" ? env.hostChildren() : []; },
      get scrollWidth() { return env.hostScrollWidth(); },
      get scrollHeight() { return env.hostScrollHeight(); },
      getBoundingClientRect() {
        if (env.onMeasure) env.onMeasure();
        return { width: env.hostRectWidth(), height: env.hostRectHeight() };
      },
    };
    const parentWin = { postMessage() {} };
    const win = {
      parent: parentWin,
      get innerWidth() { return env.vw; },
      get innerHeight() { return env.vh; },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    };
    const docObj = {
      documentElement: {
        get clientWidth() { return env.vw; },
        get clientHeight() { return env.vh; },
      },
      body: demoEl,
      fonts: { ready: Promise.resolve() },
      getElementById(id) {
        if (id === "ds-box") return box;
        if (id === "ds-host") return host;
        return null;
      },
      querySelector(sel) { return sel === ".demo" ? demoEl : null; },
      querySelectorAll() { return []; },
      addEventListener() {},
    };
    const sandbox = {
      window: win,
      parent: parentWin,
      document: docObj,
      getComputedStyle(el) { return (el && el._computedStyle) || { position: "static" }; },
      CustomEvent: class CustomEvent { constructor(type) { this.type = type; } },
      Event: class Event { constructor(type) { this.type = type; } },
      ResizeObserver: class ResizeObserver {
        constructor(cb) { this.cb = cb; }
        observe() { this.cb(); }
      },
      requestAnimationFrame(fn) { rafQueue.push(fn); return rafQueue.length; },
      setTimeout() { return 0; },
    };
    vm.runInNewContext(extractScript(doc), sandbox, { filename: "srcdoc-inline.js" });
    return {
      box,
      host,
      demoStyles,
      getKnobEvents: () => knobEvents,
      rafQueue,
      triggerMessage(data, source = parentWin) {
        for (const fn of listeners.message || []) fn({ source, data });
      },
      triggerResize() {
        for (const fn of listeners.resize || []) fn();
      },
      flushRaf() {
        while (rafQueue.length) rafQueue.shift()();
      },
      fitHost: sandbox.fitHost,
    };
  }

  // 1. Mobile fitCard with design_width=460 & tall content (height-bound scaling)
  const fitDoc = DS.buildDemoSrcdoc({
    item_id: "design:2026-12-15:flighty",
    kind: "Web",
    payload: { demo_html: SAMPLE_DEMO, design_width: 460 },
  }, { fitCard: true });
  const mobile = runSrcdocScript(fitDoc, {
    vw: 336,
    vh: 260,
    hostRectWidth: () => 460,
    hostScrollWidth: () => 460,
    hostRectHeight: () => 400,
    hostScrollHeight: () => 400,
  });
  // aw=316, ah=240 -> sc = min(316/460, 240/400) = 0.6
  assert.equal(mobile.box.style.width, "276.00px");
  assert.equal(mobile.box.style.height, "240.00px");
  assert.equal(mobile.host.style.position, "absolute");
  assert.equal(mobile.host.style.left, "0");
  assert.equal(mobile.host.style.top, "0");
  assert.equal(mobile.host.style.width, "460px");
  assert.equal(mobile.host.style.maxWidth, "none");
  assert.equal(mobile.host.style.transform, "scale(0.6000)");

  // 1b. Hidden 0x0 iframe skips premature 120px fallback and re-fits on resize
  const zeroEnv = {
    vw: 0,
    vh: 0,
    hostRectWidth: () => 460,
    hostScrollWidth: () => 460,
    hostRectHeight: () => 260,
    hostScrollHeight: () => 260,
  };
  const hidden = runSrcdocScript(fitDoc, zeroEnv);
  assert.equal(hidden.host.style.transform, "");
  assert.equal(hidden.box.style.width, "");
  zeroEnv.vw = 334;
  zeroEnv.vh = 268;
  hidden.triggerResize();
  assert.equal(hidden.box.style.width, "314.00px");
  assert.equal(hidden.host.style.transform, "scale(0.6826)");

  // 2. Zoom mode with design_width=460 + knob enlarging natural width/height triggers rAF fitHost
  let natW = 460;
  let natH = 280;
  const zoomDoc = DS.buildDemoSrcdoc({
    item_id: "design:2026-12-15:fontpair",
    kind: "Web",
    payload: { demo_html: SAMPLE_DEMO, design_width: 460 },
  });
  const zoomEnv = {
    vw: 374,
    vh: 640,
    hostRectWidth: () => natW,
    hostScrollWidth: () => natW,
    hostRectHeight: () => natH,
    hostScrollHeight: () => natH,
  };
  const zoom = runSrcdocScript(zoomDoc, zoomEnv);
  zoom.flushRaf();
  // Initial: aw = 374 - 28 = 346, sc = 346 / 460 = 0.7521739...
  assert.equal(zoom.box.style.width, "346.00px");
  assert.equal(zoom.host.style.transform, "scale(0.7522)");

  // Dragging --title knob increases natural scrollWidth & height -> rAF schedules fitHost
  natW = 500;
  natH = 340;
  zoom.triggerMessage({ type: "knob", vars: { "--title": "96px" } });
  assert.equal(zoom.demoStyles["--title"], "96px");
  assert.equal(zoom.getKnobEvents(), 1);
  assert.equal(zoom.rafQueue.length, 1, "knob message must schedule requestAnimationFrame(fitHost)");
  zoom.flushRaf();
  // Updated: aw = 346, nw = 500 -> sc = 346 / 500 = 0.6920
  assert.equal(zoom.box.style.width, "346.00px");
  assert.equal(zoom.box.style.height, "235.28px");
  assert.equal(zoom.host.style.width, "500px");
  assert.equal(zoom.host.style.transform, "scale(0.6920)");

  // 3. Desktop viewport (no scaling needed) clears inline overrides cleanly
  zoomEnv.vw = 640;
  natW = 460;
  zoom.fitHost();
  assert.equal(zoom.box.style.width, "");
  assert.equal(zoom.box.style.height, "");
  assert.equal(zoom.host.style.position, "");
  assert.equal(zoom.host.style.transform, "");

  // 4. Re-entry guard prevents nested fitHost recursion
  let calls = 0;
  const reentrant = runSrcdocScript(zoomDoc, {
    vw: 374,
    vh: 640,
    hostRectWidth: () => 460,
    hostScrollWidth: () => 460,
    hostRectHeight: () => 280,
    hostScrollHeight: () => 280,
    onMeasure() {
      calls += 1;
      if (calls === 2) reentrant.fitHost();
    },
  });
  reentrant.fitHost();
  assert.equal(calls, 2, "re-entrant fitHost call during layout measurement should be ignored");

  // 5. Unscaled desktop branch (sc >= 0.995): design_width=460 expands host when child exceeds 460px,
  //    handles fractional child widths without 1px truncation, ignores position:fixed children,
  //    transitions cleanly across scaled <-> unscaled widths, and restores default width when shrunk.
  let desktopChildW = 416;
  let desktopScrollW = 460;
  const desktopEnv = {
    vw: 978,
    vh: 603,
    hostRectWidth: () => 460,
    hostScrollWidth: () => desktopScrollW,
    hostRectHeight: () => 340,
    hostScrollHeight: () => 340,
    hostChildren: () => [
      { getBoundingClientRect: () => ({ width: desktopChildW, height: 340 }) },
      { _computedStyle: { position: "fixed" }, getBoundingClientRect: () => ({ width: 800, height: 32 }) },
    ],
  };
  const desktop = runSrcdocScript(zoomDoc, desktopEnv);
  desktop.flushRaf();
  assert.equal(desktop.host.style.width, "", "default <= DESIGN_W keeps stylesheet width and ignores fixed children");
  assert.equal(desktop.host.style.maxWidth, "");
  assert.equal(desktop.host.style.transform, "");

  // Knob enlarges natural width to fractional 505.3px while scrollWidth rounds down to 505 -> ceil to 506px
  desktopChildW = 505.3;
  desktopScrollW = 505;
  desktop.triggerMessage({ type: "knob", vars: { "--title": "96px" } });
  desktop.flushRaf();
  assert.equal(desktop.host.style.width, "506px");
  assert.equal(desktop.host.style.maxWidth, "none");
  assert.equal(desktop.host.style.transform, "");
  assert.equal(desktop.host.style.position, "");
  assert.equal(desktop.box.style.width, "");

  // Narrowing viewport (1024 -> 990 -> 1024): switches into scaled branch and cleanly back to unscaled expanded width
  desktopEnv.vw = 518; // aw = 490 < 506 -> sc = 490/506 = 0.9684
  desktop.triggerResize();
  assert.equal(desktop.box.style.width, "490.00px");
  assert.equal(desktop.host.style.width, "506px");
  assert.equal(desktop.host.style.transform, "scale(0.9684)");

  desktopEnv.vw = 537; // aw = 509 >= 506 -> sc = 1 (unscaled expanded host)
  desktop.triggerResize();
  assert.equal(desktop.box.style.width, "");
  assert.equal(desktop.box.style.height, "");
  assert.equal(desktop.host.style.position, "");
  assert.equal(desktop.host.style.transform, "");
  assert.equal(desktop.host.style.width, "506px");
  assert.equal(desktop.host.style.maxWidth, "none");

  // Shrinking knob back to <= 460px restores default host width & maxWidth
  desktopChildW = 416;
  desktopScrollW = 460;
  desktop.triggerMessage({ type: "knob", vars: { "--title": "48px" } });
  desktop.flushRaf();
  assert.equal(desktop.host.style.width, "");
  assert.equal(desktop.host.style.maxWidth, "");
  assert.equal(desktop.host.style.transform, "");

  // 6. Fluid (no design_width) with fractional viewport width does not falsely expand host
  const fluidDoc = DS.buildDemoSrcdoc({
    item_id: "design:2026-12-15:fluid",
    kind: "Web",
    payload: { demo_html: SAMPLE_DEMO },
  }, { fitCard: true });
  const fluid = runSrcdocScript(fluidDoc, {
    vw: 334,
    vh: 268,
    hostRectWidth: () => 313.25,
    hostScrollWidth: () => 314,
    hostRectHeight: () => 180,
    hostScrollHeight: () => 180,
    hostChildren: () => [{ getBoundingClientRect: () => ({ width: 313.25, height: 180 }) }],
  });
  fluid.flushRaf();
  assert.equal(fluid.host.style.width, "");
  assert.equal(fluid.host.style.maxWidth, "");
  assert.equal(fluid.host.style.transform, "");
});
