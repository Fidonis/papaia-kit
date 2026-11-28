// visibleModules and linkState in TypeScript: the same vectors as the Python binding.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { CatalogShapeError, linkState, readCatalog, visibleModules } from "../src/index.ts";

interface VisibleCase {
  name: string;
  roles: string[];
  expect: string[];
}

interface LinkCase {
  name: string;
  surface: string;
  roles: string[];
  expect: string;
}

const doc = JSON.parse(
  readFileSync(new URL("../../contract/vectors/visible_modules.json", import.meta.url), "utf-8"),
) as { format: string; catalog: unknown; visible: VisibleCase[]; links: LinkCase[] };

const catalog = readCatalog(doc.catalog);

test("vector file format", () => {
  assert.equal(doc.format, "papaia.vectors.visible-modules/1");
});

for (const c of doc.visible) {
  test(`visible: ${c.name}`, () => {
    assert.deepEqual(
      visibleModules(catalog, c.roles).map((s) => s.id),
      c.expect,
    );
  });
}

for (const c of doc.links) {
  test(`link: ${c.name}`, () => {
    assert.equal(linkState(catalog, c.surface, c.roles), c.expect);
  });
}

test("visible surfaces carry the display fields", () => {
  const [chat] = visibleModules(catalog, []);
  assert.ok(chat);
  assert.equal(chat.id, "chat");
  assert.equal(chat.title.en, "Chat");
  assert.equal(chat.opensIn, "new_tab");
  assert.equal(chat.publicUrl, "https://chat.example.org/");
  assert.equal(chat.running, true);
});

test("roles accept any iterable of strings", () => {
  const expect = visibleModules(catalog, ["flow-member"]).map((s) => s.id);
  assert.deepEqual(
    visibleModules(catalog, new Set(["flow-member"])).map((s) => s.id),
    expect,
  );
});

test("roles must be a collection of strings", () => {
  for (const roles of ["flow-member", [1], ["ok", null], null]) {
    assert.throws(() => visibleModules(catalog, roles as never), TypeError);
    assert.throws(() => linkState(catalog, "flow", roles as never), TypeError);
  }
});

test("the parsed catalog is immutable", () => {
  const [first] = catalog.surfaces;
  assert.ok(first);
  assert.ok(Object.isFrozen(catalog.surfaces));
  assert.ok(Object.isFrozen(first));
  assert.ok(Object.isFrozen(first.title));
});

function withUi(ui: Record<string, unknown>, state: unknown = "running"): unknown {
  const base = {
    id: "flow",
    title: { de: "Flow", en: "Flow" },
    icon: "flow",
    order: 40,
    public_url: "https://flow.example.org/",
    visible_for_roles: [],
    opens_in: "same_tab",
  };
  return { services: [{ id: "flow", state, ui: [{ ...base, ...ui }] }] };
}

test("readCatalog accepts a minimal surface", () => {
  assert.deepEqual(
    readCatalog(withUi({})).surfaces.map((s) => s.id),
    ["flow"],
  );
});

test("readCatalog rejects shapes the schema rejects, naming the place and never the value", () => {
  const bad: [string, unknown][] = [
    ["root", null],
    ["services", { services: "x" }],
    ["unknown ui field", withUi({ script: "secret-value" })],
    ["public_url over http", withUi({ public_url: "http://flow.example.org/" })],
    ["public_url with user info", withUi({ public_url: "https://user@evil.example.org/" })],
    ["public_url with query", withUi({ public_url: "https://flow.example.org/?next=//evil" })],
    ["absolute target pattern", withUi({ targets: { task: { pattern: "https://evil.example.org/x" } } })],
    ["protocol-relative pattern", withUi({ targets: { task: { pattern: "//evil.example.org/x" } } })],
    ["protocol-relative after_done", withUi({ targets: { task: { pattern: "/t/{id}", after_done: "//evil" } } })],
    ["unknown target field", withUi({ targets: { task: { pattern: "/t/{id}", next: "/x" } } })],
    ["target name", withUi({ targets: { "Task-1": { pattern: "/t" } } })],
    ["admin_url", withUi({ admin_url: "//evil.example.org" })],
    ["order", withUi({ order: 1.5 })],
    ["order range", withUi({ order: 1001 })],
    ["roles", withUi({ visible_for_roles: ["ok", 1] })],
    ["opens_in", withUi({ opens_in: "popup" })],
    ["title", withUi({ title: { de: "Flow" } })],
    ["state", withUi({}, "paused")],
    ["trailing line break", withUi({ public_url: "https://flow.example.org/\n" })],
  ];
  for (const [name, value] of bad) {
    assert.throws(
      () => readCatalog(value),
      (error: unknown) => {
        assert.ok(error instanceof CatalogShapeError, name);
        assert.ok(!error.message.includes("secret-value"), name);
        assert.ok(!error.message.includes("evil"), name);
        return true;
      },
      name,
    );
  }
});

test("readCatalog rejects a duplicate switcher id", () => {
  const one = (withUi({}) as { services: unknown[] }).services[0];
  assert.throws(
    () => readCatalog({ services: [one, { ...(one as object), id: "flow-2" }] }),
    CatalogShapeError,
  );
});
