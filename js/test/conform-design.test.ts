// pk-conform --design: the visual quality gate (contract/design-review.md, oberflaeche 3.8).
// Seeded deviations fail; a snapshot like the composed reference pages passes.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  checkDesign,
  MAX_MEASURE_CH,
  MIN_TARGET_GAP_PX,
  MIN_TEXT_WIDTH_PX,
  namedAppearance,
  WIDE_PARENT_PX,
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
    textBoxes: [
      { where: "main > p", width: 640, parentWidth: 1100, lines: 3 },
      { where: "span.pk-section-count", width: 52, parentWidth: 1100, lines: 1 },
      { where: "span.pk-badge", width: 64, parentWidth: 300, lines: 1 },
      { where: "dd in a stacked card list", width: 300, parentWidth: 300, lines: 4 },
      { where: "h3.pk-tile-name", width: 110, parentWidth: 260, lines: 2 },
    ],
    outlines: [],
    appearanceSwitches: [
      { where: "button appearance", label: "Dunkler Modus", shown: "light" },
      { where: "button.console-theme", label: "Light mode", shown: "dark" },
    ],
  };
}

test("the scale and the limits are those of the contract", () => {
  assert.equal(SPACING_STEP_PX, 4);
  assert.equal(MIN_TARGET_GAP_PX, 8);
  assert.equal(MAX_MEASURE_CH, 80);
  assert.equal(MIN_TEXT_WIDTH_PX, 120);
  assert.equal(WIDE_PARENT_PX, 400);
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
  [
    "a value column of a few characters that wraps word by word",
    (s) => { s.textBoxes.push({ where: "dd value", width: 34, parentWidth: 236, lines: 40 }); },
    "narrow-text",
  ],
  [
    "a wrapping text box of 100 px in a 900 px parent",
    (s) => { s.textBoxes.push({ where: "dd value", width: 100, parentWidth: 900, lines: 2 }); },
    "narrow-text",
  ],
  [
    "an appearance switch that names the light appearance while light shows",
    (s) => { s.appearanceSwitches.push({ where: "button.console-theme", label: "Heller Modus", shown: "light" }); },
    "appearance-label",
  ],
  [
    "a console's own switch that names the dark appearance while dark shows",
    (s) => { s.appearanceSwitches.push({ where: "button.console-theme", label: "Dark theme", shown: "dark" }); },
    "appearance-label",
  ],
  [
    "a permanent outline on a section that has no focus",
    (s) => { s.outlines.push({ where: "section#modules", style: "solid", width: 2 }); },
    "outline",
  ],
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

test("short text that fits on one line is never narrow", () => {
  const snap = good();
  snap.textBoxes.push({ where: "data count", width: 12, parentWidth: 1200, lines: 1 });
  snap.textBoxes.push({ where: "dt Anzahl", width: 60, parentWidth: 300, lines: 2 });
  assert.deepEqual(checkDesign(snap), []);
});

test("a narrow-text finding names the place, the width and the lines", () => {
  const snap = good();
  snap.textBoxes.push({ where: "dd value", width: 34, parentWidth: 236, lines: 40 });
  const [finding] = checkDesign(snap);
  assert.match(finding!.message, /dd value/);
  assert.match(finding!.message, /34 px/);
  assert.match(finding!.message, /40 lines/);
});

test("a snapshot beyond the size limit is refused", () => {
  const snap = good();
  snap.targets = Array.from({ length: 5001 }, (_, i) => ({ where: `t${i}`, left: 0, top: i * 50, right: 10, bottom: i * 50 + 10 }));
  assert.throws(() => checkDesign(snap), /at most/);
  const texts = good();
  texts.textBoxes = Array.from({ length: 5001 }, (_, i) => ({ where: `t${i}`, width: 200, parentWidth: 200, lines: 1 }));
  assert.throws(() => checkDesign(texts), /textBoxes/);
  const switches = good();
  switches.appearanceSwitches = Array.from({ length: 5001 }, (_, i) => ({ where: `s${i}`, label: "Dark mode", shown: "light" as const }));
  assert.throws(() => checkDesign(switches), /appearanceSwitches/);
});

test("the appearance a switch label names: light or dark words, otherwise none", () => {
  const cases: [string, "light" | "dark" | null][] = [
    ["Dunkler Modus", "dark"],
    ["Heller Modus", "light"],
    ["Dark mode", "dark"],
    ["Light mode", "light"],
    ["Dunkles Design", "dark"],
    ["Zum hellen Modus wechseln", "light"],
    ["Switch to dark theme", "dark"],
    ["Hell / Dunkel", null],
    ["Highlight mode", null],
    ["Darkroom", null],
    ["Erscheinungsbild", null],
    ["", null],
  ];
  for (const [label, want] of cases) assert.equal(namedAppearance(label), want, label);
});

test("an appearance switch with a label that names no appearance is not judged", () => {
  const snap = good();
  snap.appearanceSwitches.push({ where: "button.console-theme", label: "Erscheinungsbild", shown: "light" });
  assert.deepEqual(checkDesign(snap), []);
});

test("an appearance-label finding names the place, the label and the shown appearance", () => {
  const snap = good();
  snap.appearanceSwitches.push({ where: "button.console-theme", label: "Heller Modus", shown: "light" });
  const [finding] = checkDesign(snap);
  assert.match(finding!.message, /button\.console-theme/);
  assert.match(finding!.message, /Heller Modus/);
  assert.match(finding!.message, /light/);
});
