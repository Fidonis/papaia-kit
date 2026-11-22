// Browser self test of pk-conform and pk-audit on the kit's reference specimen page
// (npm run test:browser; needs the Chromium of the pinned playwright-core).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { evaluateAxe } from "../src/conform/a11y.ts";
import { compareImages } from "../src/conform/imgdiff.ts";
import { decodePng } from "../src/conform/png.ts";
import { REFIMG_SHOTS } from "../src/conform/refimg.ts";
import { captureShot, loadExpected, openPage, runAudit, runConform, type ConformOptions } from "../src/conform/run.ts";
import { renderSpecimen, startReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const expected = loadExpected(KIT_DIR, "light");
let browser: Browser;
let html: string;

before(async () => {
  browser = await chromium.launch();
  html = renderSpecimen(KIT_DIR, "flow", "de");
});

after(async () => {
  await browser.close();
});

async function conform(transform?: (h: string) => string) {
  const site = await startReferenceSite(KIT_DIR, html, KIT_VERSION, transform);
  try {
    const opts: ConformOptions = {
      browser,
      baseUrl: site.url,
      kitDir: KIT_DIR,
      kitVersion: KIT_VERSION,
      module: "flow",
      lang: "de",
      themes: ["light", "dark"],
      images: "skip",
      platform: null,
      playwrightVersion: expected.tools.playwright,
      viewports: expected.viewports,
    };
    return await runConform(opts);
  } finally {
    await site.close();
  }
}

test("unchanged reference specimen conforms in both themes", async () => {
  const report = await conform();
  for (const theme of report.themes) {
    assert.deepEqual(theme.specimen, [], `${theme.theme}: ${JSON.stringify(theme.specimen)}`);
    assert.deepEqual(theme.landmarks, [], `${theme.theme}: ${JSON.stringify(theme.landmarks)}`);
    assert.deepEqual(theme.reflow, [], `${theme.theme}: ${JSON.stringify(theme.reflow)}`);
  }
  assert.equal(report.status, "incomplete"); // images skipped: reported as not checked
});

test("seeded colour deviation fails", async () => {
  const seeded = (h: string) =>
    h.replace("</head>", '<style>.pk-btn[data-pk-variant="primary"]{background:#ff0000}</style></head>');
  const report = await conform(seeded);
  assert.equal(report.status, "fail");
  const names = report.themes.flatMap((t) => t.specimen.map((d) => `${d.name}:${d.property}`));
  assert.ok(names.includes("button-primary:background-color"), names.join(", "));
});

test("seeded missing landmark fails", async () => {
  const seeded = (h: string) => h.replace(/<main\b/, "<div").replace(/<\/main>/, "</div>");
  const report = await conform(seeded);
  assert.equal(report.status, "fail");
  assert.ok(report.themes.every((t) => t.landmarks.some((f) => f.check === "main")));
});

test("the same page photographed twice differs by at most 0.5 %", async () => {
  const site = await startReferenceSite(KIT_DIR, html, KIT_VERSION);
  try {
    const context = await browser.newContext({ viewport: expected.viewports.desktop, reducedMotion: "reduce" });
    const page = await openPage(context, `${site.url}/_kit/specimen`, "light");
    for (const shot of REFIMG_SHOTS) {
      const first = decodePng(await captureShot(page, shot));
      const second = decodePng(await captureShot(page, shot));
      const result = compareImages(second, first);
      assert.ok(result.ok && result.ratio <= 0.005, `${shot.name}: ${result.ratio}`);
    }
    const reference = decodePng(await captureShot(page, REFIMG_SHOTS[0]!));
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
    const dark = decodePng(await captureShot(page, REFIMG_SHOTS[0]!));
    assert.equal(compareImages(dark, reference).ok, false);
    await context.close();
  } finally {
    await site.close();
  }
});

// Known defect of the shell contract (KIT-023), found by this audit: the brand link's accessible
// name "<installation>, Übersicht" (oberflaeche 2.1, Ä-30) leaves out the visible suffix
// (WCAG 2.5.3). It blocks every module until the contract is decided; this test fails as soon
// as it changes, so the list is updated with the fix.
const SHELL_DEFECTS = ['label-content-name-mismatch a[aria-label="Musterfirma, Übersicht"]'];

async function audit(transform?: (h: string) => string) {
  const site = await startReferenceSite(KIT_DIR, html, KIT_VERSION, transform);
  try {
    return await runAudit({
      browser,
      baseUrl: site.url,
      paths: ["/_kit/specimen"],
      lang: "de",
      themes: ["light", "dark"],
      axeVersion: expected.tools.axe_core,
      viewport: expected.viewports.desktop,
    });
  } finally {
    await site.close();
  }
}

test("axe on the reference specimen: no critical or serious violation beyond the known shell defect", async () => {
  const runs = await audit();
  assert.deepEqual(runs.map((r) => `${r.theme}:${r.state}`), [
    "light:rest", "light:menus-open", "light:dialog-open", "dark:rest", "dark:menus-open", "dark:dialog-open",
  ]);
  const blocking = evaluateAxe(runs, []).blocking.map((v) => `${v.id} ${(v.targets ?? []).join(",")}`);
  assert.deepEqual([...new Set(blocking)], SHELL_DEFECTS);
});

test("axe: a seeded field without label in the content blocks", async () => {
  const seeded = (h: string) => h.replace('<label for="pk-sp-input-rest">', '<label for="pk-sp-none">');
  const result = evaluateAxe(await audit(seeded), []);
  assert.equal(result.ok, false);
  assert.ok(result.blocking.some((v) => v.id === "label" && v.targets?.includes("#pk-sp-input-rest")), JSON.stringify(result.blocking));
});
