/* The palette's dialog half — lazy, for the rule `ui/Sheet.tsx` states: Radix Dialog lives
 * in a lazy chunk, and importing it eagerly from the rail put 36 KB of it into first paint
 * and over ADR-009's ceiling. The button half (Palette.tsx) is what the entry bundle pays
 * for: a hotkey and a `lazy()`.
 *
 * IT DOES NOT KNOW WHAT A DESTINATION IS. Rows are `Command`s (`shell/commands.tsx`),
 * which carry a handler rather than a URL; going somewhere is one kind of handler,
 * contributed by `ShellCommands` alongside the tabs and the verbs, and a view on screen
 * can add rows of its own that vanish when you leave it.
 */
import { Fragment, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { VIEWS } from "../../surfaces";
import { Sheet } from "../ui/Sheet";
import { useChatHits } from "./chatHits";
import { useCommands, type Command } from "./commands";
import { railDoors } from "./nav";

/* THE EMPTY BOX OFFERS WHERE TO GO: New chat, the rail's pages and the recent chats. Every setting, tab and verb is a word away; listed
   all at once they were a wall of Settings rows over the pages. */
const DOORS = new Set(railDoors(VIEWS).map((door) => `go:${door.id}`));

export default function PaletteSheet({ onClose }: { onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);

  const all = useCommands();
  const q = query.trim().toLowerCase();

  /* `inert` is resolved ONCE per render, here, rather than at every place a row is read.
     It is a function on purpose — the answer changes without the row changing — and calling
     it inside the list, the key handler and the click handler would be three answers to one
     question, which is how a row comes to look enabled and refuse to run. */
  type Row = Command & { why: string | null };
  const rows: Row[] = useMemo(
    () => all.map((c) => ({ ...c, why: c.inert?.() ?? null })), [all]);

  /* EVERY TERM, ANYWHERE — not the whole query as one substring. Rows are sentences, not
     just screen names: "theme light" must match `Theme — Light`, where the em dash sits
     between the two words the person typed. */
  const terms = q ? q.split(/\s+/).filter(Boolean) : [];
  const hits = terms.length
    ? rows.filter((r) => {
        const hay = `${r.title} ${r.hint ?? ""} ${r.group} ${r.keywords ?? ""}`.toLowerCase();
        return terms.every((term) => hay.includes(term));
      })
    : [{ id: "go:new-chat", title: "New chat", group: "start", hint: "a fresh conversation", run: () => navigate("/chat/new"), why: null },
       ...rows.filter((r) => DOORS.has(r.id))];
  /* THE CHATS THE QUERY FOUND come after what is always there, and are not filtered again here: the list already matched them, by title or
     by what was said in them, and a body match has no word of its own in a row's title. */
  const chats = useChatHits(query);
  const listed: Row[] = [...hits, ...chats.rows.map((c) => ({ ...c, why: null }))];
  const clamped = Math.min(cursor, Math.max(listed.length - 1, 0));

  const go = (row: Row | undefined) => {
    /* A row that cannot act does not act, and it does not close the palette either — the
       sentence explaining why is ON the row, and closing over it would answer the press by
       hiding the answer. */
    if (!row || row.why) return;
    onClose();
    row.run();
  };

  /* The heading before the first row of each run of one group. First-appearance order, so
     the sections read in the order the sources registered — never re-sorted, because a row a
     screen contributed has earned its place above the rows that are always there. */
  const heads = new Map<string, string>();
  for (const row of listed) if (!heads.has(row.group)) heads.set(row.group, row.id);

  return (
    /* NAMED "Search and run", not "Go anywhere": this box also RUNS things — every verb
       `commands.tsx` registers is in the same list as every screen — so a name that only
       describes a destination would leave half of what it does unworded. The title, the
       accessible name and the placeholder move together or the box is announced as one thing
       and reads as another. */
    <Sheet title="Search and run" titleHidden onClose={onClose} place="top"
          onKeyDown={(event) => {
            /* The search box below bubbles its keys up to here, so this handler owns the
               same hazard as every other Enter-to-submit in the product: an IME — and macOS
               press-and-hold for accented characters — commits its candidate with Enter, and
               that keypress would navigate away mid-word. The arrows are safe either way;
               the guard sits above all three because the branch that matters is Enter. */
            if (event.nativeEvent.isComposing) return;
            if (event.key === "ArrowDown") {
              event.preventDefault();
              setCursor((c) => Math.min(c + 1, listed.length - 1));
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              setCursor((c) => Math.max(c - 1, 0));
            } else if (event.key === "Enter") {
              event.preventDefault();
              go(listed[clamped]);
            }
          }}>
          {/* NO `outline-none`: the focus ring is already correct and global (`index.css`
              `:focus-visible`), so there is deliberately no focus class here to replace it — an
              opt-out with nothing in its place leaves the most keyboard-driven control in the
              product with no visible focus at all.

              It stays hand-styled rather than becoming a `Field`: this is the sheet's own
              header — full-bleed, borderless, one rule under it — not a form field in a form,
              and it is already named by `aria-label` rather than by its placeholder. A
              rounded, surfaced `Field` box inset in the top of the dialog would be a different
              component drawn in the same place. */}
          <input ref={inputRef} autoFocus value={query}
            onChange={(event) => { setQuery(event.target.value); setCursor(0); }}
            placeholder="Search and run…"
            aria-label="search and run"
            className="bare-focus w-full bg-transparent px-4 py-3 text-ui text-fg
                       border-b border-line placeholder:text-fg-dimmer focus:border-brand" />
          <ul role="listbox" aria-label="commands" className="max-h-[46vh] overflow-y-auto py-1">
            {listed.length === 0 ? (
              <li className="px-4 py-3 text-xs text-fg-dim">
                Nothing called “{query}”. Try another word: every page, setting and verb can be
                found by name.
              </li>
            ) : listed.map((row, i) => (
              /* THE HEADING IS ITS OWN ITEM, and `role="presentation"`. Rendered inside the
                 `option` below, a block of text would sit inside the thing a screen reader
                 announces as one choice, so every first row of a group would read with the
                 section name pronounced as part of the option's name. A listbox may hold
                 non-option children; it may not hold options that are two things. */
              <Fragment key={row.id}>
              {heads.get(row.group) === row.id ? (
                <li role="presentation" className="text-meta font-semibold text-fg-dimmer
                                                   px-4 pt-2 pb-1">{row.group}</li>
              ) : null}
              <li role="option" aria-selected={i === clamped}>
                {/* `disabled` AND the sentence, never one without the other. The house rule
                    this screen shares with every lever: a control that quietly does nothing
                    is worse than a missing one, because it is read as evidence. */}
                <button type="button" onClick={() => go(row)} disabled={Boolean(row.why)}
                  onMouseEnter={() => setCursor(i)}
                  title={row.why ?? undefined}
                  className={`w-full text-left px-4 py-2 flex items-baseline gap-3
                              ${row.why ? "cursor-not-allowed opacity-60" : "cursor-pointer"}
                              ${i === clamped && !row.why
                                ? "bg-surface-2 text-fg" : "text-fg-dim"}`}>
                  <span className="text-sm shrink-0">{row.title}</span>
                  <span className="text-xs text-fg-dimmer truncate">
                    {row.why ?? row.hint}
                  </span>
                </button>
              </li>
              </Fragment>
            ))}
            {chats.failed ? <li role="presentation" className="px-4 py-2 text-xs text-stop">The chats could not be searched just now.</li> : null}
          </ul>
    </Sheet>
  );
}
