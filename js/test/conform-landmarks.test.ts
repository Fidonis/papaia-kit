// pk-conform: landmarks, page title, zones and reflow (K5 c, PLT-75-A4, PLT-75-A6).
import assert from "node:assert/strict";
import { test } from "node:test";

import { checkLandmarks, checkReflow, type LandmarkSnapshot } from "../src/conform/landmarks.ts";

function good(): LandmarkSnapshot {
  return {
    lang: "de",
    title: "Musterseite – Flow – Musterfirma",
    kitMeta: "0.1.4",
    firstFocusable: { tag: "a", className: "pk-skip", href: "#pk-main" },
    mains: 1,
    navs: [{ name: "Flow" }, { name: "Brotkrume" }],
    headings: [1, 2, 3, 2],
    zones: ["brand", "switcher", "nav", "footer", "page-header", "notice"],
    sidebarWidth: 256.4,
    zoneLeft: { brand: 0, switcher: 0.5, footer: 0 },
    primaryInHeader: 1,
  };
}

const opts = { lang: "de", kitVersion: "0.1.4" };

test("the reference landmarks pass", () => {
  assert.deepEqual(checkLandmarks(good(), opts), []);
});

const seeded: [string, (s: LandmarkSnapshot) => void, string][] = [
  ["missing main", (s) => { s.mains = 0; }, "main"],
  ["second main", (s) => { s.mains = 2; }, "main"],
  ["no skip link first", (s) => { s.firstFocusable = { tag: "a", className: "pk-brand", href: "/" }; }, "skip"],
  ["nav without name", (s) => { s.navs = [{ name: "" }]; }, "nav"],
  ["no nav", (s) => { s.navs = []; }, "nav"],
  ["two h1", (s) => { s.headings = [1, 1]; }, "h1"],
  ["skipped level", (s) => { s.headings = [1, 3]; }, "heading"],
  ["wrong lang", (s) => { s.lang = "en"; }, "lang"],
  ["title form", (s) => { s.title = "Musterseite - Flow"; }, "title"],
  ["missing zone", (s) => { s.zones = ["brand", "switcher", "nav", "page-header"]; }, "zones"],
  ["zone order", (s) => { s.zones = ["brand", "nav", "switcher", "footer", "page-header"]; }, "zones"],
  ["doubled zone", (s) => { s.zones = ["brand", "brand", "switcher", "nav", "footer", "page-header"]; }, "zones"],
  ["sidebar width", (s) => { s.sidebarWidth = 240; }, "sidebar"],
  ["left edge", (s) => { s.zoneLeft = { ...s.zoneLeft, footer: 8 }; }, "left-edge"],
  ["two primary actions", (s) => { s.primaryInHeader = 2; }, "primary"],
  ["kit meta", (s) => { s.kitMeta = "0.1.3"; }, "papaia-kit"],
  ["no kit meta", (s) => { s.kitMeta = null; }, "papaia-kit"],
];

for (const [label, mutate, check] of seeded) {
  test(`seeded deviation fails: ${label}`, () => {
    const snap = good();
    mutate(snap);
    const found = checkLandmarks(snap, opts);
    assert.equal(found.length, 1, JSON.stringify(found));
    assert.match(found[0]!.check, new RegExp(check));
  });
}

test("reflow: no horizontal scrolling at 320 px", () => {
  assert.deepEqual(checkReflow({ scrollWidth: 320, innerWidth: 320 }), []);
  const found = checkReflow({ scrollWidth: 412, innerWidth: 320 });
  assert.equal(found.length, 1);
  assert.match(found[0]!.message, /412/);
});
