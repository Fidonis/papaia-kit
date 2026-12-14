// Browser test of pk-conform --design (contract/design-review.md) on the specimen and the
// composed reference pages, and of the whole-page images (npm run test:browser; needs the
// Chromium of the pinned playwright-core).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { chromium, type Browser } from "playwright-core";

import { KIT_VERSION } from "../src/index.ts";
import { collectDesign } from "../src/conform/collect.ts";
import { checkDesign } from "../src/conform/design.ts";
import { compareImages } from "../src/conform/imgdiff.ts";
import { decodePng } from "../src/conform/png.ts";
import { DESIGN_VIEWPORTS, PAGE_SHOT_VIEWPORTS, PAGE_SHOTS } from "../src/conform/refimg.ts";
import { capturePage, loadExpected, openPage, runDesign } from "../src/conform/run.ts";
import { PAGE_SHOT_MODULE } from "../tools/page-shots.ts";
import { renderComposed, renderSpecimen, startReferenceSite } from "../tools/reference-site.ts";

const KIT_DIR = fileURLToPath(new URL("../..", import.meta.url));
const expected = loadExpected(KIT_DIR, "light");
const PATH = "/_kit/page";

let browser: Browser;
const html: Record<string, Record<"de" | "en", string>> = {};

before(async () => {
  browser = await chromium.launch();
  for (const name of PAGE_SHOTS) {
    html[name] = {
      de: name === "specimen" ? renderSpecimen(KIT_DIR, PAGE_SHOT_MODULE, "de") : renderComposed(KIT_DIR, name, "de"),
      en: name === "specimen" ? renderSpecimen(KIT_DIR, PAGE_SHOT_MODULE, "en") : renderComposed(KIT_DIR, name, "en"),
    };
  }
});

after(async () => {
  await browser.close();
});

for (const name of PAGE_SHOTS) {
  for (const lang of ["de", "en"] as const) {
    test(`${name} (${lang}) passes the design checks in both themes, at 1440, 390 and 320 px`, async () => {
      const site = await startReferenceSite(KIT_DIR, html[name]![lang], KIT_VERSION, undefined, PATH);
      try {
        const report = await runDesign({
          browser,
          baseUrl: site.url,
          paths: [PATH],
          lang,
          themes: ["light", "dark"],
          axeVersion: expected.tools.axe_core,
          known: [],
        });
        const findings = report.pages.flatMap((p) => p.findings.map((f) => `${p.theme} ${p.viewport} ${f.check}: ${f.message}`));
        assert.deepEqual(findings, []);
        assert.deepEqual(
          report.pages.map((p) => `${p.theme}:${p.viewport}`),
          ["light:desktop", "light:phone", "light:reflow", "dark:desktop", "dark:phone", "dark:reflow"],
        );
        const blocking = [...new Set(report.a11y.blocking.map((v) => `${v.id} ${(v.targets ?? []).join(",")}`))];
        assert.deepEqual(blocking, []);
        assert.deepEqual(report.a11y.unlisted.filter((v) => v.impact === "critical" || v.impact === "serious"), []);
      } finally {
        await site.close();
      }
    });
  }
}

async function designFindings(transform: (h: string) => string): Promise<string[]> {
  const site = await startReferenceSite(KIT_DIR, html.list!.de, KIT_VERSION, transform, PATH);
  try {
    const context = await browser.newContext({ viewport: DESIGN_VIEWPORTS.desktop, reducedMotion: "reduce" });
    try {
      const page = await openPage(context, `${site.url}${PATH}`, "light");
      return checkDesign(await page.evaluate(collectDesign)).map((f) => f.check);
    } finally {
      await context.close();
    }
  } finally {
    await site.close();
  }
}

const inMain = (markup: string, css: string) => (h: string) =>
  h.replace("</head>", `<style>${css}</style></head>`).replace(/(<main id="pk-main"[^>]*>)/, `$1${markup}`);

const WIDE = "Dieser Absatz ist absichtlich ohne Begrenzung der Zeilenlänge gesetzt und läuft deshalb über die ganze Breite des Inhalts, weit über achtzig Zeichen hinaus.";

const seeded: [string, (h: string) => string, string][] = [
  ["an element at the browser default font", inMain('<p class="seed">Standardschrift</p>', "#pk-main .seed{font-family:initial}"), "font"],
  [
    "two touching buttons",
    inMain('<div class="seed"><button class="pk-btn">Eins</button><button class="pk-btn">Zwei</button></div>', "#pk-main .seed{display:flex}#pk-main .seed>.pk-btn{margin:0}"),
    "target-gap",
  ],
  [
    "a 13 px gap off the scale",
    inMain('<div class="seed"><p>Oben</p><p class="b">Unten</p></div>', "#pk-main .seed>p{margin:0}#pk-main .seed>p.b{margin-top:13px}"),
    "spacing-scale",
  ],
  [
    "a second primary button in the header",
    (h) => h.replace('<div class="pk-actions">', '<div class="pk-actions"><a class="pk-btn" data-pk-variant="primary" href="/second">Zweite</a>'),
    "primary-action",
  ],
  [
    "a description list with a wide label column in a narrow card",
    inMain(
      '<div class="seed"><dl class="pk-dl"><dt>Einstellungen</dt><dd>Anzahl: 1 · Wozu: Ihre Einstellungen. · Wie lange: Bis Sie sie ändern.</dd></dl></div>',
      "#pk-main .seed{width:270px}#pk-main .seed .pk-dl{container-type:normal;grid-template-columns:14rem minmax(0,1fr)}#pk-main .seed .pk-dl>dt{grid-column:1}#pk-main .seed .pk-dl>dd{grid-column:2}",
    ),
    "narrow-text",
  ],
  [
    "a console's own appearance switch that names the appearance already shown",
    inMain('<p><button type="button" class="pk-btn" data-pk-variant="secondary">Heller Modus</button></p>', ""),
    "appearance-label",
  ],
  [
    "an icon-only appearance switch whose accessible name names the appearance already shown",
    inMain('<p><button type="button" class="pk-btn" data-pk-variant="ghost" aria-label="Light mode">☀</button></p>', ""),
    "appearance-label",
  ],
  [
    "a permanent outline on a section without focus",
    inMain('<section class="seed"><h2>Module</h2><p>Flow und Data.</p></section>', "#pk-main .seed{outline:2px solid currentColor;outline-offset:4px}"),
    "outline",
  ],
];

