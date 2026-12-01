// Browser test of the module panel (contract/shell/shell.md, zone panel) on documents of
// `papaia-kit shell render` (npm run test:browser): layout in the pinned sidebar and in the
// rail, the actions menus of the rows, pkShell.update({panelCurrent}) and a page without a
// panel, whose sidebar keeps the layout it had before the zone existed.
import assert from "node:assert/strict";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser, type Page } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { settle } from "../src/conform/collect.ts";
import { renderShellInput, startReferenceSite, type ReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const PATH = "/_kit/shell";
const INPUTS = join(KIT_DIR, "contract", "shell", "inputs");
const PINNED = renderShellInput(KIT_DIR, join(INPUTS, "panel-anna-de-light.json"));
const RAIL = renderShellInput(KIT_DIR, join(INPUTS, "panel-anna-en-dark-collapsed.json"));
const PLAIN = renderShellInput(KIT_DIR, join(INPUTS, "rs-anna-de-light.json"));

let browser: Browser;

before(async () => {
  browser = await chromium.launch();
});

after(async () => {
  await browser.close();
});

async function withPage<T>(html: string, height: number, fn: (page: Page) => Promise<T>): Promise<T> {
  const site: ReferenceSite = await startReferenceSite(KIT_DIR, html, KIT_VERSION, undefined, PATH);
  const context = await browser.newContext({ viewport: { width: 1440, height }, reducedMotion: "reduce" });
  try {
    const page = await context.newPage();
    const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
    assert.equal(response?.status(), 200);
    await page.evaluate(settle);
    return await fn(page);
  } finally {
    await context.close();
    await site.close();
  }
}

test("pinned: the rows scroll in the panel, brand and footer stay in view", async () => {
  await withPage(PINNED, 900, async (page) => {
    const box = await page.evaluate(() => {
      // A long list, as the module may render it with script.
      const list = document.querySelector("[data-pk-panel-body] ul")!;
      const row = list.querySelector(".pk-panel-row")!;
      for (let i = 0; i < 40; i += 1) list.append(row.cloneNode(true));
      const rect = (s: string) => document.querySelector(s)!.getBoundingClientRect();
      const body = document.querySelector<HTMLElement>("[data-pk-panel-body]")!;
      return {
        overflow: getComputedStyle(body).overflowY,
        scrolls: body.scrollHeight > body.clientHeight,
        sidebarScrolls: (() => {
          const s = document.querySelector<HTMLElement>(".pk-sidebar")!;
          return s.scrollHeight > s.clientHeight;
        })(),
        brandTop: rect('[data-pk-zone="brand"]').top,
        footerBottom: rect('[data-pk-zone="footer"]').bottom,
        navGrow: getComputedStyle(document.querySelector(".pk-nav")!).flexGrow,
      };
    });
    assert.equal(box.overflow, "auto");
    assert.ok(box.scrolls, "the panel body scrolls with a long list");
    assert.ok(!box.sidebarScrolls, "the sidebar itself does not scroll");
    assert.equal(box.brandTop, 0);
    assert.ok(Math.abs(box.footerBottom - 900) <= 1, `footer ends at ${box.footerBottom}`);
    assert.equal(box.navGrow, "0");
  });
});

test("without a panel the navigation still fills the sidebar", async () => {
  await withPage(PLAIN, 900, async (page) => {
    const grow = await page.evaluate(() => getComputedStyle(document.querySelector(".pk-nav")!).flexGrow);
    assert.equal(grow, "1");
    assert.equal(await page.locator('[data-pk-zone="panel"]').count(), 0);
  });
});

test("rail: the panel shows its symbol only and opens with the rail on keyboard focus", async () => {
  await withPage(RAIL, 900, async (page) => {
    const hidden = () =>
      page.evaluate(() => getComputedStyle(document.querySelector("[data-pk-panel-body]")!).display);
    await page.mouse.move(1200, 450);
    assert.equal(await hidden(), "none");
    assert.ok(await page.locator("#pk-panel-title .pk-icon").isVisible());
    await page.locator('[data-pk-zone="switcher"] summary').focus();
    assert.notEqual(await hidden(), "none");
  });
});

test("the actions button shows on hover of its row, its menu closes with Escape", async () => {
  await withPage(PINNED, 900, async (page) => {
    const row = page.locator(".pk-panel-row").nth(1);
    const summary = row.locator("details.pk-menu > summary");
    const opacity = () => summary.evaluate((el) => getComputedStyle(el).opacity);
    await page.mouse.move(1200, 450);
    assert.equal(await opacity(), "0");
    await row.hover();
    assert.equal(await opacity(), "1");
    await summary.click();
    assert.equal(await row.locator("details.pk-menu").evaluate((d) => (d as HTMLDetailsElement).open), true);
    await page.keyboard.press("Escape");
    assert.equal(await row.locator("details.pk-menu").evaluate((d) => (d as HTMLDetailsElement).open), false);
    assert.equal(await summary.evaluate((el) => el === document.activeElement), true);
  });
});

test("a row the module renders later gets the same menu keyboard handling", async () => {
  await withPage(PINNED, 900, async (page) => {
    await page.evaluate(() => {
      const list = document.querySelector("[data-pk-panel-body] ul")!;
      const copy = list.querySelector(".pk-panel-row")!.cloneNode(true) as HTMLElement;
      copy.querySelector("a")!.setAttribute("href", "/c/new1");
      copy.querySelector("a")!.removeAttribute("aria-current");
      copy.id = "late-row";
      list.prepend(copy);
    });
    await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 50)));
    const details = page.locator("#late-row details.pk-menu");
    await page.locator("#late-row details.pk-menu > summary").click();
    assert.equal(await details.evaluate((d) => (d as HTMLDetailsElement).open), true);
    await page.keyboard.press("Escape");
    assert.equal(await details.evaluate((d) => (d as HTMLDetailsElement).open), false);
  });
});

