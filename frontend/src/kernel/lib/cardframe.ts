/* The rows the gateway puts above a call's own on a card, and the row of a card that is the call's.
 *
 * `gateway/internal/digest` frames a card: it runs past its box (`continuesNotice`), a line was cut (`cutNotice`), a send's recipient block
 * (`goesToPrefix`), and, where the call's first row is not plain, the call's own `tool(keys)` line. `gateway/testdata/card-frame.json` pins the
 * words, and `core/security/cardframe.py` is the Python reader of the same frame (a frontend file may not read that tree, so the cases are
 * spelled in `tests/card-headline.test.ts`).
 *
 * The row that says a card continues is a FLOOR for a reader with no box to measure. This console measures its real render
 * (`kernel/lib/boxseen.ts`) and says it itself, outside the scroller, so the gateway's row is lifted off the top of the text. */
import type { Approval } from "./approvaltypes";
import { LOOKALIKE_NOTICE } from "./lookalike";

export const CONTINUES = "[CONTINUES BELOW: scroll, this card is longer than its box]";
const SHORTENED = "[SHORTENED CARD: lines marked \"[cut\" are in part]";
const GOES_TO = "[goes to: ";

const isFrameRow = (row: string): boolean => row === CONTINUES || row === SHORTENED || row.startsWith(GOES_TO);

/** The card without the row that says it continues, and whether it said so. That row is first when it is there (nothing is above it). */
export function splitContinues(text: string): { continues: boolean; rest: string } {
  const [first = "", ...more] = text.split("\n");
  return first === CONTINUES ? { continues: true, rest: more.join("\n") } : { continues: false, rest: text };
}

/** The box with the gateway's own opener, the `tool(keys)` row it ADDS above a call whose first row is not plain (a hidden run, a ✓, a padded "(no
 *  arguments)": `digest.needsOwnOpener`), said as the card's plain title: "bash(command)" over a command read as a bare header. Only a row that is
 *  exactly the call's tool and its argument names (`digest.toolKeysLine`: keys sorted, read off `preview.arguments`) over a row that names none of
 *  them: it holds no word of the call, so the box still shows the call whole and still opens with a row a call with no arguments never has. A natural
 *  head (`tool(keys)` over its own `key: value` rows) is the call's and stays, as does every row of a card whose arguments cannot be read. */
export function plainOpener(text: string, row: Pick<Approval, "tool" | "preview">, title: string): string {
  let keys: string[];
  try {
    const args: unknown = JSON.parse(row.preview?.arguments || "");
    keys = args && typeof args === "object" && !Array.isArray(args) ? Object.keys(args).sort() : [];
  } catch {
    return text;
  }
  const rows = text.split("\n");
  let at = 0;
  while (at < rows.length && (isFrameRow(rows[at] ?? "") || rows[at] === LOOKALIKE_NOTICE)) at++;
  const next = rows[at + 1] ?? "";
  if (!row.tool || !keys.length || rows[at] !== `${row.tool}(${keys.join(", ")})` || !next.trim() || keys.some((key) => next.startsWith(`${key}: `))) {
    return text;
  }
  rows[at] = title.replace(/\?$/, "");
  return rows.join("\n");
}

/** The card without the frame rows at its top, which are not the call's. */
export function withoutFrame(text: string): string {
  const rows = text.split("\n");
  let at = 0;
  while (at < rows.length && isFrameRow(rows[at] ?? "")) at++;
  return rows.slice(at).join("\n");
}

/** The first row of a card that is the call's own words: past the frame rows, and past the call's own `tool(keys)` line when that line is one the
 *  gateway ADDED above a row of the call's. A call's natural head (nothing recognised, so the card opens with the tool and the names of its
 *  arguments, and the next row is the first of them as `name: value`) is the call's own and stays. */
export function cardHeadline(action: string | null | undefined, tool?: string | null): string {
  const rows = String(action || "").split("\n");
  let at = 0;
  while (at < rows.length && isFrameRow(rows[at] ?? "")) at++;
  const row = rows[at] ?? "";
  const next = rows[at + 1] ?? "";
  if (tool && row.startsWith(`${tool}(`) && row.trimEnd().endsWith(")") && next.trim()) {
    const keys = row.trimEnd().slice(tool.length + 1, -1).split(", ").filter(Boolean);
    if (!keys.some((key) => next.startsWith(`${key}: `))) at++;
  }
  return rows[at] ?? "";
}

