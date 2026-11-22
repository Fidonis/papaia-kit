// resolveFrom in TypeScript: the same vectors as resolve_from in Python.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { MAX_FROM_LENGTH, readCatalog, resolveFrom, type ReturnTarget } from "../src/index.ts";

interface FromCase {
  name: string;
  from: string;
  expect: {
    module: string;
    target: string;
    url: string;
    after_done: string | null;
    running: boolean;
  } | null;
}

const doc = JSON.parse(
  readFileSync(new URL("../../contract/vectors/from.json", import.meta.url), "utf-8"),
) as { format: string; catalog: unknown; cases: FromCase[] };

const catalog = readCatalog(doc.catalog);

function asVector(target: ReturnTarget | null): FromCase["expect"] {
  if (target === null) {
    return null;
  }
  return {
    module: target.module,
    target: target.target,
    url: target.url,
    after_done: target.afterDone,
    running: target.running,
  };
}

test("vector file format", () => {
  assert.equal(doc.format, "papaia.vectors.from/1");
});

for (const c of doc.cases) {
  test(`from: ${c.name}`, () => {
    assert.deepEqual(asVector(resolveFrom(catalog, c.from)), c.expect);
  });
}

test("resolved target carries the module title", () => {
  const target = resolveFrom(catalog, "assistant:conversation:abc");
  assert.ok(target);
  assert.deepEqual({ ...target.title }, { de: "Assistant", en: "Assistant" });
  assert.ok(Object.isFrozen(target));
});

test("missing value is no return target", () => {
  assert.equal(resolveFrom(catalog, null), null);
  assert.equal(resolveFrom(catalog, undefined), null);
});

test("value longer than the bound is discarded", () => {
  const value = "flow:task:" + "a".repeat(MAX_FROM_LENGTH - "flow:task:".length + 1);
  assert.equal(resolveFrom(catalog, value), null);
});

test("value must be text", () => {
  for (const value of [1, ["flow:task:abc"], {}]) {
    assert.throws(() => resolveFrom(catalog, value as never), TypeError);
  }
});

test("stopped module resolves as a locked link", () => {
  const target = resolveFrom(catalog, "knowledge-map:topic:abc");
  assert.ok(target);
  assert.equal(target.running, false);
});
