/* Formatting. `23244s` is technically the answer and nobody reading a dashboard converts it,
 * where "6h 27m" reads as "since breakfast". */
import { NOT_PRICED } from "./price";

export function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return Math.abs(value) < 1 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}

/** The one cost rule, by the server's price state (`core/cost/pricestate.py`): "local" when the work stayed on this machine, "not priced" when a call
 *  has no price (it left for an endpoint declared free of charge, or the price book does not list its model: the $0 or the dollars the server holds
 *  for it are no price), "$0.00" when priced at zero, "<$0.01" under a cent, otherwise dollars. Null when there is no figure to draw: nothing ran. */
export function cost(usd: number | null | undefined, price: string | undefined): string | null {
  if (price === "local") return "local";
  if (price === "unpriced") return NOT_PRICED;
  if (price !== "priced" || usd === null || usd === undefined) return null;
  return usd === 0 ? "$0.00" : usd < 0.01 ? "<$0.01" : `$${usd.toFixed(2)}`;
}

/** "1,200 · $0.04": tokens, then the cost when there is one; "—" for work that never ran. */
export function spend(tokens: number, usd: number | null | undefined, price: string | undefined): string {
  if (price === undefined || price === "none") return "—";
  return [num(tokens), cost(usd, price)].filter(Boolean).join(" · ");
}

export function num(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : Number(value).toLocaleString();
}

/** A file size that never rounds a non-empty file to nothing.
 *
 *  On a screen whose entire job is "is there anything in here", a 321-byte log shown as
 *  "0 KB" is a wrong answer, not a rounding error: empty and nearly-empty are the two states
 *  it must tell apart. */
export function bytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const n = Number(value);
  if (n <= 0) return "empty";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function pct(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined ? "—" : `${(value * 100).toFixed(digits)}%`;
}

export function since(ms: number | null | undefined): string {
  const s = Math.max(0, Math.round(Number(ms || 0) / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${m % 60}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

export function when(ms: number | null | undefined): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

/** `when`, to the second: a burst of calls inside one minute reads as a burst and not as one time. */
export function whenExact(ms: number | null | undefined): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

export function ago(ms: number | null | undefined): string {
  if (!ms) return "—";
  return `${since(Date.now() - ms)} ago`;
}

/** Shorten text for a table cell, on a word boundary, saying that it did.
 *
 *  A fragment cut mid-word with no ellipsis does not read as "shortened", it reads as a
 *  rendering bug.
 *
 *  The caller is expected to put the full string in a `title`, which is why this returns
 *  only the display text — the information is shortened on screen, never lost. */
export function clip(text: string | null | undefined, limit = 60): string {
  const value = String(text ?? "").trim();
  if (value.length <= limit) return value;
  const cut = value.slice(0, limit);
  const boundary = cut.lastIndexOf(" ");
  // Only break on a space if one is reasonably near the end; a 60-character single token
  // has no word boundary worth honouring and is better cut where it was.
  return (boundary > limit * 0.6 ? cut.slice(0, boundary) : cut).trimEnd() + "…";
}

/** A date with no clock on it — "15 Aug".
 *
 *  `when` carries hours and minutes, which is right for a run and wrong for provenance: a
 *  lever moved six weeks ago is answered by the day. */
export function day(ms: number | null | undefined): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** A duration: tenths under a minute, whole `Nm Ns` above, rounded once so it never reads
 *  `1m 60s` or `60.0s`. */
export function formatDuration(ms: number): string {
  const tenths = Math.round(ms / 100);
  if (tenths < 600) return `${(tenths / 10).toFixed(1)}s`;
  const s = Math.round(ms / 1000);
  return `${Math.floor(s / 60)}m ${s % 60}s`;
}

/** What was cached, as a whole percent of the input, only when it is a share: a provider that counts cached tokens apart from its input can read more cached
 *  than input, and a percentage over 100 is not a share ("10 in · 400 cached (4000%)"). Null when it is not one, and the caller says how much
 *  came from the cache instead. */
export const cachedShare = (tokensIn: number, cached: number): number | null =>
  tokensIn > 0 && cached <= tokensIn ? Math.round((cached / tokensIn) * 100) : null;

/** The host of an address, or the text itself when it is not one, and "" for none: where a package or a linked app lives. */
export function hostOf(url?: string | null): string {
  if (!url) return "";
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** The build, as the owner reads it: `git describe` off a tag is "<tag>-<commits since>-g<sha>", which reads as a pre-release, so it is said as the commit it is. A release
 *  tag, a bare commit and "unknown" are said as they come; a tree edited in place says so. */
export function buildWords(version: string): string {
  const off = /^.+-\d+-g([0-9a-f]+)(-dirty)?$/.exec(version);
  return off ? `build ${off[1]}${off[2] ? ", edited" : ""}` : version;
}
