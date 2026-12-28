/* The connection, in words, on every screen — the content states that are true of the whole
 * page rather than of one fetch.
 *
 * `LinkState` is said in words here, never by colour alone: `connecting` and `degraded`
 * differing by hue is what the design forbids outright, and `down` is a state of its own.
 * When the server stops answering, the reader is told so here — not left to infer it from
 * whichever panel fetches next rendering the red box a 500 gets. "OpenAssist is not
 * answering" and "there is no data" are different screens, and on a self-hosted box that
 * restarts itself the first is the common one.
 *
 * NAMED FOR ITS SUBJECT. It is a sentence the shell says about the machine rather than about
 * the screen you are on, and `link` is already the vocabulary `lib/stream.tsx` uses for the
 * connection — a second word for it here would be a second name for one idea.
 *
 * OVER THE TOP OF THE CONTENT COLUMN, holding no room: a sticky strip of no height, so it never pushes the page down
 * on a slow load, and never sits over the chat composer at the foot (a `position: fixed` one did on a phone). It is
 * dismissible, so a page header under it is one tap from sight.
 *
 * DISMISSIBLE, per state. Dismissing `degraded` does not dismiss a later `down`: the
 * dismissal records WHICH state was dismissed, so a new state always arrives visible.
 *
 * IT APPEARS INSTANTLY. No fade, no slide, no `transition`, no `animate-*`. The motion budget
 * is a named list and "the connection changed state" is not on it; more to the point, a thing
 * that tells you the machine has stopped answering is the last element on this surface that
 * should spend 200ms arriving. The only timing anywhere near it is the opposite of an
 * animation — the grace (`GRACE_MS`) in `lib/stream.tsx` that stops it drawing at all for a connect
 * that is about to succeed.
 *
 * THE HUES. On this banner only `down` is drawn in `stop` and gets `role="alert"`.
 * `degraded` is never `signal`: amber means something is waiting on YOU, and a tab
 * reconnecting is waiting on nobody — the day that colour means two things is the day it
 * means neither. The states are told apart by their WORDS and their ROLE, never by colour
 * alone. `connecting` is neutral: nothing has failed yet.
 */
import { useState } from "react";
import { ago } from "../lib/format";
import { feedFailing, GRACE_MS, useBuildChange, useShownLink, type LinkState } from "../lib/stream";

/* THE RAIL'S VOCABULARY, OWNED HERE AND IMPORTED BY `RailFoot`, so the light in the corner
 * and the sentence in the banner cannot come to disagree about how many states there are.
 * A glyph and a word per state, and the words are what carry the meaning: a glyph in a
 * fallback font is a coin toss. Shape AND word — never hue alone. */
export const LINK_GLYPH: Record<LinkState, string> = {
  live: "●",         // ● filled: everything is arriving
  connecting: "○",   // ○ hollow: nothing yet, nothing wrong
  degraded: "◐",     // ◐ half: some of it, from a fallback
  down: "✕",         // ✕ crossed: nothing, and it has stopped trying to look fine
};

export const LINK_WORD: Record<LinkState, string> = {
  live: "live",
  connecting: "connecting",
  degraded: "degraded",
  down: "not answering",
};

/* THE HEADLINE IS THE ANSWER — the design's "lead with the answer", applied to a state
 * rather than to a card. `down` says what is true of the MACHINE ("OpenAssist is not
 * answering"); `degraded` says what is true of this TAB ("this tab stopped updating"),
 * because it usually is only this tab — a follower that lost its leader is degraded while
 * the window next to it is perfectly live, and telling somebody their machine is broken when
 * one of their tabs is stale would send them to a terminal for nothing.
 *
 * `live` is present and empty because a `Record<LinkState, …>` makes `tsc` enumerate every
 * state when one is added. The component returns before it is ever read. */
const HEADLINE: Record<LinkState, string> = {
  live: "",
  connecting: "Connecting to OpenAssist",
  degraded: "This tab stopped updating",
  down: "OpenAssist is not answering",
};

/** `down` says what is true of the MACHINE, and over a feed that fails while the server answers every reconnect it is not: the rail's word and the banner's headline are about the feed. */
export const linkWord = (state: LinkState, reason: string | null): string => (state === "down" && feedFailing(reason) ? "feed failing" : LINK_WORD[state]);
const linkHeadline = (state: LinkState, reason: string | null): string => (state === "down" && feedFailing(reason) ? "The live feed is failing" : HEADLINE[state]);

