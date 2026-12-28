/* Under an answer, what the owner's question asked of memory that is theirs to do, read off their words as the console reads them before the turn
 * (`core/memory/domain/asks.py`, which tells the turn the same):
 *  - "tidy my memory" gets Tidy memory now right here, the Memory page's own control (`kernel/ui/TidyNow.tsx`): one tap shows the plan, Tidy up makes it, then it says
 *    in a line each what changed, with one Undo. A turn never rewrites memory in bulk; a block edit of MEMORY.md is refused before any card.
 *  - a fact saved by a turn whose question named MEMORY.md says that MEMORY.md is the owner's own file, edited on the Memory page, and offers Add to
 *    MEMORY.md: the tap is the owner's yes, and copies the saved line under the head's `## Pinned` (`POST /memory/claims/{id}/pin`, which keeps its
 *    label: a line built from a page stays marked so). No turn writes MEMORY.md, so the fact is kept in the notes meanwhile. */
import { useState } from "react";
import { Link } from "react-router-dom";

import type { Claim } from "../../contract/wire";
import { api, ApiError } from "../../kernel/lib/api";
import { errorText } from "../../kernel/ui/feedback";
import { TidyNow } from "../../kernel/ui/TidyNow";

import { useSaved } from "./MemorySaved";

/** "tidy up my memory", "clean up memory", "dedupe my memories"; never a memory card or a memory leak (`asks._TIDY`). */
const TIDY = /\b(?:(?:tidy|clean|sort)(?:\s+up)?|declutter|de-?dup(?:e|licate)|consolidate)\s+(?:up\s+)?(?:my\s+|the\s+|your\s+)?memor(?:y|ies)\b(?!\s*(?:card|stick|chip|module|leak|usage|use|footprint)s?\b)/i;
/** A verb of keeping, then MEMORY.md as where it goes, in one sentence (`asks._HEAD`). */
const HEAD = /\b(?:save|add|put|write|store|keep|remember|note|record|pin|file|copy|move)\b[^.!?\n]*?\b(?:to|in|into|on)\s+(?:my\s+|the\s+|your\s+)?memory\.md\b/i;

export const asksToTidy = (text: string): boolean => TIDY.test(text);
export const namesMemoryMd = (text: string): boolean => HEAD.test(text);

export const ASKS = {
  tidy: "Tidying memory is yours to start, here or on the",
  page: "Memory page",
  tidyAfter: ": it merges repeats and retires what is out of date, and every change can be undone.",
  head: "MEMORY.md is yours to edit on the",
  headAfter: ", so this was saved to your notes.",
  add: "Add to MEMORY.md", adding: "Adding…", added: "Added to MEMORY.md.", there: "It is in MEMORY.md already.",
  undo: "Undo", undone: "Taken back out of MEMORY.md.", lost: "That line is no longer in memory to add.",
  stuck: "A later change touched MEMORY.md, so this cannot be taken back on its own.",
} as const;

const LINK_BUTTON = "cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline disabled:cursor-default disabled:no-underline";

export function MemoryAsks({ asked, traceId }: { asked?: string | null; traceId?: string | null }) {
  const { row, reread } = useSaved(traceId);
  if (!asked) return null;
  const saved = row && !row.reverted && Array.isArray(row.added) && row.added.length > 0 ? String(row.added[0]) : null;
  return (
    <>
      {asksToTidy(asked) ? (
        <div data-testid="tidy-here" className="m-0 mt-1 grid justify-items-start gap-1 text-meta text-fg-dimmer">
          <p className="m-0">{ASKS.tidy} <Link to="/memory">{ASKS.page}</Link>{ASKS.tidyAfter}</p>
          <TidyNow changed={reread} left />
        </div>
      ) : null}
      {saved && namesMemoryMd(asked) ? <AddToHead key={saved} text={saved} /> : null}
    </>
  );
}

type State = { kind: "idle" | "busy" | "there" | "undone" } | { kind: "added"; trace: string | null } | { kind: "failed"; why: string };

function AddToHead({ text }: { text: string }) {
  const [state, setState] = useState<State>({ kind: "idle" });

  async function add() {
    setState({ kind: "busy" });
    try {
      /* THE SAVED LINE BY ITS WORDS: the reply's row names what it put in, and the claim is today's newest with exactly those words. */
      const page = await api<{ claims: Claim[] }>(`/memory/claims?${new URLSearchParams({ view: "recent", q: text, limit: "100" })}`);
      const same = (Array.isArray(page?.claims) ? page.claims : []).filter((c) => c.text === text);
      if (same.some((c) => c.kind === "head")) { setState({ kind: "there" }); return; }
      const claim = same[0];
      if (!claim) { setState({ kind: "failed", why: ASKS.lost }); return; }
      const done = await api<{ trace_id: string | null }>(`/memory/claims/${encodeURIComponent(claim.id)}/pin`, { method: "POST" });
      setState(done.trace_id ? { kind: "added", trace: done.trace_id } : { kind: "there" });
    } catch (e) {
      setState({ kind: "failed", why: errorText(e) });
    }
  }

  async function undo(trace: string) {
    setState({ kind: "busy" });
    try {
      await api(`/memory/changes/${encodeURIComponent(trace)}/revert`, { method: "POST" });
      setState({ kind: "undone" });
    } catch (e) {
      setState({ kind: "failed", why: e instanceof ApiError && e.status === 409 ? ASKS.stuck : errorText(e) });
    }
  }

  return (
    <p data-testid="memory-head" className="m-0 mt-1 text-meta text-fg-dimmer [overflow-wrap:anywhere]">
      {ASKS.head} <Link to="/memory/notes">{ASKS.page}</Link>{ASKS.headAfter}{" "}
      {state.kind === "idle" || state.kind === "busy" || state.kind === "failed" || state.kind === "undone" ? (
        <button type="button" onClick={() => void add()} disabled={state.kind === "busy"} className={LINK_BUTTON}>
          {state.kind === "busy" ? ASKS.adding : ASKS.add}
        </button>
      ) : null}
      {state.kind === "added" ? <>{ASKS.added}{state.trace ? <> <button type="button" onClick={() => void undo(state.trace!)} className={LINK_BUTTON}>{ASKS.undo}</button></> : null}</> : null}
      {state.kind === "there" ? ASKS.there : null}
      {state.kind === "undone" ? <span className="ml-2">{ASKS.undone}</span> : null}
      {state.kind === "failed" ? <span role="alert" className="ml-2 text-stop">{state.why}</span> : null}
    </p>
  );
}
