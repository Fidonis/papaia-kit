// Browser self test of pk-conform and pk-audit on the kit's reference specimen page
// (npm run test:browser; needs the Chromium of the pinned playwright-core).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { evaluateAxe } from "../src/conform/a11y.ts";
import { compareImages, type Image } from "../src/conform/imgdiff.ts";
import { decodePng } from "../src/conform/png.ts";
import { shotsFor } from "../src/conform/refimg.ts";
import { captureShot, loadExpected, openPage, runAudit, runConform, runDesign, type ConformOptions } from "../src/conform/run.ts";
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

// A closed disclosure whose content changes its spacing with the viewport: the transition the
// change starts inside it never runs, since Chromium does not render a closed disclosure's content.
const DISCLOSURE =
  "<style>.terms dd{margin-block-end:16px;transition:margin-block-end 10ms}" +
  "@media (max-width:400px){.terms dd{margin-block-end:8px}}</style>" +
  '<details class="terms"><summary>Was bedeuten die Begriffe?</summary>' +
  "<dl><dt>Ablauf</dt><dd>Eine Folge von Schritten.</dd><dt>Lauf</dt><dd>Eine Ausführung.</dd></dl></details>";

test("the design check finishes on a page with a closed disclosure whose content moves", { timeout: 120_000 }, async () => {
  const site = await startReferenceSite(KIT_DIR, html, KIT_VERSION, (h) => h.replace(/<\/main>/, `${DISCLOSURE}</main>`));
  try {
    const report = await runDesign({
      browser,
      baseUrl: site.url,
      paths: ["/_kit/specimen"],
      lang: "de",
      themes: ["light"],
      axeVersion: expected.tools.axe_core,
      known: [],
    });
    assert.deepEqual(report.pages.map((p) => p.viewport), ["desktop", "phone", "reflow"]);
  } finally {
    await site.close();
  }
});

test("the same page photographed twice differs by at most 0.5 %", async () => {
  const site = await startReferenceSite(KIT_DIR, html, KIT_VERSION);
  try {
    const context = await browser.newContext({ viewport: expected.viewports.desktop, reducedMotion: "reduce" });
    const page = await openPage(context, `${site.url}/_kit/specimen`, "light");
    for (const shot of shotsFor("flow")) {
      const first = decodePng(await captureShot(page, shot));
      const second = decodePng(await captureShot(page, shot));
      const result = compareImages(second, first);
      assert.ok(result.ok && result.ratio <= 0.005, `${shot.name}: ${result.ratio}`);
    }
    const reference = decodePng(await captureShot(page, shotsFor("flow")[0]!));
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
    const dark = decodePng(await captureShot(page, shotsFor("flow")[0]!));
    assert.equal(compareImages(dark, reference).ok, false);
    await context.close();
  } finally {
    await site.close();
  }
});

test("the panel shot has the height of the panel's content and no pixel in the mask colour", async () => {
  const shot = shotsFor("work").find((s) => s.name === "panel-rest")!;
  const work = renderSpecimen(KIT_DIR, "work", "de");
  // A taller navigation, as a module with more pages has, moves the panel down the sidebar.
  const rows = Array.from({ length: 6 }, (_, i) => `<li><a href="#more-${i}"><span class="pk-label">Mehr ${i}</span></a></li>`);
  const taller = (h: string) => h.replace(/(<nav class="pk-nav"[\s\S]*?)<\/nav>/, `$1<ul>${rows.join("")}</ul></nav>`);
  const images: Image[] = [];
  for (const transform of [undefined, taller]) {
    const site = await startReferenceSite(KIT_DIR, work, KIT_VERSION, transform);
    try {
      const context = await browser.newContext({ viewport: expected.viewports.desktop, reducedMotion: "reduce" });
      const page = await openPage(context, `${site.url}/_kit/specimen`, "light");
      images.push(decodePng(await captureShot(page, shot)));
      await context.close();
    } finally {
      await site.close();
    }
  }
  const [reference, moved] = images as [Image, Image];
  assert.deepEqual([moved.width, moved.height], [reference.width, reference.height]);
  const result = compareImages(moved, reference);
  assert.ok(result.ok && result.ratio <= 0.005, JSON.stringify(result));
  for (const image of images) {
    let masked = 0;
    for (let i = 0; i < image.data.length; i += 4) {
      if (image.data[i] === 255 && image.data[i + 1] === 0 && image.data[i + 2] === 255) masked++;
    }
    assert.equal(masked, 0, "pixels in the mask colour #ff00ff");
  }
});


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

test("axe on the reference specimen: no critical or serious violation", async () => {
  const runs = await audit();
  assert.deepEqual(runs.map((r) => `${r.theme}:${r.state}`), [
    "light:rest", "light:menus-open", "light:dialog-open", "dark:rest", "dark:menus-open", "dark:dialog-open",
  ]);
  const blocking = evaluateAxe(runs, []).blocking.map((v) => `${v.id} ${(v.targets ?? []).join(",")}`);
  // KIT-055: the brand link's accessible name starts with its visible text (WCAG 2.5.3), so the
  // former shell defect label-content-name-mismatch (KIT-023) is gone as well.
  assert.deepEqual([...new Set(blocking)], []);
});

test("axe: a seeded field without label in the content blocks", async () => {
  const seeded = (h: string) => h.replace('<label for="pk-sp-input-rest">', '<label for="pk-sp-none">');
  const result = evaluateAxe(await audit(seeded), []);
  assert.equal(result.ok, false);
  assert.ok(result.blocking.some((v) => v.id === "label" && v.targets?.includes("#pk-sp-input-rest")), JSON.stringify(result.blocking));
});

test("axe: a dialog the page renders open is opened as a modal dialog", async () => {
  // Pattern 5 renders <dialog open>, which showModal() refuses; the run still covers every state.
  const runs = await audit((h) => h.replace(/<dialog\b/, "<dialog open"));
  assert.deepEqual(runs.map((r) => `${r.theme}:${r.state}`), [
    "light:rest", "light:menus-open", "light:dialog-open", "dark:rest", "dark:menus-open", "dark:dialog-open",
  ]);
  const blocking = evaluateAxe(runs, []).blocking.map((v) => `${v.theme}:${v.state} ${v.id} ${(v.targets ?? []).join(",")}`);
  assert.deepEqual([...new Set(blocking)], []);
});
