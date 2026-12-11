// Browser test of the split view, the side panel and the composer (components side_panel and
// composer of contract/patterns/) on the fixture page of `papaia-kit components page`
// (npm run test:browser): the panel grows with the split within its bounds, below 48rem only
// one of view and panel shows, and the composer's field keeps the whole width of the panel.
// The page loads side-panel.js (assets.side_panel): open and close, width by keys and
// pointer, kept state per device, splits rendered later, and the composer's Enter key.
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

const SCRIPT = /<script src="[^"]*\/js\/side-panel\.js" defer><\/script>\n?/;

let browser: Browser;
let site: ReferenceSite;
let plain: ReferenceSite;

before(async () => {
  browser = await chromium.launch();
  const html = renderComponents(KIT_DIR, "de");
  assert.match(html, SCRIPT, "the components page loads side-panel.js");
  site = await startReferenceSite(KIT_DIR, html, KIT_VERSION, undefined, PATH);
  plain = await startReferenceSite(KIT_DIR, html, KIT_VERSION, (h) => h.replace(SCRIPT, ""), PATH);
});

after(async () => {
  await site.close();
  await plain.close();
  await browser.close();
});

async function open(width: number, height = 1000, from: ReferenceSite = site): Promise<Page> {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: "reduce" });
  const page = await context.newPage();
  const response = await page.goto(`${from.url}${PATH}`, { waitUntil: "load" });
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
  const page = await open(1440, 1000, plain);
  const shown = await page.locator(EXAMPLE("closed")).evaluate((split) =>
    [".pk-side-launcher", "[data-pk-side-close]", ".pk-side-resize"].map(
      (s) => getComputedStyle(split.querySelector(s)!).display !== "none",
    ),
  );
  assert.deepEqual(shown, [false, false, false]);
  await page.context().close();
});

// --- side-panel.js -----------------------------------------------------------------------

const AUTO = EXAMPLE("auto");

async function panelState(page: Page, selector = AUTO) {
  // Under reduced motion the kit shortens every transition to 0.01 s instead of dropping it:
  // a new width shows once the transition, which starts with the next frame, has ended.
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await page.evaluate(settle);
  return page.locator(selector).evaluate((split) => {
    const panel = split.querySelector<HTMLElement>(".pk-side-panel")!;
    const edge = split.querySelector<HTMLElement>(".pk-side-resize")!;
    const launcher = split.querySelector<HTMLElement>(".pk-side-launcher")!;
    const shown = (e: Element) => getComputedStyle(e).display !== "none";
    return {
      side: split.getAttribute("data-pk-side"),
      panel: shown(panel),
      view: shown(split.querySelector(".pk-split-main")!),
      launcher: shown(launcher),
      expanded: launcher.getAttribute("aria-expanded"),
      edge: shown(edge),
      width: Math.round(panel.getBoundingClientRect().width),
      valuenow: Number(edge.getAttribute("aria-valuenow")),
      focus: document.activeElement === launcher ? "launcher" : document.activeElement?.tagName.toLowerCase() ?? "",
      split: split.getBoundingClientRect().width,
    };
  });
}

test("with the script: close and launcher open the panel again, the focus follows", async () => {
  const page = await open(1440);
  const marked = await page.evaluate(() => document.documentElement.hasAttribute("data-pk-side-panel"));
  assert.ok(marked, "the document is marked");
  let state = await panelState(page);
  assert.ok(state.panel && !state.launcher && state.edge, "open beside the view, edge shown");
  await page.locator(`${AUTO} [data-pk-side-close]`).click();
  state = await panelState(page);
  assert.equal(state.side, "closed");
  assert.ok(!state.panel && state.launcher && state.view, "closed: launcher instead of the panel");
  assert.equal(state.focus, "launcher");
  assert.equal(state.expanded, "false");
  const events: unknown[] = await page.evaluate(() => {
    const seen: unknown[] = [];
    (window as unknown as { seen: unknown[] }).seen = seen;
    document.addEventListener("pk:side-panel", (e) => seen.push((e as CustomEvent).detail));
    return seen;
  });
  assert.deepEqual(events, []);
  await page.locator(`${AUTO} .pk-side-launcher`).click();
  state = await panelState(page);
  assert.equal(state.side, "open");
  assert.ok(state.panel && !state.launcher, "open again");
  assert.equal(state.focus, "textarea", "with a mouse the composer field takes the focus");
  const detail = await page.evaluate(() => (window as unknown as { seen: { area: string; open: boolean }[] }).seen);
  assert.equal(detail.length, 1);
  assert.equal(detail[0]!.area, "analysis");
  assert.equal(detail[0]!.open, true);
  await page.context().close();
});

