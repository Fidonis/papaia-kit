// Browser test of the base layer pk.base (contract/base.md) on the kit's fixture page of plain
// semantic HTML (npm run test:browser; needs the Chromium of the pinned playwright-core).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { chromium, type Browser, type Page } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import {
  BASE_READ_PROPS,
  compareBase,
  compareDefaults,
  loadBaseExpected,
  type BaseExpected,
} from "../src/conform/base.ts";
import { collectStyles, settle } from "../src/conform/collect.ts";
import { compareImages } from "../src/conform/imgdiff.ts";
import { decodePng } from "../src/conform/png.ts";
import { renderBase, startReferenceSite, type ReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const PATH = "/_kit/base";
const THEMES = ["light", "dark"] as const;
type Theme = (typeof THEMES)[number];

let browser: Browser;
let html: string;
const expected: Record<Theme, BaseExpected> = {
  light: loadBaseExpected(KIT_DIR, "light"),
  dark: loadBaseExpected(KIT_DIR, "dark"),
};

before(async () => {
  browser = await chromium.launch();
  html = renderBase(KIT_DIR, "de");
});

after(async () => {
  await browser.close();
});

async function withSite<T>(fn: (site: ReferenceSite) => Promise<T>, transform?: (h: string) => string): Promise<T> {
  const site = await startReferenceSite(KIT_DIR, html, KIT_VERSION, transform, PATH);
  try {
    return await fn(site);
  } finally {
    await site.close();
  }
}

async function open(site: ReferenceSite, theme: Theme, viewport = expected.light.viewports.desktop): Promise<Page> {
  const context = await browser.newContext({ viewport, reducedMotion: "reduce" });
  const page = await context.newPage();
  const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
  assert.equal(response?.status(), 200);
  await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
  await page.evaluate(settle);
  // Park the pointer outside every element of the fixture.
  await page.mouse.move(viewport.width - 1, 0);
  return page;
}

/** Computed styles of every element, each in its state (rest, hover, pressed, disabled). */
async function observe(page: Page, exp: BaseExpected): Promise<Record<string, Record<string, string> | null>> {
  const still = Object.fromEntries(
    Object.entries(exp.selectors).filter(([n]) => exp.states[n] === "rest" || exp.states[n] === "disabled"),
  );
  const out = await page.evaluate(collectStyles, { selectors: still, props: BASE_READ_PROPS });
  for (const [name, selector] of Object.entries(exp.selectors)) {
    const state = exp.states[name];
    if (state !== "hover" && state !== "active") continue;
    const target = page.locator(selector);
    if ((await target.count()) !== 1) {
      out[name] = null;
      continue;
    }
    await target.hover();
    if (state === "active") await page.mouse.down();
    await page.evaluate(settle);
    const seen = await page.evaluate(collectStyles, { selectors: { [name]: selector }, props: BASE_READ_PROPS });
    out[name] = seen[name] ?? null;
    if (state === "active") await page.mouse.up();
    await page.mouse.move(1, 1);
  }
  return out;
}

const withoutKit = (h: string): string => h.replace(/<link rel="stylesheet"[^>]*>/g, "");

test("computed styles of the fixture equal base-expected in both themes", async () => {
  await withSite(async (site) => {
    for (const theme of THEMES) {
      const page = await open(site, theme);
      const deviations = compareBase(expected[theme], await observe(page, expected[theme]));
      assert.deepEqual(deviations, [], `${theme}: ${JSON.stringify(deviations, null, 1)}`);
      await page.context().close();
    }
  });
});

test("no element of the fixture keeps the browser default", async () => {
  for (const theme of THEMES) {
    const styled = await withSite(async (site) => {
      const page = await open(site, theme);
      const seen = await observe(page, expected[theme]);
      await page.context().close();
      return seen;
    });
    const bare = await withSite(async (site) => {
      const page = await open(site, theme);
      const seen = await observe(page, expected[theme]);
      await page.context().close();
      return seen;
    }, withoutKit);
    const kept = compareDefaults(expected[theme], styled, bare);
    assert.deepEqual(kept, [], `${theme}: ${JSON.stringify(kept)}`);
  }
});

test("a seeded rule that brings back a browser default is found", async () => {
  const seeded = (h: string): string =>
    h.replace("</head>", "<style>fieldset{border:2px groove ThreeDFace;padding:0.35em 0.75em 0.625em}</style></head>");
  const styled = await withSite(async (site) => {
    const page = await open(site, "light");
    const seen = await observe(page, expected.light);
    await page.context().close();
    return seen;
  }, seeded);
  const bare = await withSite(async (site) => {
    const page = await open(site, "light");
    const seen = await observe(page, expected.light);
    await page.context().close();
    return seen;
  }, withoutKit);
  const kept = compareDefaults(expected.light, styled, bare).map((d) => `${d.name}:${d.property}`);
  assert.ok(kept.includes("fieldset:border-top-style"), kept.join(", "));
});

async function linkShots(page: Page, theme: Theme): Promise<{ visited: Uint8Array; fresh: Uint8Array }> {
  // Visits count per (link, top-level site, frame): follow the link from the page itself.
  await Promise.all([page.waitForURL(/\/_kit\/base$/), page.click('[data-pk-visit="visited"]')]);
  await page.waitForLoadState("load");
  await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
  await page.mouse.move(1, 1);
  await page.evaluate(settle);
  return {
    visited: await page.locator('[data-pk-visit="visited"]').screenshot({ animations: "disabled", caret: "hide", scale: "css" }),
    fresh: await page.locator('[data-pk-visit="fresh"]').screenshot({ animations: "disabled", caret: "hide", scale: "css" }),
  };
}

/**
 * A page in a browser that records visits: the headless shell and off-the-record contexts never
 * draw :visited, so this one test runs in a persistent profile of the full Chromium build.
 */
async function openWithHistory(site: ReferenceSite, theme: Theme, fn: (page: Page) => Promise<void>): Promise<void> {
  const profile = mkdtempSync(join(tmpdir(), "pk-base-visited-"));
  const context = await chromium.launchPersistentContext(profile, {
    channel: "chromium",
    viewport: expected.light.viewports.desktop,
    reducedMotion: "reduce",
  });
  try {
    const page = await context.newPage();
    await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
    await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
    await fn(page);
  } finally {
    await context.close();
    rmSync(profile, { recursive: true, force: true });
  }
}

test("a visited link is drawn in the colour of an unvisited one", async () => {
  // Computed styles never reveal :visited, so the two links are compared as pixels.
  await withSite(async (site) => {
    for (const theme of THEMES) {
      await openWithHistory(site, theme, async (page) => {
        const shots = await linkShots(page, theme);
        const result = compareImages(decodePng(shots.visited), decodePng(shots.fresh));
        assert.ok(result.ok && result.ratio === 0, `${theme}: ${result.ratio}`);
      });
    }
  });
  // Control: the visited state is real in this browser, so a visited colour would show.
  const seeded = (h: string): string => h.replace("</head>", "<style>a:visited{color:#ff0000 !important}</style></head>");
  await withSite(async (site) => {
    await openWithHistory(site, "light", async (page) => {
      const shots = await linkShots(page, "light");
      assert.equal(compareImages(decodePng(shots.visited), decodePng(shots.fresh)).ok, false);
    });
  }, seeded);
});

interface Box {
  left: number;
  right: number;
  top: number;
  height: number;
  style: Record<string, string>;
}

async function boxes(page: Page, selector: string): Promise<Box[]> {
  return page.evaluate((sel) => {
    return [...document.querySelectorAll<HTMLElement>(sel)].map((el) => {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      const style = Object.fromEntries(
        ["box-sizing", "font-family", "font-size", "font-weight", "line-height", "padding-top", "padding-left", "border-top-width", "margin-top", "vertical-align"].map((p) => [p, s.getPropertyValue(p)]),
      );
      return { left: r.left, right: r.right, top: r.top, height: r.height, style };
    });
  }, selector);
}

test("adjacent buttons: gap of at least 8 px, equal height, <a> and <button> render the same box", async () => {
  await withSite(async (site) => {
    const page = await open(site, "light");
    for (const row of ["mixed", "actions", "plain", "disabled"]) {
      const found = await boxes(page, `[data-pk-row="${row}"] > .pk-btn`);
      assert.ok(found.length >= 2, row);
      for (let i = 1; i < found.length; i += 1) {
        const [a, b] = [found[i - 1]!, found[i]!];
        if (Math.abs(a.top - b.top) > 1) continue; // wrapped onto the next line
        assert.ok(b.left - a.right >= 8 - 0.5, `${row}[${i}]: gap ${b.left - a.right}`);
        assert.ok(Math.abs(a.height - b.height) <= 0.5, `${row}[${i}]: heights ${a.height} ${b.height}`);
      }
    }
    const [link, button] = await boxes(page, '[data-pk-row="mixed"] > .pk-btn');
    assert.ok(link && button);
    assert.equal(link.height, button.height);
    assert.equal(link.height, 40);
    assert.deepEqual(link.style, button.style);
    await page.context().close();
  });
});

test("a field and one button stay on one line in .pk-inline and wrap below 480 px", async () => {
  await withSite(async (site) => {
    const wide = await open(site, "light");
    const [field] = await boxes(wide, ".pk-inline > input");
    const [button] = await boxes(wide, ".pk-inline > .pk-btn");
    assert.ok(field && button && Math.abs(field.top - button.top) <= 1 && button.left > field.right);
    await wide.context().close();
    const narrow = await open(site, "light", { width: 400, height: 800 });
    const [f2] = await boxes(narrow, ".pk-inline > input");
    const [b2] = await boxes(narrow, ".pk-inline > .pk-btn");
    assert.ok(f2 && b2 && b2.top > f2.top, "wraps below 480 px");
    await narrow.context().close();
  });
});

test("fields stop at 32rem (textarea 40rem) and take the full width below 640 px", async () => {
  await withSite(async (site) => {
    const wide = await open(site, "light");
    const width = (p: Page, sel: string) => p.evaluate((s) => document.querySelector(s)!.getBoundingClientRect().width, sel);
    assert.equal(await width(wide, '[data-pk-base="input-text"]'), 512);
    assert.equal(await width(wide, '[data-pk-base="textarea"]'), 640);
    await wide.context().close();
    const narrow = await open(site, "light", { width: 600, height: 800 });
    const main = await narrow.evaluate(() => {
      const m = document.querySelector("#pk-main")!;
      const s = getComputedStyle(m);
      return m.getBoundingClientRect().width - Number.parseFloat(s.paddingLeft) - Number.parseFloat(s.paddingRight);
    });
    assert.ok(Math.abs((await width(narrow, '[data-pk-base="input-text"]')) - main) <= 1);
    await narrow.context().close();
  });
});

/** Distinct line boxes of the text inside an element (one rect per line fragment). */
async function lines(page: Page, selector: string): Promise<number> {
  return page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return -1;
    const range = document.createRange();
    range.selectNodeContents(el);
    const tops = new Set<number>();
    for (const rect of range.getClientRects()) {
      if (rect.width > 0 && rect.height > 0) tops.add(Math.round(rect.top));
    }
    return tops.size;
  }, selector);
}

