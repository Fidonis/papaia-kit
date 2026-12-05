// The module panel in a browser console (contract/shell/shell.md section 12): the day group of an
// item and the fixed texts, by the same rules as papaia_kit.ui.shell.panel_period on the server.

import { PANEL_PERIODS, SHELL_TEXTS } from "./shell-data.ts";

export { PANEL_PERIODS, SHELL_TEXTS };

export type PanelPeriod = (typeof PANEL_PERIODS)[number];

const WEEK_DAYS = 7;
const DAY_MS = 86_400_000;

function calendarDay(moment: Date, timeZone: string): number {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" })
    .formatToParts(moment)
    .reduce<Record<string, string>>((acc, p) => ({ ...acc, [p.type]: p.value }), {});
  return Date.UTC(Number(parts["year"]), Number(parts["month"]) - 1, Number(parts["day"])) / DAY_MS;
}

/**
 * The day group of `moment` in the module panel: calendar days in `timeZone` (the person's zone
 * from prefs); `week` holds the 2 to 7 days before today, `older` everything before, and a moment
 * after `now` counts as today.
 */
export function panelPeriod(moment: Date, now: Date, timeZone: string): PanelPeriod {
  if (Number.isNaN(moment.getTime()) || Number.isNaN(now.getTime())) throw new RangeError("invalid date");
  const days = calendarDay(now, timeZone) - calendarDay(moment, timeZone);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days <= WEEK_DAYS) return "week";
  return "older";
}

/** The fixed label of a day group ("Heute", "Last 7 days", …). */
export function panelGroupLabel(period: PanelPeriod, lang: "de" | "en"): string {
  return SHELL_TEXTS[lang]![`panel_${period}`]!;
}

/** The accessible name of a row's actions button ("Weitere Aktionen für <label>"). */
export function panelRowActionsLabel(label: string, lang: "de" | "en"): string {
  return SHELL_TEXTS[lang]!["panel_row_actions"]!.replace("{label}", () => label);
}
