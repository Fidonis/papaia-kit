// The module panel helpers of the TypeScript package (the same cases as tests/test_shell.py).
import assert from "node:assert/strict";
import { test } from "node:test";

import { PANEL_PERIODS, panelGroupLabel, panelPeriod, panelRowActionsLabel } from "../src/shell.ts";

const NOW = new Date("2026-12-01T10:00:00+01:00");

const CASES: [string, string][] = [
  ["2026-12-01T00:05:00Z", "today"],
  ["2026-12-01T23:00:00Z", "today"],
  ["2026-11-30T23:30:00Z", "today"],
  ["2026-11-30T22:30:00Z", "yesterday"],
  ["2026-11-29T12:00:00Z", "week"],
  ["2026-11-24T00:00:00+01:00", "week"],
  ["2026-11-23T22:00:00Z", "older"],
  ["2025-01-01T00:00:00Z", "older"],
];

for (const [moment, expected] of CASES) {
  test(`panelPeriod ${moment} → ${expected}`, () => {
    assert.equal(panelPeriod(new Date(moment), NOW, "Europe/Berlin"), expected);
  });
}

test("day groups, labels and the actions name come from the kit's texts", () => {
  assert.deepEqual([...PANEL_PERIODS], ["today", "yesterday", "week", "older"]);
  assert.equal(panelGroupLabel("week", "de"), "Letzte 7 Tage");
  assert.equal(panelGroupLabel("older", "en"), "Older");
  assert.equal(panelRowActionsLabel("Angebot $1 & mehr", "de"), "Weitere Aktionen für Angebot $1 & mehr");
  assert.throws(() => panelPeriod(new Date("x"), NOW, "Europe/Berlin"), RangeError);
});
