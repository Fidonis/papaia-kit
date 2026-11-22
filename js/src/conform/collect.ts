// Functions that run inside the page (page.evaluate). Each is self-contained: Playwright
// sends its source text to the browser, so nothing from module scope is visible there.
import type { LandmarkSnapshot } from "./landmarks.ts";

export interface StyleRequest {
  selectors: Record<string, string>;
  props: readonly string[];
}

/** Computed styles of the named elements; null for a selector without match. */
export function collectStyles(req: StyleRequest): Record<string, Record<string, string> | null> {
  const out: Record<string, Record<string, string> | null> = {};
  for (const [name, selector] of Object.entries(req.selectors)) {
    const el = document.querySelector(selector);
    if (!el) {
      out[name] = null;
      continue;
    }
    const style = getComputedStyle(el);
    out[name] = Object.fromEntries(req.props.map((p) => [p, style.getPropertyValue(p)]));
  }
  for (const el of document.querySelectorAll("[data-pk-specimen]")) {
    const name = el.getAttribute("data-pk-specimen") ?? "";
    if (!(name in out)) out[name] = {};
  }
  return out;
}

/** Wait until every running transition and finite animation of the document has ended
 * (an endless one, such as a turning loading symbol, never ends and is not waited for). */
export async function settle(): Promise<void> {
  await document.fonts.ready;
  const finite = document.getAnimations().filter((a) => a.effect?.getTiming().iterations !== Infinity);
  await Promise.all(finite.map((a) => a.finished.catch(() => undefined)));
}

/** Computed values of custom properties on :root. */
export function collectTokens(names: string[]): Record<string, string> {
  const style = getComputedStyle(document.documentElement);
  return Object.fromEntries(names.map((n) => [n, style.getPropertyValue(n)]));
}

/** Structure of the page for the landmark checks. */
export function collectLandmarks(): LandmarkSnapshot {
  const visible = (el: Element): boolean => {
    const s = getComputedStyle(el);
    return s.display !== "none" && s.visibility !== "hidden" && !el.closest("[hidden], dialog:not([open])");
  };
  const focusable = [
    ...document.querySelectorAll<HTMLElement>(
      'a[href], button, input, select, textarea, summary, [tabindex]:not([tabindex="-1"])',
    ),
  ].filter((el) => !(el as HTMLButtonElement).disabled && el.tabIndex >= 0);
  const first = focusable[0];
  const nameOf = (el: Element): string => {
    const label = el.getAttribute("aria-label");
    if (label) return label;
    const ids = (el.getAttribute("aria-labelledby") ?? "").split(/\s+/).filter(Boolean);
    return ids.map((id) => document.getElementById(id)?.textContent ?? "").join(" ").trim();
  };
  const rect = (selector: string): DOMRect | null => document.querySelector(selector)?.getBoundingClientRect() ?? null;
  const sidebar = rect(".pk-sidebar");
  const wide = window.innerWidth >= 1024;
  const zoneLeft: Record<string, number> = {};
  for (const zone of ["brand", "switcher", "footer"]) {
    const r = rect(`[data-pk-zone="${zone}"]`);
    if (r) zoneLeft[zone] = r.left;
  }
  return {
    lang: document.documentElement.lang,
    title: document.title,
    kitMeta: document.querySelector('meta[name="papaia-kit"]')?.getAttribute("content") ?? null,
    firstFocusable: first
      ? { tag: first.tagName.toLowerCase(), className: first.className, href: first.getAttribute("href") }
      : null,
    mains: document.querySelectorAll('main, [role="main"]').length,
    navs: [...document.querySelectorAll('nav, [role="navigation"]')].map((n) => ({ name: nameOf(n) })),
    headings: [...document.querySelectorAll("h1, h2, h3, h4, h5, h6")]
      .filter(visible)
      .map((h) => Number(h.tagName.slice(1))),
    zones: [...document.querySelectorAll("[data-pk-zone]")].map((z) => z.getAttribute("data-pk-zone") ?? ""),
    sidebarWidth: wide && sidebar ? sidebar.width : null,
    zoneLeft: wide ? zoneLeft : {},
    primaryInHeader: document.querySelectorAll('[data-pk-zone="page-header"] [data-pk-variant="primary"]').length,
  };
}

/** Width of the document against the viewport (reflow, 1.4.10). */
export function collectReflow(): { scrollWidth: number; innerWidth: number } {
  return { scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth };
}
