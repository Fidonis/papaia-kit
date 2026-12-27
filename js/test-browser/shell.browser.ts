// Browser test of the shell's appearance switch and menu button (contract/shell/shell.md
// section 7 and 8) on documents of `papaia-kit shell render` (npm run test:browser).
//
// The switch names the action: the appearance it turns on, never the one that shows. With a
// stored choice the server renders it; when the person follows the system setting, shell.js
// sets label, symbol and value from prefers-color-scheme on load and on every change.
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser, type Page } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { settle } from "../src/conform/collect.ts";
import { renderShellInput, startReferenceSite, type ReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const PATH = "/_kit/shell";
const INPUT = join(KIT_DIR, "contract", "shell", "inputs", "rs-anna-de-light.json");
const LANGS = ["de", "en"] as const;
const STORED = ["light", "dark", "system"] as const;
const SCHEMES = ["light", "dark"] as const;
type Lang = (typeof LANGS)[number];
type Stored = (typeof STORED)[number];
type Scheme = (typeof SCHEMES)[number];
const SWITCH = 'form[action="/_kit/appearance"] button[name="appearance"]';
const LABEL: Record<Lang, Record<Scheme, string>> = {
  de: { dark: "Dunkler Modus", light: "Heller Modus" },
  en: { dark: "Dark mode", light: "Light mode" },
};
const MENU: Record<Lang, string> = { de: "Menü", en: "Menu" };

let browser: Browser;
let workDir: string;
const html = new Map<string, string>();

before(async () => {
  browser = await chromium.launch();
  workDir = mkdtempSync(join(tmpdir(), "pk-shell-"));
  const base = JSON.parse(readFileSync(INPUT, "utf-8")) as Record<string, unknown>;
  for (const lang of LANGS) {
    for (const stored of STORED) {
      const file = join(workDir, `${lang}-${stored}.json`);
      writeFileSync(file, JSON.stringify({ ...base, locale: lang, theme: stored }));
      html.set(`${lang}-${stored}`, renderShellInput(KIT_DIR, file));
    }
  }
});

after(async () => {
  await browser.close();
  rmSync(workDir, { recursive: true, force: true });
});

async function withSite<T>(lang: Lang, stored: Stored, fn: (site: ReferenceSite) => Promise<T>): Promise<T> {
  const site = await startReferenceSite(KIT_DIR, html.get(`${lang}-${stored}`)!, KIT_VERSION, undefined, PATH);
  try {
    return await fn(site);
  } finally {
    await site.close();
  }
}

async function open(
  site: ReferenceSite,
  options: { scheme: Scheme; width?: number; height?: number; script?: boolean },
): Promise<Page> {
  const context = await browser.newContext({
    viewport: { width: options.width ?? 1440, height: options.height ?? 900 },
    colorScheme: options.scheme,
    reducedMotion: "reduce",
    javaScriptEnabled: options.script ?? true,
  });
  const page = await context.newPage();
  const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
  assert.equal(response?.status(), 200);
  if (options.script ?? true) await page.evaluate(settle);
  return page;
}

interface SwitchState {
  value: string | null;
  label: string;
  icon: string;
}

async function switchState(page: Page): Promise<SwitchState> {
  return page.locator(SWITCH).evaluate((button) => ({
    value: button.getAttribute("value"),
    label: (button.querySelector(".pk-label")?.textContent ?? "").trim(),
    icon: (button.querySelector("use")?.getAttribute("href") ?? "").replace(/^.*#pk-icon-/, ""),
  }));
}

/** What the switch must show while `shown` is the appearance on screen. */
function offer(lang: Lang, shown: Scheme): SwitchState {
  const other: Scheme = shown === "dark" ? "light" : "dark";
  return { value: other, label: LABEL[lang][other], icon: other === "light" ? "sun" : "moon" };
}

async function accessibleNameIs(page: Page, name: string): Promise<boolean> {
  return (await page.getByRole("button", { name, exact: true }).count()) === 1;
}

test("a stored choice: the switch names the other appearance, whatever the system setting", async () => {
  for (const lang of LANGS) {
    for (const stored of ["light", "dark"] as const) {
      await withSite(lang, stored, async (site) => {
        for (const scheme of SCHEMES) {
          const page = await open(site, { scheme });
          const want = offer(lang, stored);
          assert.deepEqual(await switchState(page), want, `${lang} stored ${stored}, system ${scheme}`);
          assert.ok(await accessibleNameIs(page, want.label), `${lang} ${stored}: accessible name`);
          await page.context().close();
        }
      });
    }
  }
});

test("following the system setting: label, symbol and value come from prefers-color-scheme", async () => {
  for (const lang of LANGS) {
    await withSite(lang, "system", async (site) => {
      for (const scheme of SCHEMES) {
        const page = await open(site, { scheme });
        assert.equal(await page.evaluate(() => document.documentElement.hasAttribute("data-theme")), false);
        const want = offer(lang, scheme);
        assert.deepEqual(await switchState(page), want, `${lang} system ${scheme} on load`);
        assert.ok(await accessibleNameIs(page, want.label), `${lang} system ${scheme}: accessible name`);
        // The system setting changes while the page is open.
        const other: Scheme = scheme === "dark" ? "light" : "dark";
        await page.emulateMedia({ colorScheme: other });
        await page.waitForFunction(
          ([sel, label]) => document.querySelector(sel)?.querySelector(".pk-label")?.textContent?.trim() === label,
          [SWITCH, offer(lang, other).label] as const,
          { timeout: 5000 },
        );
        assert.deepEqual(await switchState(page), offer(lang, other), `${lang} system ${scheme} -> ${other}`);
        await page.context().close();
      }
    });
  }
});

test("following a dark system setting, the switch posts light to the appearance endpoint", async () => {
  await withSite("de", "system", async (site) => {
    const page = await open(site, { scheme: "dark" });
    const posts: string[] = [];
    await page.route("**/_kit/appearance", async (route) => {
      posts.push(route.request().postData() ?? "");
      await route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>ok</title>" });
    });
    await page.locator(SWITCH).click();
    await page.waitForURL("**/_kit/appearance");
    assert.equal(posts.length, 1);
    assert.match(posts[0]!, /(^|&)appearance=light(&|$)/);
    await page.context().close();
  });
});

test("without the script the server label stays and the form still posts", async () => {
  await withSite("de", "system", async (site) => {
    const page = await open(site, { scheme: "dark", script: false });
    assert.deepEqual(await switchState(page), offer("de", "light"));
    const posts: string[] = [];
    await page.route("**/_kit/appearance", async (route) => {
      posts.push(route.request().postData() ?? "");
      await route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>ok</title>" });
    });
    await page.locator(SWITCH).click();
    await page.waitForURL("**/_kit/appearance");
    assert.equal(posts.length, 1);
    assert.match(posts[0]!, /(^|&)appearance=dark(&|$)/);
    await page.context().close();
  });
});

test("390 px: the menu button reads Menü/Menu, shows its symbol and stays on one line", async () => {
  for (const lang of LANGS) {
    await withSite(lang, "light", async (site) => {
      for (const scheme of SCHEMES) {
        const page = await open(site, { scheme, width: 390 });
        const button = page.getByRole("button", { name: MENU[lang], exact: true });
        assert.equal(await button.count(), 1, `${lang} ${scheme}: accessible name`);
        const box = await page.locator(".pk-menu-button").evaluate((el) => {
          const label = el.querySelector(".pk-label")!;
          const icon = el.querySelector("svg.pk-icon")!;
          const range = document.createRange();
          range.selectNodeContents(label);
          const lines = new Set([...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)));
          const l = label.getBoundingClientRect();
          const i = icon.getBoundingClientRect();
          return {
            text: (label.textContent ?? "").trim(),
            lines: lines.size,
            iconHidden: icon.getAttribute("aria-hidden"),
            iconSymbol: icon.querySelector("use")?.getAttribute("href") ?? "",
            iconWidth: i.width,
            iconDisplay: getComputedStyle(icon).display,
            sameRow: i.top < l.bottom && i.bottom > l.top,
            iconBeforeLabel: i.right <= l.left,
          };
        });
        assert.equal(box.text, MENU[lang]);
        assert.equal(box.lines, 1, `${lang} ${scheme}: label wraps`);
        assert.equal(box.iconHidden, "true");
        assert.ok(box.iconSymbol.endsWith("#pk-icon-menu"), box.iconSymbol);
        assert.ok(box.iconWidth >= 16 && box.iconDisplay !== "none", `${lang} ${scheme}: symbol not shown`);
        assert.ok(box.sameRow && box.iconBeforeLabel, `${lang} ${scheme}: symbol not next to the label`);
        const symbolServed = await page.evaluate(async (href) => {
          const response = await fetch(href.split("#")[0]!);
          return (await response.text()).includes('id="pk-icon-menu"');
        }, box.iconSymbol);
        assert.ok(symbolServed, "the kit sprite carries the menu symbol");
        await page.context().close();
      }
    });
  }
});

test("the page column is centred above the width cap; header row, notice and main share both edges", async () => {
  const notice = renderShellInput(KIT_DIR, join(KIT_DIR, "contract", "shell", "inputs", "notice-anna-de-dark.json"));
  const site = await startReferenceSite(KIT_DIR, notice, KIT_VERSION, undefined, PATH);
  try {
    for (const width of [2560, 1440, 1100]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 }, reducedMotion: "reduce" });
      const page = await context.newPage();
      const response = await page.goto(`${site.url}${PATH}`, { waitUntil: "load" });
      assert.equal(response?.status(), 200);
      await page.evaluate(settle);
      const box = await page.evaluate(() => {
        const rect = (s: string) => document.querySelector(s)!.getBoundingClientRect();
        const main = document.querySelector<HTMLElement>("#pk-main")!;
        const style = getComputedStyle(main);
        const m = main.getBoundingClientRect();
        const column = rect(".pk-content");
        return {
          capped: m.width < column.width - 1,
          gapStart: m.left - column.left,
          gapEnd: column.right - m.right,
          contentStart: m.left + parseFloat(style.paddingLeft),
          contentEnd: m.right - parseFloat(style.paddingRight),
          rowStart: rect(".pk-page-header-inner").left,
          rowEnd: rect(".pk-page-header-inner").right,
          noticeStart: rect(".pk-notice p").left,
          noticeEnd: rect(".pk-notice p").right,
        };
      });
      const near = (a: number, b: number, what: string) => assert.ok(Math.abs(a - b) <= 1, `${width}: ${what} ${a} vs ${b}`);
      assert.equal(box.capped, width === 2560, `${width}: cap`);
      near(box.gapStart, box.gapEnd, "space before and after main");
      near(box.rowStart, box.contentStart, "start of header row and content");
      near(box.rowEnd, box.contentEnd, "end of header row and content");
      near(box.noticeStart, box.contentStart, "start of notice and content");
      near(box.noticeEnd, box.contentEnd, "end of notice and content");
      await context.close();
    }
  } finally {
    await site.close();
  }
});

