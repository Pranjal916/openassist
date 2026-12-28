/* HOW THE CHATS PANE GROUPS ITS CONVERSATIONS, as the prototype draws it: Pinned first, then Folders, then the rest by age (Today,
 * Yesterday, This week, Older); or by space in the Spaces view. A fork sits under its parent as a child row when the parent is
 * listed, and stands alone when it is not (the parent was deleted, or is not among the page the server sent).
 *
 * BY LAST ACTIVITY, the family's: a conversation and its forks are one entry, filed and ordered by the newest of them (`latest`), so a fork
 * worked on today brings its parent up under Today rather than leaving it screens down, and the forks themselves go newest first (a
 * pile of "Fork of …" rows must not sit above every chat of the day). The pane folds the forks behind a count (`ChatRow.tsx`).
 *
 * FORKS OF ONE PARENT OFF THE PAGE FOLD TOGETHER: the newest stands as the entry and its unpinned siblings sit under it, so a parent older than the page does not bring back the
 * row of identical "Fork of …" lines.
 *
 * PURE, so every shape the list can take is a function call: no list, one conversation, a thousand, a fork whose parent is gone.
 * Nothing here fetches or draws.
 */
import type { SessionRow, Task, TaskRun } from "../../kernel/lib/turntypes";

/** A conversation, the forks made from it, the background tasks it started going and the nights of the standing tasks it made: what the pane draws under one name. `latest` is
 *  when the newest of the conversation and its forks was last worked on. */
export type Row = { session: SessionRow; kids: SessionRow[]; tasks: Task[]; runs: TaskRun[]; latest: number };
export type Group = { key: string; label: string; rows: Row[]; count: number };

const DAY = 86_400_000;

/** Today, Yesterday, This week (the five days before yesterday) or Older, by calendar day: a day is midnight to midnight in this
 *  machine's zone, not twenty-four hours back, so the two nights the clocks move do not file an hour under the wrong heading. */
export function ageOf(ms: number | null | undefined, now = new Date()): "Today" | "Yesterday" | "This week" | "Older" {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const behind = Math.round((day(now) - day(new Date(ms ?? 0))) / DAY);
  return behind <= 0 ? "Today" : behind === 1 ? "Yesterday" : behind <= 6 ? "This week" : "Older";
}

/** Each top-level conversation with the forks listed under it: every fork, and every fork of a fork, set flat under the
 *  conversation they descend from (the pane draws one level of nesting). A fork whose parent is not in `rows` is top-level itself, with the newest standing for the unpinned
 *  forks of the same missing parent and the others set under it. */
export function withKids(rows: SessionRow[]): Row[] {
  const ids = new Set(rows.map((r) => r.id));
  const kids = new Map<string, SessionRow[]>();
  const newestFirst = (a: SessionRow, b: SessionRow) => (b.updated_ms ?? 0) - (a.updated_ms ?? 0);
  for (const row of rows) {
    if (row.forked_from && ids.has(row.forked_from)) kids.set(row.forked_from, [...(kids.get(row.forked_from) ?? []), row]);
  }
  /* The unpinned forks of each parent off the page, newest first: the first stands for them, the rest are its kids (a pinned one keeps its own place under Pinned). */
  const orphans = new Map<string, SessionRow[]>();
  for (const row of rows) {
    if (row.forked_from && !ids.has(row.forked_from) && !row.pinned_at) orphans.set(row.forked_from, [...(orphans.get(row.forked_from) ?? []), row]);
  }
  const folded = new Set<string>();
  for (const siblings of orphans.values()) {
    const [head, ...rest] = siblings.sort(newestFirst);
    if (head && rest.length) {
      kids.set(head.id, [...(kids.get(head.id) ?? []), ...rest]);
      for (const sib of rest) folded.add(sib.id);
    }
  }
  const below = (id: string, seen: Set<string>): SessionRow[] => (kids.get(id) ?? []).flatMap((kid) => {
    if (seen.has(kid.id)) return [];             // a parent cycle ends the walk
    seen.add(kid.id);
    return [kid, ...below(kid.id, seen)];
  });
  return rows.filter((r) => !(r.forked_from && ids.has(r.forked_from)) && !folded.has(r.id))
    .map((session) => {
      const family = below(session.id, new Set([session.id])).sort(newestFirst);
      return { session, kids: family, tasks: session.tasks ?? [], runs: session.task_runs ?? [],
               latest: Math.max(session.updated_ms ?? 0, ...family.map((kid) => kid.updated_ms ?? 0)) };
    })
    .sort((a, b) => b.latest - a.latest);
}

const count = (rows: Row[]) => rows.reduce((n, r) => n + 1 + r.kids.length, 0);
const group = (key: string, label: string, rows: Row[]): Group => ({ key, label, rows, count: count(rows) });

/** The newest page and every pinned conversation it does not hold: a pinned chat stays pinned however many newer ones push it off the
 *  page, so the pane reads the pinned ones on their own (`GET /sessions?pinned=true`, which holds their forks too, so each is drawn under its pinned
 *  parent) and adds them here. */
export function withPinned(page: SessionRow[], pinned: SessionRow[]): SessionRow[] {
  const held = new Set(page.map((r) => r.id));
  return [...page, ...pinned.filter((r) => !held.has(r.id))];
}

/** The Recent view: Pinned, then the unpinned and unfiled by age. A conversation in a folder is in its folder (which the pane draws,
 *  each folder reading its own); a pinned one in a folder is pinned. Empty groups are dropped. */
export function recent(rows: SessionRow[], now = new Date()): { pinned: Group | null; ages: Group[] } {
  const tops = withKids(rows);
  const pinned = tops.filter((r) => r.session.pinned_at).sort((a, b) => (b.session.pinned_at ?? 0) - (a.session.pinned_at ?? 0));
  const loose = tops.filter((r) => !r.session.pinned_at && r.session.folder_id == null);
  const ages = (["Today", "Yesterday", "This week", "Older"] as const)
    .map((label) => group(`age:${label}`, label, loose.filter((r) => ageOf(r.latest, now) === label)))
    .filter((g) => g.rows.length);
  return { pinned: pinned.length ? group("pinned", "Pinned", pinned) : null, ages };
}

/** The Spaces view: one group per installed space, in the order given, then the conversations in no space. A space with no
 *  conversation is still drawn, with a count of none; a conversation in a space that is no longer installed is in no space. */
export function bySpace(rows: SessionRow[], spaces: string[]): Group[] {
  const tops = withKids(rows);
  const known = new Set(spaces);
  const out = spaces.map((name) => group(`space:${name}`, name, tops.filter((r) => r.session.space === name)));
  const none = tops.filter((r) => !r.session.space || !known.has(r.session.space));
  return none.length ? [...out, group("space:none", "No space", none)] : out;
}

/** Search: every conversation the server matched, flat, kids included in their own rows. */
export function flat(rows: SessionRow[]): Row[] {
  return rows.map((session) => ({ session, kids: [], tasks: [], runs: [], latest: session.updated_ms ?? 0 }));
}