test("with the script: the keys set the width within the bounds, aria-valuenow follows", async () => {
  const page = await open(1440);
  const edge = page.locator(`${AUTO} .pk-side-resize`);
  await edge.focus();
  const start = await panelState(page);
  assert.equal(start.valuenow, start.width);
  await page.keyboard.press("ArrowLeft");
  let state = await panelState(page);
  assert.equal(state.width, start.width + 16);
  await page.keyboard.press("Shift+ArrowLeft");
  state = await panelState(page);
  assert.equal(state.width, start.width + 80);
  assert.equal(state.valuenow, state.width);
  await page.keyboard.press("ArrowRight");
  state = await panelState(page);
  assert.equal(state.width, start.width + 64);
  await page.keyboard.press("Home");
  state = await panelState(page);
  assert.equal(state.width, 288);
  await page.keyboard.press("End");
  state = await panelState(page);
  assert.equal(state.width, Math.min(896, Math.floor(state.split * 0.6)));
  await edge.dblclick();
  state = await panelState(page);
  assert.equal(state.width, start.width, "a double click gives the width of the stylesheet back");
  await page.context().close();
});

test("with the script: dragging the edge widens and narrows the panel", async () => {
  const page = await open(1440);
  await page.locator(AUTO).scrollIntoViewIfNeeded();
  const start = await panelState(page);
  const box = (await page.locator(`${AUTO} .pk-side-resize`).boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 60, y, { steps: 4 });
  await page.mouse.up();
  let state = await panelState(page);
  assert.equal(state.width, start.width + 60);
  await page.mouse.move(x - 60, y);
  await page.mouse.down();
  await page.mouse.move(x + 1000, y, { steps: 4 });
  await page.mouse.up();
  state = await panelState(page);
  assert.equal(state.width, 288, "never narrower than the lower bound");
  await page.context().close();
});

test("with the script: width and closed state are kept per area and come back", async () => {
  const page = await open(1440);
  await page.locator(`${AUTO} .pk-side-resize`).focus();
  await page.keyboard.press("Shift+ArrowLeft");
  const widened = await panelState(page);
  await page.locator(`${AUTO} [data-pk-side-close]`).click();
  const kept = await page.evaluate(() => JSON.parse(localStorage.getItem("pk.side-panel.analysis") ?? "null"));
  assert.deepEqual(kept, { closed: true, width: widened.width });
  const others = await page.evaluate(() => Object.keys(localStorage).filter((k) => k !== "pk.side-panel.analysis"));
  assert.deepEqual(others, [], "the examples without data-pk-area keep nothing");
  await page.reload({ waitUntil: "load" });
  await page.evaluate(settle);
  let state = await panelState(page);
  assert.equal(state.side, "closed", "closed after the reload");
  await page.locator(`${AUTO} .pk-side-launcher`).click();
  state = await panelState(page);
  assert.equal(state.width, widened.width, "the kept width after the reload");
  // A split the module renders later gets the kept state as soon as it appears.
  await page.evaluate(() => {
    const copy = document.querySelector('[data-pk-example="closed"] .pk-split')!.cloneNode(true) as HTMLElement;
    copy.setAttribute("data-pk-area", "analysis");
    copy.setAttribute("data-pk-side", "auto");
    copy.id = "late";
    for (const el of copy.querySelectorAll("[id]")) el.id = `late-${el.id}`;
    for (const el of copy.querySelectorAll("[aria-controls]")) el.setAttribute("aria-controls", `late-${el.getAttribute("aria-controls")}`);
    document.querySelector("#pk-main")!.append(copy);
  });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
  const late = await panelState(page, "#late");
  assert.equal(late.side, "auto", "the kept state is open now");
  assert.equal(late.width, widened.width, "the late split has the kept width");
  await page.context().close();
});