test("pkShell.update moves the current row of the panel without moving the focus", async () => {
  await withPage(PINNED, 900, async (page) => {
    const current = () =>
      page.evaluate(() =>
        Array.from(document.querySelectorAll('[data-pk-panel-body] a[aria-current="page"]')).map((a) =>
          a.getAttribute("href"),
        ),
      );
    assert.deepEqual(await current(), ["/c/k3w9"]);
    await page.evaluate(() => {
      (window as unknown as { pkShell: { update: (s: object) => void } }).pkShell.update({
        panelCurrent: "/c/m2p7",
        focus: false,
      });
    });
    assert.deepEqual(await current(), ["/c/m2p7"]);
    assert.equal(await page.evaluate(() => document.activeElement === document.body), true);
    await page.evaluate(() => {
      (window as unknown as { pkShell: { update: (s: object) => void } }).pkShell.update({
        panelCurrent: null,
        focus: false,
      });
    });
    assert.deepEqual(await current(), []);
  });
});

test("pkShell.closeDrawer closes the drawer, with or without returning the focus", async () => {
  const site: ReferenceSite = await startReferenceSite(KIT_DIR, PINNED, KIT_VERSION, undefined, PATH);
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });
  try {
    const page = await context.newPage();
    await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
    await page.evaluate(settle);
    const state = () => page.evaluate(() => document.querySelector(".pk-shell")!.getAttribute("data-pk-drawer"));
    const close = (focus: boolean) =>
      page.evaluate(
        (f) => (window as unknown as { pkShell: { closeDrawer: (o: object) => boolean } }).pkShell.closeDrawer({ focus: f }),
        focus,
      );
    await page.locator(".pk-menu-button").click();
    assert.equal(await state(), "open");
    assert.equal(await close(false), true);
    assert.equal(await state(), "closed");
    assert.equal(await page.evaluate(() => document.activeElement?.classList.contains("pk-menu-button")), false);
    assert.equal(await close(false), false);
    await page.locator(".pk-menu-button").click();
    assert.equal(await close(true), true);
    assert.equal(await page.evaluate(() => document.activeElement?.classList.contains("pk-menu-button")), true);
  } finally {
    await context.close();
    await site.close();
  }
});
