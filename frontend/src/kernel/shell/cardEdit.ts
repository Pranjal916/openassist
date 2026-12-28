/* THE CALL AN APPROVAL CARD SHOWS, and a memory-line replace drawn as the words it changes. Every reading here fails soft: anything it
 * cannot parse exactly is shown as the gateway rendered it, so the card never shows less than a tap approves. */
import { withoutFrame } from "../lib/cardframe";
import type { Approval } from "../lib/approvaltypes";

/** The action itself, on the real path: `preview.action` is the gateway's full spool of the held call; `input_digest` its one-line
 *  rendering, used when no spool exists. */
export function exactAction(row: Approval): string {
  const full = (row.preview?.action || row.input_digest || "").trim();
  if (row.tool === "memory_edit_head") return headEditDiff(full);
  if (row.tool === "memory_write") {
    const path = row.preview?.path || "";
    return path ? `${path}\n${full}` : full;
  }
  return full;
}

/** A replace of one memory line, as its changed words only (an ellipsis stands for the shared head and tail), read out of the digest's
 *  `key: value` lines (`digest.Action`). `null` for any other action, or one whose old and new text cannot be told apart. */
export function editPair(row: Approval):
    { before: string; after: string; file: string; tail: string } | null {
  if (row.tool !== "memory_edit_head") return null;
  // Read from the call's own rows: with the frame's "continues" row on top, the head check below would be switched off.
  const text = withoutFrame((row.preview?.action || row.input_digest || "").trim()).trim();
  const parts = text.split(/^(old_text|new_text|action|file): /m);
  const got: Record<string, string> = {}, order: string[] = [];
  for (let i = 1; i + 1 < parts.length; i += 2) {
    const key = parts[i] ?? "", value = (parts[i + 1] ?? "").trim();
    // The call's arguments are untrusted: a repeated key or a value spanning lines can carry a forged `key: ` line.
    if (key in got || value.includes("\n")) return null;
    got[key] = value;
    order.push(key);
  }
  // `digest.Action` renders keys in ascending order and its lead line names exactly those keys: a key out of order, or one the lead
  // does not name, was typed inside another value.
  const lead = text.split("\n", 1)[0] ?? "";
  if (order.some((k, i) => i > 0 && (order[i - 1] ?? "") >= k)) return null;
  const named = /^memory_edit_head\((.*)\)$/.exec(lead);
  if (named && (named[1] ?? "").split(", ").join() !== order.join()) return null;
  if (got.action === undefined && /^replace\b/.test(lead)) got.action = "replace";
  const before = got.old_text, after = got.new_text;
  if (got.action !== "replace" || !before || !after || before === after) return null;
  const a = before.split(/\s+/), b = after.split(/\s+/);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head
         && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const middle = (w: string[]) => w.slice(head, w.length - tail).join(" ");
  const wrap = (m: string) => `${head > 0 ? "… " : ""}${m}${tail > 0 ? " …" : ""}`;
  // A pure insertion, deletion or whitespace-only change leaves one side empty: print the action as it is.
  const [ma, mb] = [middle(a), middle(b)];
  if (!ma || !mb) return null;
  return { before: wrap(ma), after: wrap(mb),
           file: got.file ?? row.preview?.path ?? "", tail: replaceTail(got.file || "MEMORY.md", after) };
}

/** A `memory_edit_head` replace as the one-line diff it will write, `old → new — tail`: the held call's own arguments re-laid-out, so
 *  the words a tap binds are unchanged; anything that is not a replace's arguments is shown as it came. */
export function headEditDiff(full: string): string {
  const args = editArgs(full);
  if (!args) return full;
  if (String(args.action || "").toLowerCase() !== "replace") return full;
  const oldText = String(args.old_text || "").trim();
  const newText = String(args.new_text || "").trim();
  if (!oldText || !newText) return full;
  const file = String(args.file || "MEMORY.md");
  return `${file}: replace\n- ${oldText}\n→ ${newText}${replaceTail(file, newText)}`;
}

/** The tail a replace writes after the new line: only a MEMORY.md replace stamps one, unless `new_text` carries its own. */
function replaceTail(file: string, newText: string): string {
  return file !== "MEMORY.md" || newText.includes(" — ") ? ""
    : ` — [own] owner, in chat, ${localDay()}` +
      " (marked from a web page instead if this run read outside content)";
}

/** The owner's calendar day, as `folder.today()` reckons it (the owner's zone, not UTC). */
function localDay(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** A held call's arguments from the gateway's `digest.Action` shape or the door's no-spool JSON; null when it is neither. */
function editArgs(full: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(full);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch { /* not JSON: the digest shape */ }
  // Every line after the lead must be a distinct known key, else a value spanning lines would show less than the tap approves.
  const args: Record<string, unknown> = {};
  const lines = full.replace(/\n+$/, "").split("\n").slice(1);
  for (const line of lines) {
    const m = /^(action|file|new_text|old_text): (.*)$/.exec(line);
    if (!m || !m[1] || m[1] in args) return null;
    args[m[1]] = m[2];
  }
  return args.action ? args : null;
}
