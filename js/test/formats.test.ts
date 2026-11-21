// Pattern 9 in TypeScript: the same vectors as the Python binding.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  formatMoment,
  formatNumber,
  LANGUAGE_FORMATS,
  momentHtml,
  WEEKDAY_KINDS,
  type Language,
  type MomentKind,
} from "../src/formats.ts";

interface MomentVector {
  name: string;
  value: string;
  time_zone: string;
  lang: Language;
  kind: MomentKind;
  weekday: string | null;
  date: string;
  time: string;
  iso: string;
  text: string;
}

interface NumberVector {
  name: string;
  value: string;
  lang: Language;
  decimals: number | null;
  expected: string;
}

const doc = JSON.parse(
  readFileSync(new URL("../../contract/vectors/formats.json", import.meta.url), "utf-8"),
) as {
  languages: unknown;
  kinds: Record<string, { weekday: boolean }>;
  vectors: { moments: MomentVector[]; numbers: NumberVector[] };
};

test("tables equal contract/vectors/formats.json", () => {
  assert.deepEqual(LANGUAGE_FORMATS, doc.languages);
  const kinds = Object.fromEntries(Object.entries(doc.kinds).map(([k, v]) => [k, v.weekday]));
  assert.deepEqual(WEEKDAY_KINDS, kinds);
});

for (const v of doc.vectors.moments) {
  test(`moment ${v.name}`, () => {
    const m = formatMoment(new Date(v.value), v.kind, v.lang, v.time_zone);
    assert.equal(m.weekday, v.weekday);
    assert.equal(m.date, v.date);
    assert.equal(m.time, v.time);
    assert.equal(m.iso, v.iso);
    assert.equal(m.text, v.text);
  });
}

for (const v of doc.vectors.numbers) {
  test(`number ${v.name}`, () => {
    assert.equal(formatNumber(v.value, v.lang, v.decimals), v.expected);
  });
}

test("A8 values from a number", () => {
  assert.equal(formatNumber(1234567.5, "de"), "1.234.567,5");
  assert.equal(formatNumber(1234567.5, "en"), "1,234,567.5");
});

test("markup puts the weekday in its own element", () => {
  const m = formatMoment(new Date("2026-03-07T14:05:00+01:00"), "due", "de", "Europe/Berlin");
  assert.equal(
    momentHtml(m),
    '<span data-pk-weekday>Sa.</span>, <time datetime="2026-03-07T14:05:00+01:00">07.03.2026, 14:05</time>',
  );
});

test("invalid input is rejected", () => {
  const at = new Date("2026-03-07T14:05:00+01:00");
  assert.throws(() => formatMoment(new Date("x"), "log", "de", "UTC"), /format/);
  assert.throws(() => formatMoment(at, "birthday" as MomentKind, "de", "UTC"), /format/);
  assert.throws(() => formatMoment(at, "log", "fr" as Language, "UTC"), /format/);
  assert.throws(() => formatMoment(at, "log", "de", "Mars/Olympus"), /format/);
  assert.throws(() => formatMoment(at, "log", "de", "../../etc/passwd"), /format/);
  assert.throws(() => formatNumber(Number.NaN, "de"), /format/);
  assert.throws(() => formatNumber("12,5", "de"), /format/);
  assert.throws(() => formatNumber("1e5", "de"), /format/);
  assert.throws(() => formatNumber(1e21, "de"), /format/);
  assert.throws(() => formatNumber(12, "de", 13), /format/);
  assert.throws(() => formatNumber(12, "de", -1), /format/);
});
