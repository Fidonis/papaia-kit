// pk-conform: comparison rule, specimen styles and tokens (contract/specimen.md).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  compareSpecimen,
  normalizeColor,
  normalizeValue,
  sameValue,
  type ObservedSpecimen,
  type SpecimenExpected,
} from "../src/conform/specimen.ts";

function expected(theme: "light" | "dark"): SpecimenExpected {
  const url = new URL(`../../contract/specimen-expected.${theme}.json`, import.meta.url);
  return JSON.parse(readFileSync(url, "utf-8")) as SpecimenExpected;
}

// A browser reports colours as rgb()/rgba(), lengths in px and families with quotes.
function asBrowser(prop: string, value: string): string {
  const rgba = /^rgba\((\d+),(\d+),(\d+),([\d.]+)\)$/.exec(value);
  if (rgba) {
    const [, r, g, b, a] = rgba;
    return a === "1" ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${a})`;
  }
  if (prop === "font-family") return `"${value.replace(/\b\w/g, (c) => c.toUpperCase())}", sans-serif`;
  return value;
}

function unchanged(exp: SpecimenExpected): ObservedSpecimen {
  const elements: ObservedSpecimen["elements"] = {};
  for (const [name, props] of Object.entries(exp.elements)) {
    elements[name] = Object.fromEntries(
      Object.entries(props).map(([p, v]) => [p, asBrowser(p, v)]),
    );
  }
  return { elements, tokens: { ...exp.tokens } };
}

test("colours normalise to sRGB with 8 bits and alpha", () => {
  assert.equal(normalizeColor("#0A2F4D"), "rgba(10,47,77,1)");
  assert.equal(normalizeColor("#fff"), "rgba(255,255,255,1)");
  assert.equal(normalizeColor("rgb(10, 47, 77)"), "rgba(10,47,77,1)");
  assert.equal(normalizeColor("rgba(10, 47, 77, 0.604)"), "rgba(10,47,77,0.6)");
  assert.equal(normalizeColor("rgb(10 47 77 / 50%)"), "rgba(10,47,77,0.5)");
  assert.equal(normalizeColor("transparent"), "rgba(0,0,0,0)");
  assert.equal(normalizeColor("color(srgb 1 0 0)"), "rgba(255,0,0,1)");
  assert.equal(normalizeColor("oklch(0.627955 0.257683 29.2339)"), "rgba(255,0,0,1)");
  assert.equal(normalizeColor("oklch(1 0 0)"), "rgba(255,255,255,1)");
  assert.equal(normalizeColor("12px"), null);
});

test("lengths round to 0.5 px, families compare by the first name, weights as numbers", () => {
  assert.equal(normalizeValue("font-size", "14.2px"), "14px");
  assert.equal(normalizeValue("font-size", "14.3px"), "14.5px");
  assert.equal(normalizeValue("padding-top", "0.5rem"), "8px");
  assert.equal(normalizeValue("font-family", "'IBM Plex Sans', sans-serif"), "ibm plex sans");
  assert.equal(normalizeValue("font-weight", "600"), "600");
  assert.equal(normalizeValue("font-weight", "bold"), "700");
});

test("a channel may differ by one, the alpha not at all", () => {
  assert.ok(sameValue("color", "rgba(10,47,77,1)", "rgb(11, 46, 77)"));
  assert.ok(!sameValue("color", "rgba(10,47,77,1)", "rgb(12, 47, 77)"));
  assert.ok(!sameValue("color", "rgba(10,47,77,1)", "rgba(10, 47, 77, 0.99)"));
  assert.ok(sameValue("color", "rgba(10,47,77,1)", "oklch(0.2968 0.0681 247.52)"));
});

for (const theme of ["light", "dark"] as const) {
  test(`unchanged specimen passes (${theme})`, () => {
    const exp = expected(theme);
    assert.deepEqual(compareSpecimen(exp, unchanged(exp)), []);
  });

  test(`seeded colour deviation fails (${theme})`, () => {
    const exp = expected(theme);
    const seen = unchanged(exp);
    seen.elements["button-primary"] = { ...seen.elements["button-primary"], "background-color": "rgb(255, 0, 0)" };
    const found = compareSpecimen(exp, seen);
    assert.equal(found.length, 1);
    assert.deepEqual(
      { ...found[0], expected: undefined },
      { kind: "style", name: "button-primary", property: "background-color", actual: "rgba(255,0,0,1)", expected: undefined },
    );
  });

  test(`seeded token deviation and a missing element fail (${theme})`, () => {
    const exp = expected(theme);
    const seen = unchanged(exp);
    seen.tokens["--pk-color-primary"] = "#ff0000";
    seen.elements["link"] = null;
    const kinds = compareSpecimen(exp, seen).map((d) => `${d.kind}:${d.name}`);
    assert.deepEqual(kinds.sort(), ["missing:link", "token:--pk-color-primary"]);
  });
}

test("an observed element outside the contract is reported", () => {
  const exp = expected("light");
  const seen = unchanged(exp);
  seen.elements["own-widget"] = {};
  assert.deepEqual(
    compareSpecimen(exp, seen).map((d) => `${d.kind}:${d.name}`),
    ["unknown:own-widget"],
  );
});
