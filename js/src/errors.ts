// Error envelope error.v1 and the three-part message of pattern 8 for browser consoles.
//
// The same rules as papaia_kit.errors (the Python package is the reference; the shared
// vectors in contract/vectors/errors.json hold both to one result). A received envelope
// is checked with parseEnvelope, and only displayTextFor shows it to a person: title,
// message and hint of the envelope are discarded and the texts are rebuilt from code and
// class. Catalogue and rule values come from the generated errors-data.ts.
//
// The forbidden patterns of contract/forbidden-patterns.yaml are written for Python; the
// build accepts only patterns that read the same as ECMA-262 regular expressions, but
// "\w" and "\b" stay ASCII here, so a check of non-ASCII text can differ from the server.

import { ERROR_DATA as D } from "./errors-data.ts";

export type Lang = "de" | "en";

export interface ErrorEnvelope {
  type: string;
  title: string;
  status: number;
  code: string;
  errorClass: string;
  message: string;
  hint: string;
  correlationId: string;
  retryable: boolean;
  retryAfter: number | null;
  contractCode: string | null;
}

/** Message for a person: part 1 (what happened and its consequence), part 2, part 3. */
export interface DisplayText {
  code: string;
  what: string;
  consequence: string | null;
  todo: string;
  reference: string;
  part1: string;
  parts: [string, string, string];
}

export interface DisplayOptions {
  lang?: Lang;
  params?: Record<string, unknown>;
  withCode?: boolean;
}

/** A received envelope breaks error.v1 or the rules beyond the schema. */
export class EnvelopeError extends Error {
  override name = "EnvelopeError";
}

const CODE_RE = new RegExp(`^(?:${D.codePattern})$`, "u");
const CORRELATION_RE = new RegExp(`^(?:${D.correlation.valid})$`, "u");
const TOKEN_RE = new RegExp(D.correlation.tokenShape, "u");
const CONTRACT_RE = new RegExp(`^(?:${D.envelope.contractCode})$`, "u");
const PLACEHOLDER_RE = /\{([a-z]+)\}/gu;
// Control, format, private-use and surrogate characters, line and paragraph separators.
const HIDDEN_RE = /[\p{Cc}\p{Cf}\p{Co}\p{Cs}\p{Zl}\p{Zp}]/u;
const SHAPES: Record<string, RegExp> = Object.fromEntries(
  Object.entries(D.placeholders).map(([key, shape]) => [key, new RegExp(`^(?:${shape})$`, "u")]),
);
const FORBIDDEN = D.forbidden.map((p) => ({
  id: p.id,
  kinds: p.kinds,
  regex: new RegExp(p.regex, p.ignoreCase ? "giu" : "gu"),
}));

/** The error classes shared by every module, with their statuses and retry behaviour. */
export const ERROR_CLASSES: Readonly<Record<string, { statuses: readonly number[]; retryable: boolean }>> =
  D.classes;

/** True for a string of the form <MODULE>-<AREA>-<NR> with a known module prefix. */
export function isWellFormedCode(code: unknown): code is string {
  return typeof code === "string" && code.length <= D.codeMaxLength && CODE_RE.test(code);
}

/** True for a correlation id by the kit's one rule (letters, digits, hyphens; no token shape). */
export function isValidCorrelationId(value: unknown): value is string {
  return typeof value === "string" && CORRELATION_RE.test(value) && !TOKEN_RE.test(value);
}

/** True when text holds a character that can hide or reorder what is shown. */
export function hasHiddenCharacters(text: string): boolean {
  return HIDDEN_RE.test(text);
}

/** Every forbidden pattern found in text shown as kind (message, text, button). */
export function findForbiddenPatterns(text: string, kind = "message"): { pattern: string; match: string }[] {
  if (!["message", "text", "button"].includes(kind)) throw new RangeError(`unknown kind ${kind}`);
  const hits: { pattern: string; match: string }[] = [];
  for (const p of FORBIDDEN) {
    if (!p.kinds.includes(kind)) continue;
    for (const m of text.matchAll(p.regex)) hits.push({ pattern: p.id, match: m[0] });
  }
  return hits;
}