test("the unchanged composed list page has no design finding", async () => {
  assert.deepEqual(await designFindings((h) => h), []);
});

test("numeric table cells (.pk-num) are aligned to the end, text cells to the start", async () => {
  for (const name of ["specimen", "list"] as const) {
    for (const lang of ["de", "en"] as const) {
      const site = await startReferenceSite(KIT_DIR, html[name]![lang], KIT_VERSION, undefined, PATH);
      try {
        const context = await browser.newContext({ viewport: DESIGN_VIEWPORTS.desktop, reducedMotion: "reduce" });
        try {
          const page = await openPage(context, `${site.url}${PATH}`, "light");
          const cells = await page.evaluate(() =>
            [...document.querySelectorAll(".pk-table th, .pk-table td")].map((el) => ({
              numeric: el.classList.contains("pk-num"),
              align: getComputedStyle(el).textAlign,
            })),
          );
          const numeric = cells.filter((c) => c.numeric);
          assert.ok(numeric.length >= 2, `${name} (${lang}): no numeric column found`);
          assert.deepEqual([...new Set(numeric.map((c) => c.align))], ["end"], `${name} (${lang})`);
          assert.deepEqual([...new Set(cells.filter((c) => !c.numeric).map((c) => c.align))], ["start"], `${name} (${lang})`);
        } finally {
          await context.close();
        }
      } finally {
        await site.close();
      }
    }
  }
});

test("a long paragraph in the content area takes the full width without a finding", async () => {
  const site = await startReferenceSite(KIT_DIR, html.list!.de, KIT_VERSION, inMain(`<p class="seed">${WIDE}</p>`, ""), PATH);
  try {
    const context = await browser.newContext({ viewport: DESIGN_VIEWPORTS.desktop, reducedMotion: "reduce" });
    try {
      const page = await openPage(context, `${site.url}${PATH}`, "light");
      const widths = await page.evaluate(() => {
        const p = document.querySelector<HTMLElement>("#pk-main .seed")!;
        const main = document.querySelector<HTMLElement>("#pk-main")!;
        const pad = parseFloat(getComputedStyle(main).paddingLeft) + parseFloat(getComputedStyle(main).paddingRight);
        return { maxWidth: getComputedStyle(p).maxWidth, paragraph: p.getBoundingClientRect().width, content: main.clientWidth - pad };
      });
      assert.equal(widths.maxWidth, "none");
      assert.ok(Math.abs(widths.paragraph - widths.content) < 1, JSON.stringify(widths));
      assert.deepEqual(checkDesign(await page.evaluate(collectDesign)).map((f) => f.check), []);
    } finally {
      await context.close();
    }
  } finally {
    await site.close();
  }
});

test("a button scrolled out of sight in an area that scrolls is not measured", async () => {
  // Without clipping, the hidden button's box would lie on the button below the area.
  const found = await designFindings(
    inMain(
      '<div class="seed"><div class="area"><div class="spacer"></div><button class="pk-btn">Verdeckt</button></div><button class="pk-btn">Darunter</button></div>',
      "#pk-main .seed{display:flex;flex-direction:column;gap:0}#pk-main .seed .area{height:60px;overflow:auto}#pk-main .seed .spacer{height:68px}#pk-main .seed .pk-btn{margin:0}",
    ),
  );
  assert.ok(!found.includes("target-gap"), JSON.stringify(found));
});

for (const [name, transform, check] of seeded) {
  test(`seeded deviation fails the design checks: ${name}`, async () => {
    const found = await designFindings(transform);
    assert.ok(found.includes(check), `${check} not in ${JSON.stringify(found)}`);
  });
}

test("unchanged specimen and composed pages photographed twice differ by at most 0.5 %", async () => {
  for (const name of PAGE_SHOTS) {
    const site = await startReferenceSite(KIT_DIR, html[name]!.de, KIT_VERSION, undefined, PATH);
    try {
      for (const [viewport, size] of Object.entries(PAGE_SHOT_VIEWPORTS)) {
        for (const theme of ["light", "dark"] as const) {
          const context = await browser.newContext({ viewport: size, colorScheme: theme, locale: "de", reducedMotion: "reduce" });
          try {
            const first = decodePng(await capturePage(await openPage(context, `${site.url}${PATH}`, theme)));
            const second = decodePng(await capturePage(await openPage(context, `${site.url}${PATH}`, theme)));
            const result = compareImages(second, first);
            assert.ok(result.ok && result.ratio <= 0.005, `${name} ${viewport} ${theme}: ${result.ratio}`);
            assert.equal(first.width, size.width, `${name} ${viewport}: no horizontal overflow in the image`);
          } finally {
            await context.close();
          }
        }
      }
    } finally {
      await site.close();
    }
  }
});
