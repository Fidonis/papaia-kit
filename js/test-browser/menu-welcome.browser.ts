// Browser test of the list rows, the actions menu and the welcome (KIT-050, interface spec 2.1, 2.6,
// 3.5, PLT-61-A2) on the kit's fixture page `papaia-kit components page` (npm run test:browser).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser, type Page } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { evaluateAxe } from "../src/conform/a11y.ts";
import { settle } from "../src/conform/collect.ts";
import { runAudit } from "../src/conform/run.ts";
import { renderComponents, startReferenceSite, type ReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const PATH = "/_kit/components";
const LANGS = ["de", "en"] as const;
type Lang = (typeof LANGS)[number];
const AXE_CORE = (
  JSON.parse(readFileSync(new URL("../../contract/specimen-expected.light.json", import.meta.url), "utf-8")) as {
    tools: { axe_core: string };
  }
).tools.axe_core;
const MENU = '[data-pk-component="menu"] [data-pk-example="default"] details.pk-menu';
const HEADER_MENU = ".pk-page-header details.pk-menu";
const NAME: Record<Lang, string> = { de: "Weitere Aktionen", en: "More actions" };

let browser: Browser;
const html: Record<Lang, string> = { de: "", en: "" };

before(async () => {
  browser = await chromium.launch();
  for (const lang of LANGS) html[lang] = renderComponents(KIT_DIR, lang);
});

after(async () => {
  await browser.close();
});

async function withSite<T>(lang: Lang, fn: (site: ReferenceSite) => Promise<T>, transform?: (h: string) => string): Promise<T> {
  const site = await startReferenceSite(KIT_DIR, html[lang], KIT_VERSION, transform, PATH);
  try {
    return await fn(site);
  } finally {
    await site.close();
  }
}

async function open(
  site: ReferenceSite,
  options: { script?: boolean; reducedMotion?: "reduce" | "no-preference"; width?: number } = {},
): Promise<Page> {
  const context = await browser.newContext({
    viewport: { width: options.width ?? 1280, height: 900 },
    reducedMotion: options.reducedMotion ?? "reduce",
    javaScriptEnabled: options.script ?? true,
  });
  const page = await context.newPage();
  const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
  assert.equal(response?.status(), 200);
  if (options.script ?? true) await page.evaluate(settle);
  return page;
}

const isOpen = (page: Page, selector: string): Promise<boolean> =>
  page.locator(selector).evaluate((el) => (el as HTMLDetailsElement).open);

const summaryFocused = (page: Page, selector: string): Promise<boolean> =>
  page.locator(selector).evaluate((el) => document.activeElement === el.querySelector(":scope > summary"));

/** Requests the page sends to the module (form posts and item links), answered with a blank page. */
async function capture(page: Page): Promise<{ method: string; path: string; body: string }[]> {
  const seen: { method: string; path: string; body: string }[] = [];
  await page.route(
    (url) => !url.pathname.startsWith("/_kit/"),
    async (route) => {
      const request = route.request();
      seen.push({ method: request.method(), path: new URL(request.url()).pathname, body: request.postData() ?? "" });
      await route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>ok</title>" });
    },
  );
  return seen;
}

test("actions menu: Enter opens it, Escape closes it and the focus returns to the summary", async () => {
  for (const lang of LANGS) {
    await withSite(lang, async (site) => {
      const page = await open(site);
      for (const selector of [MENU, HEADER_MENU]) {
        const summary = page.locator(`${selector} > summary`);
        assert.equal(await summary.getAttribute("aria-label"), NAME[lang]);
        await summary.focus();
        await page.keyboard.press("Enter");
        assert.ok(await isOpen(page, selector), `${lang} ${selector}: Enter does not open`);
        await page.keyboard.press("ArrowDown");
        const inside = await page.locator(selector).evaluate((el) => el.contains(document.activeElement) && document.activeElement?.tagName !== "SUMMARY");
        assert.ok(inside, `${lang} ${selector}: ArrowDown does not reach the first item`);
        await page.keyboard.press("Escape");
        assert.equal(await isOpen(page, selector), false, `${lang} ${selector}: Escape does not close`);
        assert.ok(await summaryFocused(page, selector), `${lang} ${selector}: focus not on the summary`);
      }
      await page.context().close();
    });
  }
});

test("actions menu: a click outside closes it", async () => {
  await withSite("de", async (site) => {
    const page = await open(site);
    await page.locator(`${MENU} > summary`).click();
    assert.ok(await isOpen(page, MENU));
    await page.locator("h1").click();
    assert.equal(await isOpen(page, MENU), false);
    await page.context().close();
  });
});

test("actions menu without script: it opens and its link and form items work", async () => {
  await withSite("de", async (site) => {
    const page = await open(site, { script: false });
    const seen = await capture(page);
    await page.locator(`${MENU} > summary`).click();
    assert.ok(await isOpen(page, MENU), "no script: summary does not open the menu");
    const link = page.locator(`${MENU} a.pk-menu-item`).first();
    const href = await link.getAttribute("href");
    await link.click();
    await page.waitForURL((url) => url.pathname === href);
    await page.goBack();
    await page.locator(`${MENU} > summary`).click();
    await page.locator(`${MENU} button.pk-menu-item`).first().click();
    await page.waitForLoadState("load");
    const post = seen.find((s) => s.method === "POST");
    assert.ok(post, JSON.stringify(seen));
    assert.match(post.body, /pk_csrf=/);
    await page.context().close();
  });
});

test("axe with every actions menu open: no critical or serious finding", async () => {
  const opened = (h: string): string => h.replaceAll('<details class="pk-menu"', '<details class="pk-menu" open');
  for (const lang of LANGS) {
    await withSite(
      lang,
      async (site) => {
        const runs = await runAudit({
          browser,
          baseUrl: site.url,
          paths: [PATH],
          lang,
          themes: ["light", "dark"],
          axeVersion: AXE_CORE,
          viewport: { width: 1280, height: 900 },
        });
        assert.ok(runs.length >= 2);
        const blocking = evaluateAxe(runs, [])
          .blocking.map((v) => `${v.theme}:${v.state} ${v.id} ${(v.targets ?? []).join(",")}`);
        assert.deepEqual(blocking, [], lang);
      },
      opened,
    );
  }
});

test("a list row that is one link has one tab stop and its whole area is the link", async () => {
  await withSite("de", async (site) => {
    const page = await open(site);
    const rows = page.locator("li.pk-list-row[data-pk-linked]");
    const count = await rows.count();
    assert.ok(count >= 2);
    for (let i = 0; i < count; i += 1) {
      const row = rows.nth(i);
      await row.locator("a[href]").focus();
      const inside = () => row.evaluate((el) => el.contains(document.activeElement));
      await page.keyboard.press("Tab");
      assert.equal(await inside(), false, `row ${i}: a second tab stop`);
      await page.keyboard.press("Shift+Tab");
      assert.ok(await inside(), `row ${i}: Shift+Tab does not return`);
      await page.keyboard.press("Shift+Tab");
      assert.equal(await inside(), false, `row ${i}: a tab stop before the link`);
      const corner = await row.evaluate((el) => {
        el.scrollIntoView({ block: "center" });
        const r = el.getBoundingClientRect();
        return document.elementFromPoint(r.right - 4, r.bottom - 4)?.closest("a[href]") === el.querySelector("a[href]");
      });
      assert.ok(corner, `row ${i}: corner is not part of the link`);
    }
    await page.context().close();
  });
});

test("welcome: three steps render and both buttons post without script", async () => {
  for (const lang of LANGS) {
    await withSite(lang, async (site) => {
      const page = await open(site, { script: false });
      const seen = await capture(page);
      const steps = page.locator('[data-pk-component="welcome"] section.pk-welcome');
      assert.equal(await steps.count(), 3);
      for (let i = 0; i < 3; i += 1) {
        const text = await steps.nth(i).innerText();
        assert.ok(text.includes(lang === "de" ? `Schritt ${i + 1} von 3` : `Step ${i + 1} of 3`), text);
      }
      for (const variant of ["primary", "ghost"]) {
        await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
        await page.locator(`[data-pk-example="step_1"] .pk-welcome button[data-pk-variant="${variant}"]`).click();
        await page.waitForLoadState("load");
      }
      const posts = seen.filter((s) => s.method === "POST");
      assert.equal(posts.length, 2, JSON.stringify(seen));
      assert.notEqual(posts[0]!.path, posts[1]!.path);
      for (const post of posts) assert.match(post.body, /pk_csrf=/);
      await page.context().close();
    });
  }
});

test("welcome target: no permanent outline, a 2 px focus ring with offset in the secondary colour on keyboard focus", async () => {
  await withSite("de", async (site) => {
    const page = await open(site);
    const target = page.locator("[data-pk-welcome-target]").first();
    const read = (): Promise<{ focusVisible: boolean; width: string; style: string; offset: number; color: string; secondary: string; ringOffset: number }> =>
      target.evaluate((el) => {
        const s = getComputedStyle(el);
        const probe = document.createElement("span");
        probe.style.color = "var(--pk-color-secondary)";
        probe.style.outlineOffset = "var(--pk-focus-ring-offset)";
        document.body.append(probe);
        const secondary = getComputedStyle(probe).color;
        const ringOffset = parseFloat(getComputedStyle(probe).outlineOffset);
        probe.remove();
        return {
          focusVisible: el.matches(":focus-visible"),
          width: s.outlineWidth,
          style: s.outlineStyle,
          offset: parseFloat(s.outlineOffset),
          color: s.outlineColor,
          secondary,
          ringOffset,
        };
      });
    // At rest the block carries no outline (KIT-054): only the secondary bar at its heading.
    const rest = await read();
    assert.equal(rest.focusVisible, false);
    assert.equal(rest.style, "none");
    // Keyboard focus (the module focuses the block by script after keyboard use): the focus ring.
    await page.keyboard.press("Tab");
    await target.evaluate((el) => (el as HTMLElement).focus());
    const focused = await read();
    assert.equal(focused.focusVisible, true);
    assert.equal(focused.width, "2px");
    assert.equal(focused.style, "solid");
    assert.ok(focused.offset > 0);
    assert.equal(focused.offset, focused.ringOffset);
    assert.equal(focused.color, focused.secondary);
    await page.context().close();
  });
});

test("reduced motion: no transition or animation on lists, menus and the welcome", async () => {
  await withSite("de", async (site) => {
    const page = await open(site, { reducedMotion: "reduce" });
    await page.locator(`${MENU} > summary`).click();
    const moving = await page.evaluate(() => {
      const out: string[] = [];
      const seconds = (v: string): number =>
        Math.max(...v.split(",").map((x) => (x.trim().endsWith("ms") ? parseFloat(x) / 1000 : parseFloat(x)) || 0));
      const selector = ".pk-list, .pk-list *, .pk-menu, .pk-menu *, .pk-welcome, .pk-welcome *, [data-pk-welcome-target], .pk-badge, .pk-count";
      for (const el of Array.from(document.querySelectorAll(selector))) {
        const s = getComputedStyle(el);
        const animation = s.animationName === "none" ? 0 : seconds(s.animationDuration);
        if (seconds(s.transitionDuration) > 0.01 || animation > 0.01) out.push(`${el.tagName}.${el.getAttribute("class")}`);
      }
      return out;
    });
    assert.deepEqual(moving, []);
    await page.context().close();
  });
});