function resolveCode(code: unknown): [shown: string, textCode: string, cls: string] {
  if (!isWellFormedCode(code)) return [D.genericCode, D.genericCode, "internal_error"];
  const target = D.aliases[code] ?? code;
  const cls = D.codes[target];
  if (cls !== undefined) return [code, target, cls];
  return [code, D.genericCode, "internal_error"];
}

/** True for a code listed in errors.yaml or one of its aliases. */
export function isKnownCode(code: unknown): boolean {
  return typeof code === "string" && (code in D.codes || code in D.aliases);
}

/** Class of a module code; unknown or malformed codes get internal_error. */
export function classForCode(code: unknown): string {
  return resolveCode(code)[2];
}

function checkLang(lang: unknown): Lang {
  if (lang !== "de" && lang !== "en") throw new RangeError(`unsupported language ${String(lang)}`);
  return lang;
}

function validValue(key: string, value: unknown): value is string {
  const shape = SHAPES[key];
  return (
    shape !== undefined &&
    typeof value === "string" &&
    shape.test(value) &&
    !hasHiddenCharacters(value) &&
    findForbiddenPatterns(value).length === 0
  );
}

function values(lang: Lang, shown: string, params: Record<string, unknown> | undefined): Record<string, string> {
  const module = shown.split("-", 1)[0]!;
  const out: Record<string, string> = {
    contact: D.contactDefault[lang]!,
    role: D.reviewRoles[lang]![module] ?? D.roleDefault[lang]!,
  };
  for (const [key, value] of Object.entries(params ?? {})) {
    if (validValue(key, value)) out[key] = value;
  }
  return out;
}

function placeholders(text: string): string[] {
  return [...text.matchAll(PLACEHOLDER_RE)].map((m) => m[1]!);
}

// One pass over the template: inserted values are never expanded again.
function fill(text: string, vals: Record<string, string>): string {
  return text.replace(PLACEHOLDER_RE, (_, name: string) => vals[name]!);
}

function consequenceText(lang: Lang, key: string, vals: Record<string, string>): string | null {
  const sentences = D.consequences[lang]!;
  for (const candidate of [key, key + D.unnamedSuffix]) {
    const sentence = sentences[candidate];
    if (sentence !== undefined && placeholders(sentence).every((name) => name in vals)) return fill(sentence, vals);
  }
  return null;
}

function render(shown: string, textCode: string, correlationId: string, options: DisplayOptions): DisplayText {
  const lang = checkLang(options.lang ?? "de");
  const vals = values(lang, shown, options.params);
  const entry = D.texts[lang]![textCode]!;
  const consequence = entry.consequence === undefined ? null : consequenceText(lang, entry.consequence, vals);
  let reference = `${D.referenceLabel[lang]!}: ${correlationId}`;
  if (options.withCode) reference = `${shown} · ${reference}`;
  const what = fill(entry.what, vals);
  const todo = fill(entry.todo, vals);
  const part1 = consequence === null ? what : `${what} ${consequence}`;
  return { code: shown, what, consequence, todo, reference, part1, parts: [part1, todo, reference] };
}

/**
 * Three-part message for a module code, e.g. for a failure the browser saw itself.
 * correlationId must be valid (the id the browser sent in X-Papaia-Correlation-Id).
 * Bad or unknown params are dropped; only an unsupported language throws.
 */
export function displayText(code: unknown, correlationId: string, options: DisplayOptions = {}): DisplayText {
  if (!isValidCorrelationId(correlationId)) throw new RangeError("correlation id is malformed");
  const [shown, textCode] = resolveCode(code);
  return render(shown, textCode, correlationId, options);
}

/**
 * The only way to show a received error: texts rebuilt from code and class. A known
 * code gets its own texts; a well-formed unknown code those of the kit code of its class.
 */
