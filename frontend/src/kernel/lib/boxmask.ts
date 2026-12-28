/* ONE REDACTION FOR A CARD, WHEREVER THE CALL IS DRAWN. The card's box is the gateway's rendering of the call (`gateway/internal/digest`),
 * which writes a run that looks like a secret as `«redacted»`, and only the gateway decides what looks like one. Every other place the same call is drawn (the
 * guard's sentence and reason under Details, the password heading over the field, the File and Content fields, the trace's row for the held call) is written
 * from the call's raw arguments, so a host folder the box hid read whole under it. `hiddenRuns` reads off the box itself which runs of the call it hid (each
 * row of the box that hides one, laid over the call's own values), and `asTheBoxShows` hides those same runs in any other text: the box decides, once, for all.
 *
 * A run is hidden as a whole token only (no letter or digit on either side), so a short one such as `7t` never eats a word that holds it; a text cut short
 * inside a run (the password heading is cut at 80 characters) hides the piece too. A row the box cannot be laid over (a value it spelled out or cut) teaches
 * nothing, and that text reads as it did. Display only: the raw values are on the wire either way. */
import type { Approval } from "./approvaltypes";

/** The gateway's mark for a run it hid (`digest.redactSecrets`). */
export const HIDDEN = "«redacted»";

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** The deepest a call's arguments are walked: a value nested past it is not read for runs. */
const DEPTH = 8;
/** The fewest letters and digits a row of the box must say around what it hides to be laid over the call's values. */
const ANCHOR = 4;

/** The texts the box was rendered from: each string value of the call, alone and as its `key: value` row, each of its lines, and with its whitespace
 *  folded (a one-line digest folds it). */
function sources(row: Pick<Approval, "preview">): string[] {
  let args: unknown = null;
  try { args = JSON.parse(row.preview?.arguments || ""); } catch { return []; }
  const out: string[] = [];
  const walk = (value: unknown, key: string, depth: number) => {
    if (depth > DEPTH) return;
    if (typeof value === "string") {
      for (const text of [value, ...value.split("\n"), value.replace(/\s+/g, " ")]) out.push(text, ...(key ? [`${key}: ${text}`] : []));
    } else if (Array.isArray(value)) value.forEach((item) => walk(item, key, depth + 1));
    else if (value && typeof value === "object") Object.entries(value).forEach(([name, item]) => walk(item, name, depth + 1));
  };
  walk(args, "", 0);
  return out;
}

/** A row of the box as a pattern over the text it was drawn from: its pieces literal, each hidden run a group. A run between two slashes is one path
 *  segment (the gateway hides a path segment by segment); one that ends the row runs to the end of its token; one that opens it starts a token. */
function rowPattern(row: string): RegExp {
  const parts = row.split(HIDDEN);
  let source = parts[0] === "" ? "(?:^|(?<=[\\s\"'=:(]))" : "";
  parts.forEach((part, i) => {
    source += escape(part);
    if (i === parts.length - 1) return;
    const next = parts[i + 1] ?? "";
    source += i === parts.length - 2 && next === "" ? "(\\S+)" : part.endsWith("/") && next.startsWith("/") ? "([^/\\n]+?)" : "([^\\n]+?)";
  });
  return new RegExp(source);
}

/** The runs of the call that the card's box hides, longest first. Empty for a box that hides nothing, or a card with no arguments to read them from. */
export function hiddenRuns(row: Pick<Approval, "preview" | "input_digest">): string[] {
  const box = row.preview?.action || row.input_digest || "";
  if (!box.includes(HIDDEN)) return [];
  const raw = sources(row);
  const runs = new Set<string>();
  for (const line of box.split("\n")) {
    // A row with no words of its own to hold it in place (`«redacted»/«redacted»`) could be laid over any text: it teaches nothing.
    if (!line.includes(HIDDEN) || line.split(HIDDEN).join("").replace(/[^\p{L}\p{N}]/gu, "").length < ANCHOR) continue;
    const pattern = rowPattern(line);
    for (const text of raw) {
      const found = pattern.exec(text);
      if (!found) continue;
      found.slice(1).forEach((run) => { if (run && !run.includes(HIDDEN)) runs.add(run); });
      break;
    }
  }
  return [...runs].sort((a, b) => b.length - a.length);
}

/** `text` with every run the box hides hidden as the box hides it, each only where it stands as a whole token; a text that ends cut short ("…") inside a run
 *  hides the piece of it too. */
export function asTheBoxShows(text: string, runs: readonly string[]): string {
  if (!runs.length) return text;
  const out = runs.reduce((said, run) => said.replace(new RegExp(`(?<![A-Za-z0-9])${escape(run)}(?![A-Za-z0-9])`, "g"), HIDDEN), text);
  const cut = /(?<![A-Za-z0-9])([^\s/"'=:]+)…$/.exec(out);
  return cut && runs.some((run) => run.startsWith(cut[1]!)) ? `${out.slice(0, cut.index)}${HIDDEN}…` : out;
}

/** The one call every place makes: a function that writes any text of this card as its box would show it. */
export function maskedLike(row: Pick<Approval, "preview" | "input_digest">): (text: string) => string {
  const runs = hiddenRuns(row);
  return (text) => asTheBoxShows(text, runs);
}
