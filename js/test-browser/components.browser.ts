// Browser test of the layout primitives, section head, card and module tile (contract/patterns,
// components) on the kit's fixture page `papaia-kit components page` (npm run test:browser;
// needs the Chromium of the pinned playwright-core).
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
const THEMES = ["light", "dark"] as const;
type Theme = (typeof THEMES)[number];
const LANGS = ["de", "en"] as const;
type Lang = (typeof LANGS)[number];
const AXE_CORE = (
  JSON.parse(readFileSync(new URL("../../contract/specimen-expected.light.json", import.meta.url), "utf-8")) as {
    tools: { axe_core: string };
  }
).tools.axe_core;
// Known defect of the shell contract (KIT-023), the same as in conform.browser.ts.
const SHELL_DEFECTS = new Set(["label-content-name-mismatch"]);
const GRID = '[data-pk-component="tile"] [data-pk-example="open"] ul.pk-tiles';

let browser: Browser;
const html: Record<Lang, string> = { de: "", en: "" };

before(async () => {
  browser = await chromium.launch();
  for (const lang of LANGS) html[lang] = renderComponents(KIT_DIR, lang);
});

after(async () => {
  await browser.close();
});

async function withSite<T>(
  lang: Lang,
  fn: (site: ReferenceSite) => Promise<T>,
  transform: (h: string) => string = (h) => h,
): Promise<T> {
  const site = await startReferenceSite(KIT_DIR, html[lang], KIT_VERSION, transform, PATH);
  try {
    return await fn(site);
  } finally {
    await site.close();
  }
}

async function open(site: ReferenceSite, theme: Theme, viewport: { width: number; height: number }): Promise<Page> {
  const context = await browser.newContext({ viewport, reducedMotion: "reduce" });
  const page = await context.newPage();
  const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
  assert.equal(response?.status(), 200);
  await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
  await page.evaluate(settle);
  await page.mouse.move(viewport.width - 1, 0);
  return page;
}

/** Number of distinct column positions of the tiles of the six-tile grid. */
async function columns(page: Page): Promise<{ tiles: number; columns: number }> {
  return page.evaluate((grid) => {
    const tiles = [...document.querySelectorAll<HTMLElement>(`${grid} > li.pk-tile`)];
    const lefts = new Set(tiles.map((t) => Math.round(t.getBoundingClientRect().left)));
    return { tiles: tiles.length, columns: lefts.size };
  }, GRID);
}

const noHorizontalScroll = (page: Page): Promise<boolean> =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

test("six tiles: three columns at 1440 px, two at 1024 px, one at 390 px; no scroll at 320 px", async () => {
  await withSite("de", async (site) => {
    for (const [width, wanted] of [
      [1440, 3],
      [1024, 2],
      [390, 1],
      [320, 1],
    ] as const) {
      const page = await open(site, "light", { width, height: 900 });
      const seen = await columns(page);
      assert.equal(seen.tiles, 6);
      assert.equal(seen.columns, wanted, `${width} px`);
      assert.ok(await noHorizontalScroll(page), `${width} px: horizontal scroll`);
      await page.context().close();
    }
  });
  await withSite("en", async (site) => {
    const page = await open(site, "dark", { width: 320, height: 800 });
    assert.ok(await noHorizontalScroll(page), "en, 320 px: horizontal scroll");
    await page.context().close();
  });
});

/**
 * Baseline of the first line of the title and of the action: top of the first text fragment
 * (its content area) plus the ascent of its font, measured with the same computed font.
 */
async function baselines(page: Page, card: string): Promise<{ title: number; action: number; titleBottom: number }> {
  return page.evaluate((sel) => {
    const root = document.querySelector(sel)!;
    const baseline = (el: Element): number => {
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      let node = walker.nextNode();
      while (node && !node.textContent?.trim()) node = walker.nextNode();
      if (!node) throw new Error("no text");
      const range = document.createRange();
      range.selectNodeContents(node);
      const rect = range.getClientRects()[0]!;
      const style = getComputedStyle(node.parentElement!);
      const context = document.createElement("canvas").getContext("2d")!;
      context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      return rect.top + context.measureText(node.textContent ?? "").fontBoundingBoxAscent;
    };
    const title = root.querySelector(".pk-card-head > :is(h2, h3, h4)")!;
    const action = root.querySelector(".pk-card-head > :not(h2, h3, h4)")!;
    return { title: baseline(title), action: baseline(action), titleBottom: title.getBoundingClientRect().bottom };
  }, card);
}

test("card head: title and action on one baseline from 640 px, stacked below", async () => {
  const card = '[data-pk-component="card"] [data-pk-example="default"] .pk-card';
  await withSite("de", async (site) => {
    for (const width of [1440, 700, 640]) {
      const page = await open(site, "light", { width, height: 900 });
      const b = await baselines(page, card);
      assert.ok(Math.abs(b.title - b.action) <= 1, `${width} px: baselines ${b.title} ${b.action}`);
      await page.context().close();
    }
    const narrow = await open(site, "light", { width: 600, height: 900 });
    const actionTop = await narrow.evaluate(
      (sel) => document.querySelector(`${sel} .pk-card-head > :not(h2, h3, h4)`)!.getBoundingClientRect().top,
      card,
    );
    const b = await baselines(narrow, card);
    assert.ok(actionTop >= b.titleBottom - 0.5, `600 px: action ${actionTop} below title ${b.titleBottom}`);
    await narrow.context().close();
  });
});

