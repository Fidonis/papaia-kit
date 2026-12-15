// Browser test of the module panel (contract/shell/shell.md, zone panel) on documents of
// `papaia-kit shell render` (npm run test:browser): layout in the pinned sidebar and in the
// rail, the actions menus of the rows, pkShell.update({panelCurrent}) and a page without a
// panel, whose sidebar keeps the layout it had before the zone existed. Also what a console
// renders later next to it: menus outside the panel and the announcement of pkShell.update.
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
// The pinned reference with its link to all items, shown in the rail.
const RAIL_WITH_MORE = PINNED.replace('data-pk-sidebar="pinned"', 'data-pk-sidebar="collapsed"');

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

test("rail: the panel's link to all items hides and returns with the rail", async () => {
  assert.notEqual(RAIL_WITH_MORE, PINNED, "the reference is pinned");
  await withPage(RAIL_WITH_MORE, 900, async (page) => {
    await page.mouse.move(1200, 450);
    assert.equal(await page.locator(".pk-panel-more").isVisible(), false);
    const title = await page.locator("#pk-panel-title .pk-icon").boundingBox();
    const rail = await page.locator(".pk-sidebar").boundingBox();
    assert.ok(title && rail && Math.abs(title.x + title.width / 2 - (rail.x + rail.width / 2)) <= 2, "panel symbol on the rail's centre");
    await page.locator('[data-pk-zone="switcher"] summary').focus();
    assert.ok(await page.locator(".pk-panel-more").isVisible());
  });
});

test("a long navigation shows its current row, and the rail scrolls only once", async () => {
  const RAIL_PLAIN = PLAIN.replace('data-pk-sidebar="pinned"', 'data-pk-sidebar="collapsed"');
  for (const html of [PLAIN, RAIL_PLAIN]) {
    await withPage(html, 900, async (page) => {
      await page.mouse.move(1200, 300);
      const nav = page.locator(".pk-sidebar > .pk-nav");
      // A navigation as long as the manager's: its groups four times, the hrefs made unique.
      await nav.evaluate((el) => {
        const groups = [...el.children];
        for (let i = 1; i < 4; i += 1) {
          for (const group of groups) {
            const copy = group.cloneNode(true) as Element;
            copy.querySelectorAll("a").forEach((a) => {
              a.removeAttribute("aria-current");
              a.setAttribute("href", `${a.getAttribute("href")}?copy=${i}`);
            });
            copy.querySelectorAll("[id]").forEach((n) => n.setAttribute("id", `${n.id}-${i}`));
            el.append(copy);
          }
        }
      });
      // A window in which the navigation keeps more than its 10 rem but not all its rows.
      const { rest, rows } = await nav.evaluate((el) => ({
        rest: el.parentElement!.clientHeight - el.clientHeight,
        rows: el.scrollHeight,
      }));
      await page.setViewportSize({ width: 1440, height: Math.round(rest + Math.max(200, rows - 120)) });
      assert.ok(await nav.evaluate((el) => el.scrollHeight > el.clientHeight), "the navigation overflows");
      const last = await page.locator('[data-pk-zone="nav"] a').last().getAttribute("href");
      await page.evaluate(
        (href) => (window as unknown as { pkShell: { update: (s: object) => void } }).pkShell.update({ navCurrent: href, focus: false }),
        last,
      );
      const visible = await page.evaluate(() => {
        const row = document.querySelector('[data-pk-zone="nav"] [aria-current="page"]')!.getBoundingClientRect();
        const box = document.querySelector(".pk-sidebar > .pk-nav")!.getBoundingClientRect();
        return row.top >= box.top && row.bottom <= box.bottom;
      });
      assert.ok(visible, "the current row is in the scrolled area");
      const aside = await page.locator(".pk-sidebar").evaluate((el) => el.scrollHeight - el.clientHeight);
      assert.ok(aside <= 1, `the sidebar itself does not scroll (${aside} px)`);
    });
  }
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

test("a menu a console renders later into .pk-actions gets the menu keyboard handling", async () => {
  await withPage(PINNED, 900, async (page) => {
    await page.evaluate(() => {
      const header = document.querySelector(".pk-page-header")!;
      const actions = header.querySelector(".pk-actions") ?? header.appendChild(document.createElement("div"));
      actions.classList.add("pk-actions");
      const menu = document.createElement("details");
      menu.className = "pk-menu";
      menu.id = "late-actions";
      menu.innerHTML =
        "<summary>Weitere Aktionen</summary>" +
        '<ul><li><button type="button" id="late-one">Eins</button></li>' +
        '<li><button type="button" id="late-two">Zwei</button></li></ul>';
      actions.append(menu);
    });
    await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 50)));
    const details = page.locator("#late-actions");
    const focused = () => page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName);
    await page.locator("#late-actions > summary").click();
    assert.equal(await details.evaluate((d) => (d as HTMLDetailsElement).open), true);
    await page.keyboard.press("ArrowDown");
    assert.equal(await focused(), "late-one");
    await page.keyboard.press("ArrowDown");
    assert.equal(await focused(), "late-two");
    await page.keyboard.press("Home");
    assert.equal(await focused(), "late-one");
    await page.keyboard.press("Escape");
    assert.equal(await details.evaluate((d) => (d as HTMLDetailsElement).open), false);
    assert.equal(await focused(), "SUMMARY");
  });
});

test("pkShell.update announces the title out of view and keeps the toasts", async () => {
  await withPage(PINNED, 900, async (page) => {
    const state = await page.evaluate(() => {
      const status = document.querySelector('#pk-toasts [role="status"]')!;
      const toast = document.createElement("div");
      toast.className = "pk-toast";
      toast.id = "kept-toast";
      toast.textContent = "Gespeichert.";
      status.append(toast);
      const shell = (window as unknown as { pkShell: { update: (s: object) => void } }).pkShell;
      shell.update({ title: "Erste Seite" });
      shell.update({ title: "Neue Seite" });
      const notes = status.querySelectorAll<HTMLElement>("[data-pk-announce]");
      const box = notes[0]!.getBoundingClientRect();
      return {
        kept: document.getElementById("kept-toast")?.textContent,
        notes: notes.length,
        text: notes[0]!.textContent,
        width: box.width,
        height: box.height,
        clip: getComputedStyle(notes[0]!).clipPath,
        h1: document.querySelector(".pk-page-header h1")?.textContent,
      };
    });
    assert.equal(state.kept, "Gespeichert.", "the toast stays in the status region");
    assert.equal(state.notes, 1, "one announcement element, reused");
    assert.equal(state.text, "Neue Seite");
    assert.ok(state.width <= 1 && state.height <= 1, `announcement is ${state.width}x${state.height}`);
    assert.equal(state.clip, "inset(50%)");
    assert.equal(state.h1, "Neue Seite");
  });
});
