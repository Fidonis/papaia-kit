// Server code that follows the static rules: the suite reports nothing here.
import { readFile } from "node:fs/promises";
import { exchangeScope } from "@papaia/kit";

const NOTE_COUNT = "SELECT count(*) FROM notes WHERE owner = $1";
const SERVICE = "notes";
type Evaluator = { eval: (text: string) => number };
// A comment may name a model such as gpt-4o when it explains a setting.

export async function handle(audience: string, settings: Evaluator): Promise<string> {
  const config = await readFile("/etc/papaia/module.json", "utf-8");
  const scope = exchangeScope(audience);
  const parts = await import("./parts.js");
  const label = [SERVICE, audience].join("-") + `/${SERVICE}-${audience}`;
  return `${scope} ${NOTE_COUNT.length} ${settings.eval(config)} ${String(parts)} ${label}`;
}

/*
 * A block comment may mention eval(x) and gpt-4o
 * across several lines.
 */
const QUOTES = /["'`]/g;
const PATH = "a//b";
const BANNER = `
  Notes service, see ${PATH}
`;

export function describe(text: string): string {
  return text.replace(QUOTES, "") + " (eval( is only text) " + BANNER;
}
