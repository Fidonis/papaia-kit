// The TypeScript binding of the error envelope against the shared vectors (contract/vectors/errors.json),
// whose expected results come from papaia_kit.errors.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  classForCode,
  displayText,
  displayTextFor,
  EnvelopeError,
  findForbiddenPatterns,
  isValidCorrelationId,
  isWellFormedCode,
  parseEnvelope,
  type Lang,
} from "../src/errors.ts";

interface Expect {
  code: string;
  what: string;
  consequence: string | null;
  todo: string;
  reference: string;
}

const vectors = JSON.parse(
  readFileSync(fileURLToPath(new URL("../../contract/vectors/errors.json", import.meta.url)), "utf-8"),
) as {
  parse: { name: string; body: unknown; ok: boolean }[];
  display: { name: string; code: string; lang: Lang; params?: Record<string, unknown>; with_code?: boolean; correlation_id: string; expect: Expect }[];
  display_for: { name: string; body: unknown; lang: Lang; expect: Expect }[];
};

function shape(t: { code: string; what: string; consequence: string | null; todo: string; reference: string }): Expect {
  return { code: t.code, what: t.what, consequence: t.consequence, todo: t.todo, reference: t.reference };
}

for (const c of vectors.parse) {
  test(`parse: ${c.name}`, () => {
    if (c.ok) {
      const env = parseEnvelope(c.body);
      assert.equal(env.code, (c.body as { code: string }).code);
    } else {
      assert.throws(() => parseEnvelope(c.body), EnvelopeError);
    }
  });
}

for (const c of vectors.display) {
  test(`display: ${c.name}`, () => {
    const result = displayText(c.code, c.correlation_id, { lang: c.lang, params: c.params, withCode: c.with_code ?? false });
    assert.deepEqual(shape(result), c.expect);
    assert.deepEqual(result.parts, [c.expect.consequence === null ? c.expect.what : `${c.expect.what} ${c.expect.consequence}`, c.expect.todo, c.expect.reference]);
  });
}

for (const c of vectors.display_for) {
  test(`displayTextFor: ${c.name}`, () => {
    assert.deepEqual(shape(displayTextFor(parseEnvelope(c.body), { lang: c.lang })), c.expect);
  });
}

test("the vectors cover every group", () => {
  assert.ok(vectors.parse.some((c) => c.ok) && vectors.parse.some((c) => !c.ok));
  assert.ok(vectors.display.length >= 5 && vectors.display_for.length >= 3);
});

test("codes, correlation ids and forbidden patterns", () => {
  assert.equal(isWellFormedCode("WORK-MAIL-002"), true);
  assert.equal(isWellFormedCode("work-mail-002"), false);
  assert.equal(classForCode("WORK-MCP-102"), "forbidden_or_not_found");
  assert.equal(classForCode("WORK-FOO-001"), "internal_error");
  assert.equal(isValidCorrelationId("0193c0de-7a1b-7c3d-8e9f-0123456789ab"), true);
  assert.equal(isValidCorrelationId("a b"), false);
  // The same hits as papaia_kit.errors.find_forbidden_patterns, case-insensitive scheme included.
  assert.deepEqual(findForbiddenPatterns("Siehe https://example.org").map((h) => h.pattern), ["identifier", "path"]);
  assert.deepEqual(findForbiddenPatterns("Siehe HTTPS://example.org").map((h) => h.pattern), ["identifier", "path"]);
  assert.deepEqual(findForbiddenPatterns("Die Datei ist zu groß."), []);
  assert.throws(() => displayText("WORK-MAIL-002", "a b"), RangeError);
  assert.throws(() => displayText("WORK-MAIL-002", "abc", { lang: "fr" as Lang }), RangeError);
});
