// Browser test of the state visuals (KIT-049, oberflaeche 5, PLT-61-A5/A11) on the kit's reference
// specimen page: symbols and text in every tone, motion under reduced motion, target sizes, close.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser, type Page } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { settle } from "../src/conform/collect.ts";
import { renderSpecimen, startReferenceSite, type ReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const THEMES = ["light", "dark"] as const;
type Motion = "reduce" | "no-preference";

let browser: Browser;
let site: ReferenceSite;

before(async () => {
  browser = await chromium.launch();
  site = await startReferenceSite(KIT_DIR, renderSpecimen(KIT_DIR, "flow", "de"), KIT_VERSION);
});

after(async () => {
  await browser.close();
  await site.close();
});

async function open(theme: string, reducedMotion: Motion): Promise<Page> {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, reducedMotion });
  const page = await context.newPage();
  const response = await page.goto(`${site.url}/_kit/specimen`, { waitUntil: "load" });
  assert.equal(response?.status(), 200);
  await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
  await page.evaluate(settle);
  return page;
}

/** Longest transition and running animation (seconds) of every element, by a short path. */
function motion(): Record<string, { transition: number; animation: number }> {
  const seconds = (list: string): number =>
    Math.max(...list.split(",").map((v) => (v.trim().endsWith("ms") ? parseFloat(v) / 1000 : parseFloat(v)) || 0));
  const out: Record<string, { transition: number; animation: number }> = {};
  for (const el of Array.from(document.querySelectorAll("body *"))) {
    for (const pseudo of [null, "::before", "::after"]) {
      const style = getComputedStyle(el, pseudo);
      const transition = seconds(style.transitionDuration);
      const animation = style.animationName === "none" ? 0 : seconds(style.animationDuration);
      if (transition > 0.01 || animation > 0.01) {
        const cls = typeof el.className === "string" ? el.className : el.getAttribute("class");
        out[`${el.tagName.toLowerCase()}.${cls ?? ""}${pseudo ?? ""}`] = { transition, animation };
      }
    }
  }
  return out;
}

test("reduced motion: no computed animation or transition longer than 0.01 s", async () => {
  for (const theme of THEMES) {
    const page = await open(theme, "reduce");
    const moving = await page.evaluate(motion);
    assert.deepEqual(moving, {}, `${theme}: ${JSON.stringify(moving)}`);
    await page.context().close();
  }
});

test("without reduced motion the toast moves in 0.2 s and the loading symbol turns", async () => {
  const page = await open("light", "no-preference");
  const toast = await page.locator('[data-pk-specimen="toast-success"]').evaluate((el) => getComputedStyle(el).transitionDuration);
  assert.ok(toast.split(",").every((v) => v.trim() === "0.2s"), toast);
  const spin = await page.locator('[data-pk-specimen="loading"] .pk-icon').evaluate((el) => getComputedStyle(el).animationName);
  assert.equal(spin, "pk-spin");
  await page.context().close();
});

test("every tone and state shows a hidden symbol in its colour and a text, both themes", async () => {
  for (const theme of THEMES) {
    const page = await open(theme, "reduce");
    const seen = await page.evaluate(() =>
      Array.from(document.querySelectorAll(".pk-toast, .pk-alert, .pk-error, .pk-empty, .pk-loading")).map((el) => {
        const svg = el.querySelector(":scope > svg.pk-icon");
        const box = svg?.getBoundingClientRect();
        return {
          name: el.getAttribute("data-pk-specimen"),
          hidden: svg?.getAttribute("aria-hidden"),
          symbol: svg?.querySelector("use")?.getAttribute("href")?.split("#")[1] ?? null,
          drawn: (box?.width ?? 0) >= 16 && (box?.height ?? 0) >= 16,
          text: (el as HTMLElement).innerText.trim().length > 0,
          symbolColor: svg ? getComputedStyle(svg).color : null,
          border: getComputedStyle(el).borderTopColor,
        };
      }),
    );
    // Four toasts, empty, loading, error; since KIT-052 also the undo toast and four alerts.
    assert.equal(seen.length, 12, JSON.stringify(seen));
    for (const item of seen) {
      assert.equal(item.hidden, "true", `${theme} ${item.name}`);
      assert.ok(item.symbol?.startsWith("pk-icon-"), `${theme} ${item.name}`);
      assert.ok(item.drawn, `${theme} ${item.name}: symbol not drawn`);
      assert.ok(item.text, `${theme} ${item.name}: no text`);
      if (item.name?.startsWith("toast-") || item.name === "error") {
        assert.equal(item.symbolColor, item.border, `${theme} ${item.name}: symbol not in the state colour`);
      }
    }
    await page.context().close();
  }
});

test("symbol-only and small buttons have a name and at least 24 x 24 px", async () => {
  const page = await open("light", "reduce");
  const buttons = await page.evaluate(() =>
    Array.from(document.querySelectorAll(".pk-btn[data-pk-icon-only], .pk-btn[data-pk-size='sm']")).map((el) => {
      const box = el.getBoundingClientRect();
      return { name: el.getAttribute("aria-label") ?? (el as HTMLElement).innerText.trim(), w: box.width, h: box.height };
    }),
  );
  assert.ok(buttons.length >= 5);
  for (const b of buttons) {
    assert.ok(b.name.length > 0, JSON.stringify(b));
    assert.ok(b.w >= 24 && b.h >= 24, JSON.stringify(b));
  }
  await page.context().close();
});

test("the close button removes its toast", async () => {
  for (const reducedMotion of ["reduce", "no-preference"] as const) {
    const page = await open("light", reducedMotion);
    await page.locator('[data-pk-specimen="toast-info"] [data-pk-dismiss]').click();
    await page.locator('[data-pk-specimen="toast-info"]').waitFor({ state: "detached", timeout: 2000 });
    assert.equal(await page.locator('[data-pk-specimen="toast-success"]').count(), 1);
    await page.context().close();
  }
});