test("390 px: the menu button label stays on one line and the h1 never splits without hyphen", async () => {
  await withSite(async (site) => {
    for (const theme of THEMES) {
      const page = await open(site, theme, expected.light.viewports.narrow);
      assert.equal(await lines(page, ".pk-menu-button .pk-label"), 1, `${theme}: menu label`);
      assert.equal(await lines(page, '[data-pk-zone="page-header"] h1'), 1, `${theme}: h1`);
      const hyphens = await page.evaluate(() =>
        [".pk-page-heading h1", ".pk-breadcrumb", ".pk-nav a .pk-label"].map((s) => {
          const el = document.querySelector(s);
          return el ? getComputedStyle(el).hyphens : "missing";
        }),
      );
      assert.deepEqual(hyphens, ["auto", "auto", "auto"]);
      const reflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
      assert.ok(reflow, `${theme}: horizontal scroll at 390 px`);
      await page.context().close();
    }
  });
});

test("a navigation row breaks at the space and keeps a word that fits on a line whole", async () => {
  await withSite(async (site) => {
    const page = await open(site, "light", expected.light.viewports.desktop);
    const row = await page.evaluate(() => {
      document.documentElement.lang = "de";
      const label = document.querySelector<HTMLElement>(".pk-nav a .pk-label");
      if (!label) return null;
      const wordLines = (before: string, word: string): number => {
        label.textContent = before + word;
        const range = document.createRange();
        range.setStart(label.firstChild!, before.length);
        range.setEnd(label.firstChild!, before.length + word.length);
        return new Set(Array.from(range.getClientRects(), (rect) => Math.round(rect.top))).size;
      };
      const fits = wordLines("Sprache und ", "Erscheinungsbild");
      const long = wordLines("", "Benachrichtigungseinstellungen".repeat(2));
      return {
        limit: getComputedStyle(label).getPropertyValue("hyphenate-limit-chars").split(" ")[0],
        fits,
        longBreaks: long > 1,
        longFits: label.scrollWidth <= label.clientWidth,
      };
    });
    assert.deepEqual(row, { limit: "22", fits: 1, longBreaks: true, longFits: true });
    await page.context().close();
  });
});

test("the account row never adds a hyphen to a name and breaks before it", async () => {
  await withSite(async (site) => {
    const page = await open(site, "light", expected.light.viewports.desktop);
    const row = await page.evaluate(() => {
      const label = document.querySelector<HTMLElement>(".pk-account > summary .pk-label");
      if (!label) return null;
      const prefix = "Kontomenü für ";
      const nameLines = (name: string): number => {
        label.textContent = prefix + name;
        const range = document.createRange();
        range.setStart(label.firstChild!, prefix.length);
        range.setEnd(label.firstChild!, prefix.length + name.length);
        return new Set(Array.from(range.getClientRects(), (rect) => Math.round(rect.top))).size;
      };
      const login = nameLines("anna.beispielname");
      const long = nameLines("anna.beispielname".repeat(4));
      return {
        hyphens: getComputedStyle(label).hyphens,
        login,
        longBreaks: long > 1,
        longFits: label.scrollWidth <= label.clientWidth,
      };
    });
    assert.deepEqual(row, { hyphens: "manual", login: 1, longBreaks: true, longFits: true });
    await page.context().close();
  });
});