/** A NEW BUILD WHILE A TURN RUNS (`useBuildChange`): the tab reloads itself when the turn ends, and this one line says so first. */
function BuildChange() {
  return (
    <p role="status" data-testid="build-change"
      className="m-0 rounded-[10px] border border-line-hi bg-surface px-3 py-2 text-body leading-snug text-fg shadow-sm">
      A new version is ready · this tab reloads when the answer running here ends
    </p>
  );
}

export function LinkBanner() {
  const reloadOwed = useBuildChange();
  const notice = <LinkNotice />;
  return reloadOwed ? (
    <div className="sticky top-0 z-30 h-0">
      <div className="absolute inset-x-0 top-0 flex flex-col gap-2"><BuildChange />{notice}</div>
    </div>
  ) : notice;
}

function LinkNotice() {
  /* QUIET FIRST (`shownLink`, `QUIET_MS` in `lib/stream.tsx`): the first seconds of trouble draw what the link was before, so a stream the ladder has back in a moment draws nothing. */
  const { shown: state, reason: troubleReason, heardAt, changedAt, troubleSince, state: real } = useShownLink();
  const reason = state === real ? troubleReason : null;
  /* WHICH state was dismissed, not whether. A new state always arrives visible: the
     dismissal belongs to the sentence, not to the banner. */
  const [dismissed, setDismissed] = useState<LinkState | null>(null);

  // Silent when the connection is fine. A permanent "live" banner is furniture, and the
  // rail's light is where the resting state belongs.
  if (state === "live") return null;

  /* THE GRACE DRAWS NOTHING. Decided at render time from `changedAt` rather than by a
     timer in this file: `lib/stream.tsx` owns the clock and guarantees this component a
     render at the moment the grace expires. Only `connecting` gets the grace — `degraded`
     and `down` follow a failure, so neither can be the flicker this prevents. */
  if (state === "connecting" && Date.now() - (real === "connecting" ? changedAt : troubleSince ?? changedAt) < GRACE_MS) return null;
  if (dismissed === state) return null;

  const alarming = state === "down";

  /* WHEN IT LAST HEARD SOMETHING, in words rather than as a timestamp — a reader should not
     have to do date arithmetic to find out how bad this is. Only `down` carries it: the two
     `degraded` sentences already contain their own measurement ("no broadcast … for 12s",
     or the timeout's own "timed out after 20s"), and two clocks in one line is noise.
     `heardAt` is null when nothing has EVER arrived — a tab opened onto a machine that was
     already gone — which is a different and more useful sentence than "0s ago", and is the
     reason that field is nullable at all. */
  const clock = !alarming ? null
    : heardAt ? `last heard ${ago(heardAt)}`
    : "nothing has answered since this tab opened";
  const note = [clock, reason].filter(Boolean).join(" · ") || null;

  return (
    /* `role="alert"` for `down` and `role="status"` for the other two, which is the whole
       distinction the roles exist to make: alert interrupts, status waits its turn, and a
       tab reconnecting does not deserve to cut across whatever a screen reader was in the
       middle of saying. `key={state}` mounts a FRESH live region on every transition — a
       region whose role attribute merely mutates in place is announced unreliably across
       screen readers, and the state changes here are exactly the ones nobody may miss.

       `data-link` is how a driven test and a screenshot can name the state on sight without
       parsing the copy — the same reason `Failed` carries a testid: a state has to be
       findable by something only that state has. */
    <div className="sticky top-0 z-30 h-0">
    <div key={state} role={alarming ? "alert" : "status"}
      data-testid="link-banner" data-link={state}
      className={`absolute inset-x-0 top-0 flex items-center gap-2.5 rounded-[10px] border bg-surface px-3 py-2 shadow-sm
                  ${alarming ? "border-stop" : "border-line-hi"}`}>
      <span aria-hidden="true"
        className={`font-mono text-body leading-none ${alarming ? "text-stop" : "text-fg"}`}>
        {LINK_GLYPH[state]}
      </span>
      {/* ONE LINE on desktop, wrapping to two on a phone. The headline leads; the note
          follows in the same sentence rather than stacked beneath it, which keeps this a
          slim strip. */}
      <p className="m-0 min-w-0 flex-1 text-body leading-snug">
        <span className={alarming ? "text-stop" : "text-fg"}>{linkHeadline(state, reason)}</span>
        {note ? (
          <>
            {" · "}
            <span className="text-fg-dim">{note}</span>
          </>
        ) : null}
      </p>
      <button type="button" onClick={() => setDismissed(state)}
        aria-label="dismiss connection notice"
        className="shrink-0 cursor-pointer rounded-[6px] border-0 bg-transparent px-1.5 py-0.5
                   font-mono text-meta text-fg-dim hover:text-fg hover:bg-surface-3">
        ✕
      </button>
    </div>
    </div>
  );
}