test("control: a head aligned at the top is found by the baseline check", async () => {
  const card = '[data-pk-component="card"] [data-pk-example="default"] .pk-card';
  const seeded = (h: string): string => h.replace("</head>", "<style>.pk-card-head{align-items:flex-start}</style></head>");
  await withSite(
    "de",
    async (site) => {
      const page = await open(site, "light", { width: 1440, height: 900 });
      const b = await baselines(page, card);
      assert.ok(Math.abs(b.title - b.action) > 1, `baselines ${b.title} ${b.action}`);
      await page.context().close();
    },
    seeded,
  );
});

/** Focus the one link of `selector`, then walk Tab and Shift+Tab around it. */
async function tabStops(page: Page, selector: string): Promise<number> {
  const blocks = await page.locator(selector).count();
  let stops = 0;
  for (let i = 0; i < blocks; i += 1) {
    const block = page.locator(selector).nth(i);
    await block.locator("a[href]").first().focus();
    const inside = () => block.evaluate((el) => el.contains(document.activeElement));
    assert.ok(await inside(), `${selector}[${i}]: link not focusable`);
    await page.keyboard.press("Tab");
    assert.equal(await inside(), false, `${selector}[${i}]: a second tab stop after the link`);
    await page.keyboard.press("Shift+Tab");
    assert.ok(await inside(), `${selector}[${i}]: Shift+Tab does not return`);
    await page.keyboard.press("Shift+Tab");
    assert.equal(await inside(), false, `${selector}[${i}]: a second tab stop before the link`);
    stops += 1;
  }
  return stops;
}

test("a linked card or tile has exactly one tab stop and its whole area is the link", async () => {
  await withSite("de", async (site) => {
    const page = await open(site, "light", { width: 1440, height: 900 });
    assert.ok((await tabStops(page, ".pk-card[data-pk-linked]")) >= 1);
    assert.equal(await tabStops(page, `${GRID} > li.pk-tile[data-pk-state="open"]`), 6);
    // Stretched hit area: a point near the lower right corner of the block hits the link.
    for (const selector of [".pk-card[data-pk-linked]", `${GRID} > li.pk-tile`]) {
      const target = await page.evaluate((sel) => {
        const el = document.querySelector(sel)!;
        el.scrollIntoView({ block: "center" });
        const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.right - 6, r.bottom - 6);
        return hit?.closest("a[href]") === el.querySelector("a[href]");
      }, selector);
      assert.ok(target, `${selector}: corner is not part of the link`);
    }
    await page.context().close();
  });
});

test("tile no_access: text in --pk-color-text without opacity, lock symbol and word present", async () => {
  for (const lang of LANGS) {
    await withSite(lang, async (site) => {
      for (const theme of THEMES) {
        const page = await open(site, theme, { width: 1440, height: 900 });
        const seen = await page.evaluate(() => {
          const tile = document.querySelector('li.pk-tile[data-pk-state="no_access"]')!;
          const probe = document.createElement("span");
          probe.style.color = "var(--pk-color-text)";
          tile.append(probe);
          const text = getComputedStyle(probe).color;
          probe.remove();
          const colours = new Set<string>();
          const opacities = new Set<string>();
          const walker = document.createTreeWalker(tile, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            if (!node.textContent?.trim()) continue;
            const parent = node.parentElement!;
            colours.add(getComputedStyle(parent).color);
            for (let el: Element | null = parent; el; el = el.parentElement) opacities.add(getComputedStyle(el).opacity);
          }
          const lock = tile.querySelector('svg[data-pk-symbol="lock"]');
          const box = lock?.getBoundingClientRect();
          return {
            text,
            colours: [...colours],
            opacities: [...opacities],
            lock: Boolean(box && box.width > 0 && box.height > 0),
            words: tile.textContent ?? "",
          };
        });
        assert.deepEqual(seen.colours, [seen.text], `${lang} ${theme}`);
        assert.deepEqual(seen.opacities, ["1"], `${lang} ${theme}`);
        assert.ok(seen.lock, `${lang} ${theme}: lock symbol`);
        assert.ok(seen.words.includes(lang === "de" ? "Kein Zugang" : "No access"), `${lang} ${theme}`);
        await page.context().close();
      }
    });
  }
});

test("axe on every example: no critical or serious finding", async () => {
  for (const lang of LANGS) {
    await withSite(lang, async (site) => {
      for (const viewport of [
        { width: 1440, height: 900 },
        { width: 390, height: 844 },
      ]) {
        const runs = await runAudit({
          browser,
          baseUrl: site.url,
          paths: [PATH],
          lang,
          themes: [...THEMES],
          axeVersion: AXE_CORE,
          viewport,
        });
        assert.ok(runs.length >= 2);
        const blocking = evaluateAxe(runs, [])
          .blocking.filter((v) => !SHELL_DEFECTS.has(v.id))
          .map((v) => `${v.theme}:${v.state} ${v.id} ${(v.targets ?? []).join(",")}`);
        assert.deepEqual(blocking, [], `${lang} ${viewport.width}`);
      }
    });
  }
});
