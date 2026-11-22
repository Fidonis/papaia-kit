// pk-conform and pk-audit: every argument is checked before a browser starts (exit 2, not 1).
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";

import { auditMain, conformMain, EXIT_USAGE } from "../src/conform/cli.ts";

// An empty browser directory: a launch fails with exit 1, so exit 2 proves no browser was started.
let browsers: string;
let saved: string | undefined;
let savedError: typeof console.error;

before(() => {
  browsers = mkdtempSync(join(tmpdir(), "pk-no-browser-"));
  saved = process.env.PLAYWRIGHT_BROWSERS_PATH;
  process.env.PLAYWRIGHT_BROWSERS_PATH = browsers;
  savedError = console.error;
  console.error = () => {};
});

after(() => {
  console.error = savedError;
  if (saved === undefined) delete process.env.PLAYWRIGHT_BROWSERS_PATH;
  else process.env.PLAYWRIGHT_BROWSERS_PATH = saved;
  rmSync(browsers, { recursive: true, force: true });
});

const conformBad: [string, string[]][] = [
  ["file base url", ["--base-url", "file:///etc/passwd"]],
  ["base url with a path", ["--base-url", "http://127.0.0.1:8080/x"]],
  ["base url with credentials", ["--base-url", "http://a:b@127.0.0.1:8080"]],
  ["unknown language", ["--base-url", "http://127.0.0.1:8080", "--lang", "xx"]],
  ["unknown theme", ["--base-url", "http://127.0.0.1:8080", "--themes", "light,sepia"]],
  ["repeated theme", ["--base-url", "http://127.0.0.1:8080", "--themes", "dark,dark"]],
];

for (const [name, args] of conformBad) {
  test(`pk-conform: ${name} is a usage error before a browser starts`, async () => {
    assert.equal(await conformMain(["--module", "flow", "--images", "skip", ...args]), EXIT_USAGE);
  });
  test(`pk-audit: ${name} is a usage error before a browser starts`, async () => {
    assert.equal(await auditMain(["--page", "/", ...args]), EXIT_USAGE);
  });
}

const designBad: [string, string[]][] = [
  ["--design without a page", ["--design", "--base-url", "http://127.0.0.1:8080"]],
  ["--design with a module", ["--design", "--base-url", "http://127.0.0.1:8080", "--page", "/", "--module", "flow"]],
  ["--design with a scheme-relative page", ["--design", "--base-url", "http://127.0.0.1:8080", "--page", "//evil.test/"]],
  ["--design with a dot segment", ["--design", "--base-url", "http://127.0.0.1:8080", "--page", "/a/../b"]],
  ["--design with a file base url", ["--design", "--base-url", "file:///etc/passwd", "--page", "/"]],
  ["--page without --design", ["--base-url", "http://127.0.0.1:8080", "--module", "flow", "--page", "/"]],
];

for (const [name, args] of designBad) {
  test(`pk-conform: ${name} is a usage error before a browser starts`, async () => {
    assert.equal(await conformMain(args), EXIT_USAGE);
  });
}

test("pk-conform --design: more than 200 pages is a usage error", async () => {
  const pages = Array.from({ length: 201 }, (_, i) => ["--page", `/p${i}`]).flat();
  assert.equal(await conformMain(["--design", "--base-url", "http://127.0.0.1:8080", ...pages]), EXIT_USAGE);
});