test("with the script at 390 px: the launcher opens the panel over the view, close returns", async () => {
  const page = await open(390, 844);
  let state = await panelState(page);
  assert.ok(state.view && !state.panel && state.launcher && !state.edge, "view, launcher, no edge");
  const row = await page.locator(AUTO).evaluate((split) => {
    const rect = (s: string) => split.querySelector(s)!.getBoundingClientRect();
    const view = rect(".pk-split-main");
    const launcher = rect(".pk-side-launcher");
    return { below: launcher.top >= view.bottom, end: Math.round(split.getBoundingClientRect().right - launcher.right), inside: launcher.bottom <= split.getBoundingClientRect().bottom + 0.5 };
  });
  assert.ok(row.below, "the launcher stands below the view, it does not cover it");
  assert.equal(row.end, 0, "at the end of the split");
  assert.ok(row.inside, "inside the split");
  await page.locator(`${AUTO} .pk-side-launcher`).click();
  state = await panelState(page);
  assert.ok(!state.view && state.panel, "the panel fills the split");
  assert.ok(Math.abs(state.width - state.split) <= 1);
  await page.locator(`${AUTO} [data-pk-side-close]`).click();
  state = await panelState(page);
  assert.ok(state.view && !state.panel && state.launcher, "the view is back");
  assert.equal(state.focus, "launcher");
  await page.context().close();
});

test("with the script: the composer grows with its text, Enter sends, Shift and Enter add a line", async () => {
  const page = await open(1440);
  const field = page.locator(`${AUTO} .pk-composer textarea`);
  const sent = await page.evaluate(() => {
    const seen: string[] = [];
    (window as unknown as { sent: string[] }).sent = seen;
    document.addEventListener("submit", (e) => {
      e.preventDefault();
      seen.push(((e.target as HTMLFormElement).querySelector("textarea") as HTMLTextAreaElement).value);
    });
    return seen;
  });
  assert.deepEqual(sent, []);
  const empty = (await field.boundingBox())!.height;
  await field.click();
  await page.keyboard.type("Erste Zeile");
  await page.keyboard.press("Shift+Enter");
  await page.keyboard.type("zweite Zeile");
  await page.keyboard.press("Shift+Enter");
  await page.keyboard.type("dritte Zeile");
  await page.keyboard.press("Shift+Enter");
  await page.keyboard.type("vierte Zeile");
  const grown = (await field.boundingBox())!.height;
  assert.ok(grown > empty, `the field grows: ${empty} -> ${grown}`);
  await page.keyboard.press("Enter");
  const values = await page.evaluate(() => (window as unknown as { sent: string[] }).sent);
  assert.deepEqual(values, ["Erste Zeile\nzweite Zeile\ndritte Zeile\nvierte Zeile"]);
  for (let i = 0; i < 30; i += 1) await page.keyboard.press("Shift+Enter");
  const capped = (await field.boundingBox())!.height;
  assert.ok(capped <= 18 * REM + 1, `at most 18rem: ${capped}`);
  // While an answer is written there is no send button: Enter sends nothing.
  const busy = page.locator('[data-pk-component="composer"] [data-pk-example="busy"] textarea');
  await busy.click();
  await page.keyboard.type("Noch eine Frage");
  await page.keyboard.press("Enter");
  const after = await page.evaluate(() => (window as unknown as { sent: string[] }).sent.length);
  assert.equal(after, 1);
  await page.context().close();
});
