// Seeded violations of the static rules. Each marked line must be reported.
import { spawn } from "node:child_process"; // expect: code-exec
const vm = require("vm"); // expect: code-exec
const SCOPE_PREFIX = "aud-"; // expect: scope-build

export async function handle(generated: string, name: string, audience: string, table: string, base: string): Promise<void> {
  eval(generated); // expect: code-exec
  const fn = new Function(generated); // expect: code-exec
  await import(name); // expect: code-exec
  setTimeout("tick()", 10); // expect: code-exec
  const scope = `aud-${audience}`; // expect: scope-build
  const other = "aud-" + audience; // expect: scope-build
  const query = `SELECT * FROM ${table}`; // expect: query-build
  const removal = "DELETE FROM " + table; // expect: query-build
  const model = "gpt-4.1-mini"; // expect: model-name
  /* inline */ eval(generated); // expect: code-exec
  const link = 'a//b'; eval(generated); // expect: code-exec
  const area = 2
    * eval(generated); // expect: code-exec
  const listing = /* expect: query-build */ `
    SELECT * FROM notes WHERE id = ${table}`;
  const filter = base + " WHERE id = " + table; // expect: query-build
  globalThis.eval(generated); // expect: code-exec
  window.eval(generated); // expect: code-exec
  (0, eval)(generated); // expect: code-exec
  eval?.(generated); // expect: code-exec
  const run = eval; // expect: code-exec
  globalThis.Function(generated); // expect: code-exec
  (0, Function)(generated); // expect: code-exec
  const built = `${SCOPE_PREFIX}${audience}`; // expect: scope-build
  const joined = SCOPE_PREFIX + audience; // expect: scope-build
  const listed = ["aud", audience].join("-"); // expect: scope-build
  console.log(run, built, joined, listed);
  console.log(spawn, vm, fn, scope, other, query, removal, model, link, area, listing, filter);
}