/** The row the gateway ends a spooled card with: a blank row and `working directory: <where the call was made>`. For a call made in the agent's own scratch folder
 *  (`/data/scratch/<run>`) that is a path no owner has ever seen or can act on, and on a plugin tool's card it is not a part of what the tool does, so it is taken off
 *  the box: a card's call is the tool and its arguments.
 *
 *  A CARD NEVER HIDES WHAT ITS DIGEST BINDS. The row is taken off only when it is THE GATEWAY'S: the call's own place, `cwd`, which the door serves with a spooled card
 *  (`Preview.cwd`, the place the fingerprint was taken at, under the guard's tag), is a scratch folder, and the text ends with exactly the row that place makes. With no `cwd`
 *  (a call that has none, a card the door drew from the pause's arguments, which carries none) nothing is taken off, and a call whose own last row reads like this keeps it; a forged
 *  row before the gateway's stays on the card. Where the gateway's row does not match what the door says, it stays: an ugly row is better than a true one hidden.
 *
 *  THE FINGERPRINT BINDS THE PLACE (`digest.InputSHA256` hashes the tool, the namespace, the working directory and the arguments), so the place is part of what the owner allows, and a card
 *  that takes it off its box says it elsewhere: `liftedScratchDir` is the path, drawn quietly one tap away (`WorkingFolder`), never dropped.
 *
 *  THE ROW LEAVES THE BOX ONLY FOR A TOOL THAT DOES NOT RUN IN IT: a plugin tool (`mcp__<plugin>__<tool>`) runs in its room, and `CWD_FREE` are the console's own tools, which a
 *  place the agent's folder names changes nothing about (a search, a page read, a note, a task). Every other tool keeps the row in the box, because the list of tools that take a working
 *  directory from the caller (a shell, in any of its spellings: `bash`, `Bash`, `sh`, `shell`, `run_command`) is the gateway's and is not copied here: where such a call runs is where its
 *  relative paths land, so the row is part of what the owner is asked to allow. */
const SCRATCH_DIR = /^\/data\/scratch\/[A-Za-z0-9._:-]+$/;
const PLUGIN_TOOL = /^mcp__[^_].*?__.+/;
const CWD_FREE = new Set(["web_search", "web_fetch", "create_standing_task", "memory_read", "memory_search", "memory_write", "memory_edit_head"]);
export function withoutScratchDir(text: string, tool?: string | null, cwd?: string | null): string {
  if (!tool || !(PLUGIN_TOOL.test(tool) || CWD_FREE.has(tool)) || !cwd || !SCRATCH_DIR.test(cwd)) return text;
  const at = text.lastIndexOf(ROW);
  return at >= 0 && namesThePlace(text.slice(at + ROW.length), cwd) ? text.slice(0, at) : text;
}

const ROW = "\n\nworking directory: ";
/** The gateway's own redaction mark (`gateway/internal/digest.redactSecrets`): it writes the row's place with anything secret-shaped replaced, and a run id of
 *  32 hex digits is, so the row read `/data/scratch/«redacted»` and never matched the place the door serves. */
const REDACTED = "«redacted»";

/** Does the gateway's row say `cwd`: the same text, or the same text with some runs of it replaced by the gateway's redaction mark, each standing for
 *  a run of letters, digits, `_` and `-` only (a run id; never `.` or `..`)? The row is the
 *  last one and holds nothing after the place, so a forged row before it, or a place with more in it, is not this. */
function namesThePlace(said: string, cwd: string): boolean {
  if (said === cwd) return true;
  if (!said.includes(REDACTED) || !said.startsWith("/data/scratch/")) return false;
  const pattern = said.split(REDACTED).map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[A-Za-z0-9_-]+");
  return new RegExp(`^${pattern}$`).test(cwd);
}

/** The folder a card's box no longer says (`withoutScratchDir` took its row off), or null when the box still says it or there was none. */
export const liftedScratchDir = (text: string, tool?: string | null, cwd?: string | null): string | null =>
  cwd && withoutScratchDir(text, tool, cwd) !== text ? cwd : null;