export function displayTextFor(envelope: ErrorEnvelope, options: DisplayOptions = {}): DisplayText {
  const [shown, resolved] = resolveCode(envelope.code);
  const textCode = isKnownCode(envelope.code) ? resolved : D.classCodes[envelope.errorClass]!;
  return render(shown, textCode, envelope.correlationId, options);
}

function text(body: Record<string, unknown>, key: string): string {
  const value = body[key];
  const limit = D.envelope.limits[key]!;
  if (typeof value !== "string" || value.length === 0 || [...value].length > limit) {
    throw new EnvelopeError(`${key} must be a non-empty text of at most ${limit} characters`);
  }
  if (hasHiddenCharacters(value)) throw new EnvelopeError(`${key} contains a control or format character`);
  if (findForbiddenPatterns(value).length > 0) throw new EnvelopeError(`${key} contains a forbidden pattern`);
  return value;
}

function isInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value);
}

/**
 * Check a received envelope strictly: the rules of error.v1.schema.json plus what a schema
 * cannot express. Even so, show a person only displayTextFor(envelope).
 */
export function parseEnvelope(body: unknown): ErrorEnvelope {
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new EnvelopeError("error envelope must be a JSON object");
  }
  const b = body as Record<string, unknown>;
  const keys = Object.keys(b);
  const missing = D.envelope.required.filter((k) => !keys.includes(k)).sort();
  if (missing.length > 0) throw new EnvelopeError(`error envelope misses ${missing.join(", ")}`);
  const allowed = [...D.envelope.required, ...D.envelope.optional];
  const unknown = keys.filter((k) => !allowed.includes(k)).sort();
  if (unknown.length > 0) throw new EnvelopeError(`error envelope has unknown fields ${unknown.join(", ")}`);
  const cls = b["class"];
  if (typeof cls !== "string" || !(cls in D.classes)) throw new EnvelopeError("unknown error class");
  const spec = D.classes[cls]!;
  if (b["type"] !== D.typeBase + cls) throw new EnvelopeError("type does not match class");
  const status = b["status"];
  if (!isInteger(status) || !spec.statuses.includes(status)) throw new EnvelopeError(`status is not allowed for ${cls}`);
  if (b["retryable"] !== spec.retryable) throw new EnvelopeError(`retryable must be ${spec.retryable} for ${cls}`);
  const code = b["code"];
  if (!isWellFormedCode(code)) throw new EnvelopeError("code is malformed");
  if (isKnownCode(code) && classForCode(code) !== cls) throw new EnvelopeError("class does not match code");
  const cid = b["correlation_id"];
  if (!isValidCorrelationId(cid)) throw new EnvelopeError("correlation_id is malformed");
  const title = text(b, "title");
  const message = text(b, "message");
  const hint = text(b, "hint");
  const retryAfter = b["retry_after"] ?? null;
  if (retryAfter === null) {
    if (cls === "rate_limited") throw new EnvelopeError("rate_limited needs retry_after");
  } else if (!spec.retryable) {
    throw new EnvelopeError(`${cls} is final and takes no retry_after`);
  } else if (!isInteger(retryAfter) || retryAfter < 1 || retryAfter > D.envelope.maxRetryAfter) {
    throw new EnvelopeError(`retry_after must be an integer from 1 to ${D.envelope.maxRetryAfter}`);
  }
  const contractCode = b["contract_code"] ?? null;
  if (contractCode !== null && (typeof contractCode !== "string" || !CONTRACT_RE.test(contractCode))) {
    throw new EnvelopeError("contract_code is malformed");
  }
  return {
    type: D.typeBase + cls,
    title,
    status,
    code,
    errorClass: cls,
    message,
    hint,
    correlationId: cid,
    retryable: spec.retryable,
    retryAfter: retryAfter as number | null,
    contractCode: contractCode as string | null,
  };
}
