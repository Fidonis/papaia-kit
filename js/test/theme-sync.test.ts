// theme-sync.js in a small stand-in for the browser: switching without reload,
// fallback to the plain form post, and the pk_ui cookie across hosts.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const SOURCE = readFileSync(new URL("../../ui/theme-sync.js", import.meta.url), "utf-8");
const FORM = 'form[action="/_kit/appearance"]';

type Listener = (event: FakeEvent) => void;

interface FakeEvent {
  type: string;
  target?: unknown;
  submitter?: unknown;
  detail?: unknown;
  defaultPrevented?: boolean;
  preventDefault?: () => void;
}

class Node {
  attrs = new Map<string, string>();
  getAttribute(name: string): string | null {
    return this.attrs.get(name) ?? null;
  }
  setAttribute(name: string, value: string): void {
    this.attrs.set(name, String(value));
  }
  removeAttribute(name: string): void {
    this.attrs.delete(name);
  }
}

class Button extends Node {
  name = "appearance";
  label = { textContent: "" };
  icon = new Node();
  get value(): string {
    return this.getAttribute("value") ?? "";
  }
  querySelector(selector: string): unknown {
    if (selector === ".pk-label") return this.label;
    if (selector === "use") return this.icon;
    return null;
  }
}

class Form extends Node {
  button = new Button();
  csrf = { name: "pk_csrf", value: "csrf-1" };
  submitted: unknown[] = [];
  constructor() {
    super();
    this.setAttribute("action", "/_kit/appearance");
  }
  matches(selector: string): boolean {
    return selector === FORM;
  }
  querySelector(selector: string): unknown {
    return selector === 'button[name="appearance"]' ? this.button : null;
  }
  querySelectorAll(selector: string): unknown[] {
    return selector === 'input[type="hidden"]' ? [this.csrf] : [];
  }
  requestSubmit(submitter: unknown): void {
    this.submitted.push(submitter);
  }
}

interface FetchCall {
  url: string;
  init: { method: string; body: URLSearchParams; credentials: string; redirect: string };
}

