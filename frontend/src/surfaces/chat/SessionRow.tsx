/* ONE ROW OF THE CONVERSATION LIST: which one is open, which are worth listing, what day
 * each belongs to, what time it was, and what it is doing right now.
 *
 * The rail and this file answer two questions. The rail owns the LIST — fetching it,
 * folders, multi-select, the menu of verbs, the pane that holds it. This file owns
 * everything that is true of a single row and of no other. Nothing here fetches, and
 * nothing there formats a time.
 *
 * The division shows up in the imports: this file needs the types and React, and the rail
 * needs the network, the router, the pane and the kit.
 */
import type { LiveState, SessionRow } from "../../kernel/lib/turntypes";

/** The address of a conversation not yet made (New chat): the first message sent there makes it. No stored id is
 *  this word, so the route reads it as no conversation (`Chat.tsx`). */
export const NEW_CHAT_ID = "new";
export const NEW_CHAT_PATH = `/chat/${NEW_CHAT_ID}`;

/** Which conversation the URL is standing in, or nothing.
 *
 *  Read from the path rather than taken as a prop, because this list is mounted by the
 *  SHELL — outside the router's outlet, where `useParams` sees the shell's own (empty)
 *  match rather than the chat route's. One regular expression against the address the
 *  registry owns for a conversation; `/chat/run/:traceId`, a run page, is its second address
 *  and names no conversation, so it is skipped, as is `NEW_CHAT_PATH`, a conversation not yet
 *  made. `/chat` with no tail is the room with nothing open in it. */
export function activeSession(pathname: string): string | undefined {
  const found = /^\/chat\/(?!(?:run|new)(?:\/|$))([^/]+)/.exec(pathname);
  if (!found?.[1]) return undefined;
  try {
    return decodeURIComponent(found[1]);
  } catch {
    /* `/chat/%` is a URL a person can type and a link can rot into, and
       `decodeURIComponent` throws on it. This list is mounted by the SHELL, outside the
       per-view error boundary, so an uncaught throw here does not lose a panel — it loses
       the whole application and leaves a blank page. The raw segment matches no
       conversation, which renders as "nothing selected": the honest answer to an address
       that names nothing. */
    return found[1];
  }
}

/** Conversations worth listing: everything except the ones nobody has spoken in.
 *
 *  A row with no messages is one the product made for itself — the new-conversation button
 *  creates one and navigates to it, and every abandoned one stays. They arrive with no
 *  title (nothing has been said, so nothing can name them), so the rail read `untitled ·
 *  0 turns` several times over and the fifty-row server cap meant they pushed real
 *  conversations off the end of the list.
 *
 *  EXCEPT THE ONE YOU ARE STANDING IN, which is the whole subtlety. "Never list an empty
 *  conversation" would hide the conversation the new-conversation button just opened —
 *  you would press it, land somewhere, and watch the rail lose the row you were on. The
 *  active id is always kept, so that flow is visible by construction rather than by a
 *  timer or a special case at the call site.
 */
export function worthListing(rows: SessionRow[], active?: string): SessionRow[] {
  return rows.filter((row) => (row.messages ?? 0) > 0 || row.id === active);
}

export { clockOrDate } from "../../kernel/ui/clock";

/** The head's time line, as the prototype words it: "Today, 09:40", "Yesterday", or the date, with the year only when it is
 *  not this one. Nothing when the conversation has no time yet (one not made, or not read). */
export function headTime(ms: number | null | undefined, now = new Date()): string | null {
  if (!ms) return null;
  const at = new Date(ms);
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const behind = Math.round((day(now) - day(at)) / 86_400_000);
  if (behind <= 0) return `Today, ${at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;
  if (behind === 1) return "Yesterday";
  return at.toLocaleDateString(undefined, at.getFullYear() === now.getFullYear()
    ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "numeric" });
}

/** What a live conversation says about itself, in the owner's words rather than a state
 *  name. Three entries, and the third is the one a chat client cannot have: a competitor
 *  can say a reply is streaming, because that is the only thing that can be happening to
 *  it. Here a turn can also be STOPPED, holding, with money unspent, because there is a
 *  gateway between the question and the model that is allowed to ask first.
 *
 *  `local` and `cloud` are the domain hues the palette already closes over — the same two
 *  the trace lines wear — so a row and its transcript agree about which lane it went down
 *  without either of them choosing a colour. `paused` is `warn`, which is a STATE colour
 *  and legal here for exactly the reason the constitution gives: the state is real, and no
 *  row wears it as identity.
 */
const LIVE: Record<LiveState, { dot: string; ink: string; say: string; moves: boolean }> = {
  local: { dot: "bg-here", ink: "text-here", say: "thinking on this machine", moves: true },
  cloud: { dot: "bg-sent", ink: "text-sent", say: "out to the cloud", moves: true },
  /* A TURN NO CALL HAS SPOKEN FOR: working, on a lane nobody has recorded yet. Neither lane's hue, because either would be a claim. */
  running: { dot: "bg-fg-dim", ink: "text-fg-dim", say: "working", moves: true },
  /* NOT "needs approval", which names our mechanism. What the reader has to know is that
     the conversation stopped and cannot continue without them — the mechanism is on the
     card they land on. */
  paused: { dot: "bg-signal", ink: "text-signal", say: "waiting on you", moves: false },
};

/** The live mark on a row: a dot that moves while a run does, and words when it does not.
 *
 *  **The dot is not the whole message for `paused`, deliberately.** A pause is the one
 *  state here that asks for an ACT, and a coloured dot asks for nothing — a glyph plus a
 *  legend beats a labelled pill on a list of rows that all carry the same fact. This is the
 *  opposite case: few conversations are paused at any moment, so the words cost a row or two
 *  and are read by the person who owes the decision.
 *
 *  `working-pulse` is motion budget entry 5 — "a run is alive right now" — which is this
 *  sentence exactly, so this reuses the entry rather than opening a second one. A paused
 *  row does not pulse: nothing is happening, and motion that says otherwise would be the
 *  instrument lying about the one state it exists to show.
 */
export function LiveMark({ state, compact = false }: { state: LiveState; compact?: boolean }) {
  const it = LIVE[state];
  return (
    <span className="relative inline-flex items-center gap-1.5 shrink-0" title={it.say}>
      {/* WHOLE CLASS NAMES, never `bg-${tone}`. Tailwind generates what it can SEE in the
          source, so an interpolated utility compiles to a class nobody defined — a dot with
          no colour, and no error anywhere to say why. */}
      <span aria-hidden="true"
        className={`inline-block h-1.5 w-1.5 rounded-pill ${it.dot}`
                   + (it.moves ? " working-pulse" : "")} />
      {/* `compact` is the fifty-six-pixel strip, where the words do not fit. The sentence
          still reaches a screen reader and the pointer — dropping it from the DOM would
          make the collapsed rail silent about a pause rather than merely narrow. The mark is
          `relative` so the hidden sentence is placed against it, in the list that scrolls,
          and not against the page: a row far down the list put it below the window. */}
      {it.moves || compact
        ? <span className="sr-only">{it.say}</span>
        : <span className={`font-mono text-[0.62rem] uppercase tracking-[0.1em] ${it.ink}`}>
            {it.say}
          </span>}
    </span>
  );
}
