// pk-conform --design: the visual quality gate (contract/design-review.md, oberflaeche 3.8).
// Seeded deviations fail; a snapshot like the composed reference pages passes.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  checkDesign,
  MAX_MEASURE_CH,
  MIN_TARGET_GAP_PX,
  SPACING_STEP_PX,
  type DesignSnapshot,
} from "../src/conform/design.ts";

function good(): DesignSnapshot {
  return {
    kitFonts: ["ibm plex sans", "manrope", "ibm plex mono"],
    texts: [
      { where: "main > h2", family: "manrope" },
      { where: "main > p", family: "ibm plex sans" },
      { where: "main code", family: "ibm plex mono" },
    ],
    gaps: [
      { where: "main > p + p", gap: 16 },
      { where: "main > h2 + p", gap: 12 },
      { where: "main > p + h2", gap: 32.0001 },
      { where: "main > ul + div", gap: 0 },
    ],
    targets: [
      { where: "button Speichern", left: 0, top: 0, right: 100, bottom: 40 },
      { where: "a Abbrechen", left: 108, top: 0, right: 200, bottom: 40 },
      { where: "input Name", left: 0, top: 70, right: 300, bottom: 110 },
    ],
    primaryInHeader: 1,
    paragraphs: [
      { where: "main > p", chars: 72 },
      { where: "card p", chars: 40.5 },
    ],
  };
}

test("the scale and the limits are those of the contract", () => {
  assert.equal(SPACING_STEP_PX, 4);
  assert.equal(MIN_TARGET_GAP_PX, 8);
  assert.equal(MAX_MEASURE_CH, 80);
});

test("a page built like the composed reference pages passes", () => {
  assert.deepEqual(checkDesign(good()), []);
});

const seeded: [string, (s: DesignSnapshot) => void, string][] = [
  ["element at browser default font", (s) => { s.texts.push({ where: "main > p.seed", family: "times new roman" }); }, "font"],
  ["text in the generic serif family", (s) => { s.texts.push({ where: "main td", family: "serif" }); }, "font"],
  ["two touching buttons", (s) => { s.targets.push({ where: "button Löschen", left: 200, top: 0, right: 260, bottom: 40 }); }, "target-gap"],
  ["buttons 7 px apart diagonally", (s) => { s.targets.push({ where: "button X", left: 205, top: 45, right: 260, bottom: 55 }); }, "target-gap"],
  ["a 13 px gap off the scale", (s) => { s.gaps.push({ where: "main > p + div", gap: 13 }); }, "spacing-scale"],
  ["a 120-character paragraph", (s) => { s.paragraphs.push({ where: "main > p.seed", chars: 120 }); }, "measure"],
  ["a second primary button in the header", (s) => { s.primaryInHeader = 2; }, "primary-action"],
];

for (const [name, seed, check] of seeded) {
  test(`seeded deviation fails: ${name}`, () => {
    const snap = good();
    seed(snap);
    const found = checkDesign(snap);
    assert.equal(found.length, 1, JSON.stringify(found));
    assert.equal(found[0]!.check, check);
  });
}

test("a nested target is not measured against its container", () => {
  const snap = good();
  snap.targets.push({ where: "summary in row", left: 10, top: 10, right: 50, bottom: 30, inside: "button Speichern" });
  assert.deepEqual(checkDesign(snap), []);
});

test("the items of one open menu panel are one control", () => {
  const snap = good();
  snap.targets.push(
    { where: "a Export", left: 400, top: 0, right: 500, bottom: 40, group: "ul.pk-menu-panel#1" },
    { where: "button Delete", left: 400, top: 40, right: 500, bottom: 80, group: "ul.pk-menu-panel#1" },
  );
  assert.deepEqual(checkDesign(snap), []);
  snap.targets.push({ where: "a Other", left: 400, top: 80, right: 500, bottom: 120, group: "ul.pk-menu-panel#2" });
  assert.equal(checkDesign(snap).length, 1);
});

test("the findings name the place and the measured value", () => {
  const snap = good();
  snap.gaps.push({ where: "main > p + div", gap: 13 });
  const [finding] = checkDesign(snap);
  assert.match(finding!.message, /main > p \+ div/);
  assert.match(finding!.message, /13/);
});

test("a snapshot beyond the size limit is refused", () => {
  const snap = good();
  snap.targets = Array.from({ length: 5001 }, (_, i) => ({ where: `t${i}`, left: 0, top: i * 50, right: 10, bottom: i * 50 + 10 }));
  assert.throws(() => checkDesign(snap), /at most/);
});
