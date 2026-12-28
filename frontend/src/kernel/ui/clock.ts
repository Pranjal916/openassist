/* The one time-of-day formatter: `clock` in the locale's own hour cycle, `clock24` forced to
 * 24-hour. A surface needing another shape names it, not redefines. The owner's day is here too:
 * `midnight` where it starts, `sinceMidnight` for a read's window and `dayGap` for a row's age. */
const HM = { hour: "2-digit", minute: "2-digit" } as const;
export const DAY_MS = 86_400_000;

export const clock = (ms: number): string => new Date(ms).toLocaleTimeString(undefined, HM);

export const clock24 = (ms: number): string =>
  new Date(ms).toLocaleTimeString(undefined, { ...HM, hour12: false });

/** Local midnight, where the owner's day starts. */
export const midnight = (now: number = Date.now()): number => new Date(now).setHours(0, 0, 0, 0);

/** The days since local midnight, spelled for `/ledger?days=`: a decimal, and never zero, because 0 reads as the month (the first 43 ms after midnight would otherwise
 *  round to "0.000000" and the month would draw as today). */
export const sinceMidnight = (now: number): string => Math.max((now - midnight(now)) / DAY_MS, 1e-6).toFixed(6);

/** Calendar days from `at` to `now`: 0 today, 1 yesterday. Midnight to midnight and rounded, because a day the clocks move is 23 or 25 hours long. */
export const dayGap = (now: number, at: number): number => Math.round((midnight(now) - midnight(at)) / DAY_MS);

/** A clock for today, a date for anything older. NOT `ago()`: directly under a heading that already says which day this is, the time of day is what a row wants,
 *  and from a row inside `earlier` the date. */
export function clockOrDate(ms: number | null | undefined): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleString(undefined, ms >= midnight()
    ? HM
    : { month: "short", day: "numeric" });
}

/** The time of day with seconds, in the locale's own hour cycle. */
export const clockHMS = (ms: number): string => new Date(ms).toLocaleTimeString(undefined, { ...HM, second: "2-digit" });

/** The clock with seconds, today; with the date before it, any day since. */
export function clockSeconds(ms: number): string {
  return ms >= midnight() ? clockHMS(ms)
    : `${new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" })} ${clockHMS(ms)}`;
}