test("a sidebar that scrolls shows a cue at the edge with more entries, one that does not looks as before", async () => {
  await withSite("de", "light", async (site) => {
    const scrollers = (page: Page) =>
      page.evaluate(() =>
        [document.querySelector(".pk-sidebar"), document.querySelector(".pk-sidebar > .pk-nav")]
          .filter((el): el is HTMLElement => el !== null)
          .map((el) => {
            const style = getComputedStyle(el);
            return {
              scrolls: el.scrollHeight > el.clientHeight + 1,
              attachment: style.backgroundAttachment,
              image: style.backgroundImage,
              color: style.backgroundColor,
            };
          }),
      );
    const low = await open(site, { scheme: "light", height: 320 });
    const lowSeen = await scrollers(low);
    const scrolling = lowSeen.filter((s) => s.scrolls);
    assert.ok(scrolling.length > 0, JSON.stringify(lowSeen));
    for (const s of scrolling) {
      assert.match(s.attachment, /local/);
      assert.equal((s.image.match(/linear-gradient/g) ?? []).length, 4, s.image);
    }
    await low.context().close();
    const tall = await open(site, { scheme: "light", height: 1600 });
    const tallSeen = await scrollers(tall);
    assert.ok(tallSeen.every((s) => !s.scrolls), JSON.stringify(tallSeen));
    // The ground stays the raised surface; the covers hide the shades when nothing scrolls.
    assert.equal(new Set(tallSeen.map((s) => s.color)).size, 1);
    await tall.context().close();
  });
});
