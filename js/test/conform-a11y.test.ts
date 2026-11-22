// pk-audit: axe baseline (K5 e, PLT-75-A1): no critical or serious violation, the rest listed with a ticket.
import assert from "node:assert/strict";
import { test } from "node:test";

import { AXE_TAGS, evaluateAxe, parseKnownList, REPORT_TAGS, type AxeRun } from "../src/conform/a11y.ts";

function run(violations: AxeRun["violations"], page = "/help"): AxeRun {
  return { page, theme: "light", state: "rest", violations };
}

const KNOWN = `# Known violations of this module (PLT-75-A1)
- rule: region
  page: /help
  ticket: "papaia-me#41"
  reason: Help text outside a landmark until the help layout is reworked.
`;

test("tags are the WCAG 2.1 A/AA set, 2.2 AA as report only", () => {
  assert.deepEqual([...AXE_TAGS], ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]);
  assert.deepEqual([...REPORT_TAGS], ["wcag22aa"]);
});

test("a clean run passes", () => {
  const result = evaluateAxe([run([])], []);
  assert.equal(result.ok, true);
});

test("a serious violation fails even when it is listed", () => {
  const known = parseKnownList(KNOWN.replace("region", "color-contrast"));
  const result = evaluateAxe(
    [run([{ id: "color-contrast", impact: "serious", tags: ["wcag2aa"], nodes: 2 }])],
    known,
  );
  assert.equal(result.ok, false);
  assert.equal(result.blocking.length, 1);
});

test("a moderate violation passes only with an entry in the list", () => {
  const moderate = run([{ id: "region", impact: "moderate", tags: ["wcag2a"], nodes: 1 }]);
  assert.equal(evaluateAxe([moderate], []).ok, false);
  assert.equal(evaluateAxe([moderate], []).unlisted.length, 1);
  assert.equal(evaluateAxe([moderate], parseKnownList(KNOWN)).ok, true);
  const other = run([{ id: "region", impact: "moderate", tags: ["wcag2a"], nodes: 1 }], "/tasks");
  assert.equal(evaluateAxe([other], parseKnownList(KNOWN)).ok, false);
});

test("WCAG 2.2 findings are reported without a threshold", () => {
  const result = evaluateAxe(
    [run([{ id: "target-size", impact: "serious", tags: ["wcag22aa"], nodes: 3 }])],
    [],
  );
  assert.equal(result.ok, true);
  assert.equal(result.reportOnly.length, 1);
});

test("entries no run needs are named as stale", () => {
  const result = evaluateAxe([run([])], parseKnownList(KNOWN));
  assert.equal(result.ok, true);
  assert.deepEqual(result.stale.map((e) => e.rule), ["region"]);
});

const broken: [string, string, RegExp][] = [
  ["unknown field", KNOWN.replace("reason:", "owner: x\n  reason:"), /unknown field/],
  ["missing ticket", KNOWN.replace(/ {2}ticket: .*\n/, ""), /ticket/],
  ["no list", "rule: region\n", /line 1/],
  ["page not a path", KNOWN.replace("page: /help", "page: help"), /page/],
  ["rule name", KNOWN.replace("rule: region", "rule: Region!"), /rule/],
  ["long reason", KNOWN.replace(/reason: .*/, `reason: ${"x".repeat(501)}`), /reason/],
  ["duplicate", KNOWN + KNOWN.split("\n").slice(1).join("\n"), /duplicate/],
];

for (const [label, text, error] of broken) {
  test(`list is read strictly: ${label}`, () => {
    assert.throws(() => parseKnownList(text), error);
  });
}