function browser(options: { lang: string; theme: string | null; cookie?: string; systemDark?: boolean }) {
  const root = new Node();
  root.setAttribute("lang", options.lang);
  if (options.theme) root.setAttribute("data-theme", options.theme);
  const form = new Form();
  const dark = options.theme === "dark";
  form.button.setAttribute("value", dark ? "light" : "dark");
  form.button.label.textContent = "server text";
  form.button.icon.setAttribute("href", `/_kit/0.1.0/icons/sprite.svg#pk-icon-${dark ? "sun" : "moon"}`);
  const listeners = new Map<string, Listener[]>();
  const windowListeners = new Map<string, Listener[]>();
  const events: FakeEvent[] = [];
  const calls: FetchCall[] = [];
  let answer: () => Promise<unknown> = () => Promise.resolve({ ok: false, type: "opaqueredirect", status: 0 });
  const document = {
    documentElement: root,
    readyState: "complete",
    visibilityState: "visible",
    cookie: options.cookie ?? "",
    addEventListener(type: string, fn: Listener) {
      listeners.set(type, [...(listeners.get(type) ?? []), fn]);
    },
    querySelectorAll(selector: string) {
      return selector === FORM ? [form] : [];
    },
  };
  const window = {
    document,
    addEventListener(type: string, fn: Listener) {
      windowListeners.set(type, [...(windowListeners.get(type) ?? []), fn]);
    },
    dispatchEvent(event: FakeEvent) {
      events.push(event);
      return true;
    },
    CustomEvent: class {
      type: string;
      detail: unknown;
      constructor(type: string, init: { detail: unknown }) {
        this.type = type;
        this.detail = init.detail;
      }
    },
    URLSearchParams,
    ...(options.systemDark === undefined
      ? {}
      : {
          matchMedia(query: string) {
            return { matches: query === "(prefers-color-scheme: dark)" && options.systemDark === true };
          },
        }),
    fetch(url: string, init: FetchCall["init"]) {
      calls.push({ url, init });
      return answer();
    },
  } as Record<string, unknown>;
  window.window = window;
  runInNewContext(SOURCE, window);
  return {
    root,
    form,
    events,
    calls,
    document,
    window,
    answer(fn: () => Promise<unknown>) {
      answer = fn;
    },
    submit(submitter: unknown = form.button): FakeEvent {
      const event: FakeEvent = { type: "submit", target: form, submitter, defaultPrevented: false };
      event.preventDefault = () => {
        event.defaultPrevented = true;
      };
      for (const fn of listeners.get("submit") ?? []) fn(event);
      return event;
    },
    fire(type: string) {
      for (const fn of [...(listeners.get(type) ?? []), ...(windowListeners.get(type) ?? [])]) fn({ type });
    },
  };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

function texts(lang: string): Record<string, string> {
  const raw = readFileSync(new URL(`../../contract/messages/shell.${lang}.yaml`, import.meta.url), "utf-8");
  const out: Record<string, string> = {};
  for (const key of ["appearance_dark", "appearance_light"]) {
    const match = new RegExp(`^\\s+${key}: (.+)$`, "m").exec(raw);
    assert.ok(match, key);
    out[key] = match[1]!.trim();
  }
  return out;
}

test("switching to dark changes data-theme and the button at once, then posts the form", async () => {
  const b = browser({ lang: "de", theme: "light" });
  const event = b.submit();
  assert.equal(event.defaultPrevented, true);
  assert.equal(b.root.getAttribute("data-theme"), "dark");
  assert.equal(b.form.button.value, "light");
  assert.equal(b.form.button.label.textContent, texts("de")["appearance_light"]);
  assert.equal(b.form.button.icon.getAttribute("href"), "/_kit/0.1.0/icons/sprite.svg#pk-icon-sun");
  assert.equal(b.calls.length, 1);
  const call = b.calls[0]!;
  assert.equal(call.url, "/_kit/appearance");
  assert.equal(call.init.method, "POST");
  assert.equal(call.init.credentials, "same-origin");
  assert.equal(call.init.redirect, "manual");
  assert.equal(call.init.body.toString(), "pk_csrf=csrf-1&appearance=dark");
  await settle();
  assert.equal(b.root.getAttribute("data-theme"), "dark");
  assert.equal(b.form.submitted.length, 0);
});

test("switching to light in English uses the English label", () => {
  const b = browser({ lang: "en", theme: "dark" });
  b.submit();
  assert.equal(b.root.getAttribute("data-theme"), "light");
  assert.equal(b.form.button.value, "dark");
  assert.equal(b.form.button.label.textContent, texts("en")["appearance_dark"]);
  assert.equal(b.form.button.icon.getAttribute("href"), "/_kit/0.1.0/icons/sprite.svg#pk-icon-moon");
});

test("a rejected write restores the old state and falls back to the plain form post", async () => {
  const b = browser({ lang: "de", theme: null });
  b.answer(() => Promise.resolve({ ok: false, type: "basic", status: 403 }));
  b.submit();
  assert.equal(b.root.getAttribute("data-theme"), "dark");
  await settle();
  assert.equal(b.root.getAttribute("data-theme"), null);
  assert.equal(b.form.button.value, "dark");
  assert.equal(b.form.button.label.textContent, texts("de")["appearance_dark"]);
  assert.deepEqual(b.form.submitted, [b.form.button]);
  // The native post that follows is not intercepted again.
  const again = b.submit();
  assert.equal(again.defaultPrevented, false);
  assert.equal(b.calls.length, 1);
});

test("a network failure falls back to the plain form post", async () => {
  const b = browser({ lang: "de", theme: "light" });
  b.answer(() => Promise.reject(new Error("offline")));
  b.submit();
  await settle();
  assert.equal(b.root.getAttribute("data-theme"), "light");
  assert.equal(b.form.submitted.length, 1);
});

test("an unexpected button value is left to the browser", () => {
  const b = browser({ lang: "de", theme: "light" });
  b.form.button.setAttribute("value", "purple");
  const event = b.submit();
  assert.equal(event.defaultPrevented, false);
  assert.equal(b.calls.length, 0);
  assert.equal(b.root.getAttribute("data-theme"), "light");
});

test("a changed pk_ui cookie from another host applies the appearance when the tab shows again", () => {
  const b = browser({ lang: "de", theme: "light", cookie: "pk_sidebar=pinned; pk_ui=light.de.e1" });
  b.document.cookie = "pk_sidebar=pinned; pk_ui=dark.de.e2";
  b.fire("visibilitychange");
  assert.equal(b.root.getAttribute("data-theme"), "dark");
  assert.equal(b.form.button.value, "light");
  const changed = b.events.filter((e) => e.type === "pk:preferences");
  assert.equal(changed.length, 1);
  assert.deepEqual({ ...(changed[0]!.detail as object) }, { appearance: "dark", locale: "de" });
  // The same etag again changes nothing.
  b.fire("focus");
  assert.equal(b.events.filter((e) => e.type === "pk:preferences").length, 1);
});

test("system removes data-theme", () => {
  const b = browser({ lang: "en", theme: "dark", cookie: "pk_ui=dark.en.e1" });
  b.document.cookie = "pk_ui=system.en.e2";
  b.fire("pageshow");
  assert.equal(b.root.getAttribute("data-theme"), null);
  assert.equal(b.form.button.value, "dark");
});

test("system while the system setting is dark: the switch offers the light mode", () => {
  const b = browser({ lang: "de", theme: "light", cookie: "pk_ui=light.de.e1", systemDark: true });
  b.document.cookie = "pk_ui=system.de.e2";
  b.fire("visibilitychange");
  assert.equal(b.root.getAttribute("data-theme"), null);
  assert.equal(b.form.button.value, "light");
  assert.equal(b.form.button.label.textContent, texts("de")["appearance_light"]);
  assert.equal(b.form.button.icon.getAttribute("href"), "/_kit/0.1.0/icons/sprite.svg#pk-icon-sun");
});

test("system while the system setting is light: the switch offers the dark mode", () => {
  const b = browser({ lang: "en", theme: "dark", cookie: "pk_ui=dark.en.e1", systemDark: false });
  b.document.cookie = "pk_ui=system.en.e2";
  b.fire("pageshow");
  assert.equal(b.form.button.value, "dark");
  assert.equal(b.form.button.label.textContent, texts("en")["appearance_dark"]);
});

test("a rejected write while following a dark system setting restores the light offer", async () => {
  const b = browser({ lang: "de", theme: null, systemDark: true });
  b.form.button.setAttribute("value", "light");
  b.answer(() => Promise.resolve({ ok: false, type: "basic", status: 403 }));
  b.submit();
  assert.equal(b.root.getAttribute("data-theme"), "light");
  await settle();
  assert.equal(b.root.getAttribute("data-theme"), null);
  assert.equal(b.form.button.value, "light");
  assert.equal(b.form.button.label.textContent, texts("de")["appearance_light"]);
});

test("a malformed pk_ui cookie is ignored", () => {
  for (const cookie of ["pk_ui=purple.de.e2", "pk_ui=dark.fr.e2", "pk_ui=dark.de.", "pk_ui=dark.de.e 2", "pk_ui=dark.de.\"e2\"","pk_ui=dark"]) {
    const b = browser({ lang: "de", theme: "light", cookie: "pk_ui=light.de.e1" });
    b.document.cookie = cookie;
    b.fire("visibilitychange");
    assert.equal(b.root.getAttribute("data-theme"), "light", cookie);
    assert.equal(b.events.length, 0, cookie);
  }
});

test("pkTheme.apply switches without a write and rejects unknown values", () => {
  const b = browser({ lang: "de", theme: "light" });
  const api = b.window.pkTheme as { apply(value: string): void; current(): string };
  api.apply("dark");
  assert.equal(api.current(), "dark");
  assert.equal(b.calls.length, 0);
  assert.throws(() => api.apply("purple"));
  assert.equal(api.current(), "dark");
});

test("the script has no inline evaluation and no stored state", () => {
  for (const banned of ["eval(", "new Function", "localStorage", "sessionStorage", "innerHTML", "document.write"]) {
    assert.ok(!SOURCE.includes(banned), banned);
  }
});
