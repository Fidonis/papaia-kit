// Browser test of the split view, the side panel and the composer (components side_panel and
// composer of contract/patterns/) on the fixture page of `papaia-kit components page`
// (npm run test:browser): the panel grows with the split within its bounds, below 48rem only
// one of view and panel shows, and the composer's field keeps the whole width of the panel.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser, type Page } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { settle } from "../src/conform/collect.ts";
import { renderComponents, startReferenceSite, type ReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const PATH = "/_kit/components";
const EXAMPLE = (state: string) => `[data-pk-component="side_panel"] [data-pk-example="${state}"] .pk-split`;

let browser: Browser;
let site: ReferenceSite;

before(async () => {
  browser = await chromium.launch();
  site = await startReferenceSite(KIT_DIR, renderComponents(KIT_DIR, "de"), KIT_VERSION, undefined, PATH);
});

after(async () => {
  await site.close();
  await browser.close();
});

async function open(width: number, height = 1000): Promise<Page> {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: "reduce" });
  const page = await context.newPage();
  const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
  assert.equal(response?.status(), 200);
  await page.evaluate(settle);
  return page;
}

interface SplitBox {
  split: number;
  main: number;
  panel: number;
  panelShown: boolean;
  mainShown: boolean;
  height: number;
}

async function measure(page: Page, state: string): Promise<SplitBox> {
  return page.locator(EXAMPLE(state)).evaluate((split) => {
    const main = split.querySelector<HTMLElement>(".pk-split-main")!;
    const panel = split.querySelector<HTMLElement>(".pk-side-panel")!;
    return {
      split: split.getBoundingClientRect().width,
      main: main.getBoundingClientRect().width,
      panel: panel.getBoundingClientRect().width,
      panelShown: getComputedStyle(panel).display !== "none",
      mainShown: getComputedStyle(main).display !== "none",
      height: split.getBoundingClientRect().height,
    };
  });
}

const REM = 16;

test("from 48rem the panel stands beside the view: a third of the split, 26 to 40rem", async () => {
  for (const width of [2560, 1920, 1440, 1024]) {
    const page = await open(width);
    for (const state of ["auto", "open"]) {
      const box = await measure(page, state);
      assert.ok(box.panelShown && box.mainShown, `${width} ${state}: both shown`);
      const want = Math.min(Math.max(26 * REM, 0.32 * box.split), 40 * REM, 0.6 * box.split);
      assert.ok(Math.abs(box.panel - want) <= 1, `${width} ${state}: panel ${box.panel}, want ${want}`);
      assert.ok(Math.abs(box.main + box.panel + 1.5 * REM - box.split) <= 1, `${width} ${state}: columns`);
      assert.ok(box.height >= 24 * REM, `${width} ${state}: height ${box.height}`);
    }
    const closed = await measure(page, "closed");
    assert.ok(!closed.panelShown && closed.mainShown, `${width} closed`);
    assert.ok(Math.abs(closed.main - closed.split) <= 1, `${width} closed: view takes the split`);
    await page.context().close();
  }
});

test("2560 px: the panel is wider than the narrowest width it may have", async () => {
  const page = await open(2560);
  const box = await measure(page, "auto");
  assert.ok(box.panel > 30 * REM, `panel ${box.panel}`);
  await page.context().close();
});

test("below 48rem one of the two fills the split: the view, or the open panel", async () => {
  const page = await open(390, 844);
  for (const state of ["auto", "closed"]) {
    const box = await measure(page, state);
    assert.ok(box.mainShown && !box.panelShown, `${state}: view only`);
  }
  const opened = await measure(page, "open");
  assert.ok(opened.panelShown && !opened.mainShown, "open: panel only");
  assert.ok(Math.abs(opened.panel - opened.split) <= 1, "open: panel takes the split");
  const scrolls = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  assert.equal(scrolls, false, "no horizontal scroll at 390 px");
  await page.context().close();
});

test("the composer's field keeps the whole width; send stands below it at the end", async () => {
  for (const width of [1024, 2560, 390]) {
    const page = await open(width, 900);
    const state = width === 390 ? "open" : "auto";
    const box = await page.locator(`${EXAMPLE(state)} .pk-composer`).evaluate((form) => {
      const rect = (e: Element) => e.getBoundingClientRect();
      const field = rect(form.querySelector("textarea")!);
      const send = rect(form.querySelector("[data-pk-composer-send]")!);
      return { form: rect(form).width, field: field.width, below: send.top >= field.bottom, end: rect(form).right - send.right };
    });
    assert.ok(Math.abs(box.field - box.form) <= 1, `${width}: field ${box.field} of ${box.form}`);
    assert.ok(box.below, `${width}: send below the field`);
    assert.ok(box.end <= 1, `${width}: send at the end`);
    await page.context().close();
  }
});

test("without side-panel.js the controls that need it are not shown", async () => {
  const page = await open(1440);
  const shown = await page.locator(EXAMPLE("closed")).evaluate((split) =>
    [".pk-side-launcher", "[data-pk-side-close]", ".pk-side-resize"].map(
      (s) => getComputedStyle(split.querySelector(s)!).display !== "none",
    ),
  );
  assert.deepEqual(shown, [false, false, false]);
  await page.context().close();
});
