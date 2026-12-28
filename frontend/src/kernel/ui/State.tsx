/* The states a screen must draw before it ships: eleven of them, and this file draws eight.
 * The other three are states of the connection rather than of the data and live in the shell,
 * because they are true of the whole page and not of one fetch.
 *
 *   1 first run   nothing has ever been here — say what to do
 *   2 empty       there was, there isn't now
 *   3 filtered    your filter did this — offer to clear it
 *   4 loading     a skeleton at the real row height, never a spinner
 *   5 waiting     on a human
 *   6 failed      with what broke downstream
 *   7 refused     a rule working, not an error
 *   8 stale       last read five days ago, said in words
 *   9 connecting  ·  10 degraded  ·  11 down   → the shell
 *
 * `<Loaded>` is the rule as a component: you hand it a Resource and a render function, and
 * there is no way to reach the render function without the other states having been
 * considered. The kinds are a union rather than a set of booleans because they are mutually
 * exclusive by construction. */
import { useContext, type ReactNode } from "react";

import { ago } from "../lib/format";
import type { Resource } from "../lib/useResource";
import { ArtContext, Illustration } from "./Illustration";
import { Reading } from "./Thinking";

/** The shapes a skeleton can hold, so it is the size of what is coming and nothing relays out
 *  when the rows arrive. */
/* The height is inline, not a utility class: `.skeleton` in index.css declares `height: 0.9rem`
   outside Tailwind's layers, so `h-8` on the same element loses silently. An inline style
   cannot lose that argument. In `rem`, so a loading list still tracks the reader's text size. */
const SHAPE = {
  text: { h: "0.9rem", gap: "gap-2" },
  row: { h: "2rem", gap: "gap-px" },
  card: { h: "6rem", gap: "gap-gap" },
  table: { h: "1.5rem", gap: "gap-px" },
  chart: { h: "8rem", gap: "gap-2" },
} as const;
export type SkeletonShape = keyof typeof SHAPE;

export function Skeleton({ lines = 3, shape = "text", says }: {
  lines?: number;
  /** What is coming. `row` and `table` hold a list's real row height so nothing jumps; `card`
   *  and `chart` hold a block. */
  shape?: SkeletonShape;
  /** A quiet line under the blocks that says what is being read ("Reading the vault…"): a read that takes seconds
   *  would otherwise look like an empty page, since a pale block is not a word. */
  says?: string;
}) {
  const widths = ["100%", "72%", "48%", "84%", "60%"];
  const { h, gap } = SHAPE[shape];
  const varied = shape === "text";
  const blocks = (
    <div className={`flex flex-col ${gap} py-2`} aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className="skeleton"
          style={{ height: h, ...(varied ? { maxWidth: widths[i % widths.length] } : {}) }} />
      ))}
    </div>
  );
  return says ? <>{blocks}<Reading>{says}</Reading></> : blocks;
}

export type EmptyKind = "first-run" | "empty" | "filtered" | "waiting" | "stale";

/* The eyebrow is the classification and the title is the sentence, so a reader learns which
   state they are looking at without inferring it from the wording. Only `waiting` wears a hue:
   amber means something is waiting on you and nothing else is ever amber. `filtered` is not a
   fault: you did it, and one click undoes it. */
const SAID: Record<EmptyKind, { eyebrow: string; tone: string }> = {
  "first-run": { eyebrow: "nothing here yet", tone: "text-fg-dimmer" },
  /* No eyebrow: the title already says it is empty, and a lone "Empty" above it was read as a stray label. */
  empty: { eyebrow: "", tone: "text-fg-dimmer" },
  filtered: { eyebrow: "filtered", tone: "text-fg-dimmer" },
  waiting: { eyebrow: "waiting on you", tone: "text-signal" },
  stale: { eyebrow: "stale", tone: "text-fg-dimmer" },
};

/** An empty screen is an invitation, not a shrug: centred, with the sentence given room and
 *  one clear action under it. Left-aligned small grey prose reads as a fragment of a page that
 *  failed to load, and those are the two states a reader most needs kept apart. */
export function Empty({ kind = "empty", title, hint, action, onClear, lastReadMs }: {
  kind?: EmptyKind;
  title: string;
  hint?: string;
  action?: ReactNode;
  /** `filtered` only, and required there in spirit: a filter that hid everything and does not
   *  offer to lift itself is a dead end. If you have no way to clear it, the state is `empty`. */
  onClear?: () => void;
  /** `stale` only. Rendered in words ("last read 5 days ago"), never as a timestamp: a reader
   *  should not have to do date arithmetic to decide whether to trust a number. */
  lastReadMs?: number;
}) {
  const said = SAID[kind];
  const art = useContext(ArtContext);
  return (
    <div className="py-10 px-4 flex flex-col items-center text-center">
      {/* The door's scene on a first run only: an invitation. A filter that hid everything is not a moment for a picture. */}
      {kind === "first-run" ? <Illustration art={art} className="mb-4" /> : null}
      {said.eyebrow ? (
        <div className={`text-meta font-semibold mb-2 first-letter:uppercase ${said.tone}`}>
          {said.eyebrow}
        </div>
      ) : null}
      <h3 className="text-lead font-semibold text-fg text-balance max-w-[34ch]">{title}</h3>
      {hint ? (
        <p className="text-body text-fg-dim mt-2 max-w-[52ch] text-pretty">{hint}</p>
      ) : null}
      {kind === "stale" && lastReadMs ? (
        <p className="text-meta text-fg-dimmer mt-2">last read {ago(lastReadMs)}</p>
      ) : null}
      {kind === "filtered" && onClear ? (
        <button type="button" onClick={onClear}
          className="mt-5 text-meta px-2 py-1 rounded-sm border border-line
                     text-fg-dim hover:text-fg hover:bg-surface-2 cursor-pointer">
          clear the filter
        </button>
      ) : null}
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}

/** A refusal is not a failure. A rule that stopped something did its job and a fetch that
 *  broke did not; rendering both as the same red `role="alert"` box teaches a reader to
 *  discount the red box, which must keep its meaning.
 *
 *  `failed` is `stop` and announces itself. `refused` is quiet, is not an alert, and names the
 *  rule instead of offering a retry, because a button that cannot succeed is worse than none. */
export type FaultKind = "failed" | "refused";

export function Failed({ error, retry, kind = "failed", downstream, rule, read }: {
  error: string;
  retry?: () => void;
  kind?: FaultKind;
  /** What was being read ("your plugins"): the failure then says "Could not read <what>: <why>" in
   *  place of the generic headline, with a plain Retry. */
  read?: string;
  /** What broke downstream: a failure names what it took with it, which tells the owner
   *  whether to care right now. */
  downstream?: { name: string; detail?: string };
  /** `refused` only: the rule that did this, named. A refusal whose rule is not named is
   *  indistinguishable from a bug, which is how a working guard gets filed as one. */
  rule?: string;
}) {
  const refused = kind === "refused";
  const reading = Boolean(read) && !refused;
  return (
    <div className="py-6" role={refused ? undefined : "alert"}
      data-testid={refused ? "refused" : "failed-to-load"}>
      {reading ? null : (
        <h3 className={`text-meta mb-1 ${refused ? "text-fg-dim" : "text-stop"}`}>
          {refused ? "a rule stopped this" : "that did not load"}
        </h3>
      )}
      {/* The server's sentence, not a status code. */}
      <p className={`max-w-[62ch] text-body ${reading ? "text-stop" : "text-fg-dim"}`}>
        {reading ? `Could not read ${read}: ${error}` : error}
      </p>
      {refused && rule ? (
        <p className="text-meta text-fg-dimmer mt-2">{rule}</p>
      ) : null}
      {downstream ? (
        <p className="text-body text-fg-dim mt-3 max-w-[62ch]">
          <span className="text-fg">{downstream.name}</span>
          {downstream.detail ? ` — ${downstream.detail}` : " depends on this."}
        </p>
      ) : null}
      {retry && !refused ? (
        <button type="button" onClick={retry}
          className="mt-3 text-meta px-2 py-1 rounded-sm border border-line
                     text-fg-dim hover:text-fg hover:border-line-hi cursor-pointer">
          {reading ? "Retry" : "try again"}
        </button>
      ) : null}
    </div>
  );
}

type Blurb = { title: string; hint?: string; action?: ReactNode };

type LoadedProps<T> = {
  resource: Resource<T>;
  children: (data: T) => ReactNode;
  isEmpty?: (data: T) => boolean;
  empty?: Blurb;
  /** What to say when the server answers 404 — "no such run", "no such note". Falls back
   *  to `empty`, then to a generic line. Never the red box: see `Resource.notFound`. */
  missing?: Blurb;
  /** Nothing has ever been here, as opposed to "there was and there isn't". Only the caller
   *  knows which. */
  firstRun?: boolean;
  /** A filter is active, so a blank result is the filter's doing and not the data's. Pass
   *  `onClear` with it so the state offers to lift itself. */
  filtered?: boolean;
  onClear?: () => void;
  skeleton?: number;
  /** What is coming, so the skeleton stands on the ground the content will. */
  skeletonShape?: SkeletonShape;
  /** What is being read, so a failure says "Could not read <what>: <why>" with a Retry. */
  read?: string;
  /** Say the first read in words under the skeleton ("Reading the vault…"), for a read that can take seconds. */
  says?: string;
  /** Hold the whole grid row in every state, not only on success: inside a `Grid`, a
   *  replacement that forgets this renders in a single narrow track. */
  full?: boolean;
};

export function Loaded<T>({
  resource, children, isEmpty, empty, missing, firstRun, filtered, onClear,
  skeleton = 3, skeletonShape, read, says, full,
}: LoadedProps<T>) {
  const { data, error, notFound, loading, first, reload } = resource;
  const held = (node: ReactNode) => full
    ? <div style={{ gridColumn: "1 / -1" }}>{node}</div>
    : node;

  // Only the first load blanks the screen. A refetch triggered by the stream keeps the current
  // render up: the owner is reading it, and a flash of skeleton on every unrelated event is
  // worse than slightly stale data.
  if (first && loading) return held(<Skeleton lines={skeleton} shape={skeletonShape} says={says} />);
  // A 404 before the generic failure, because it is not one: an id that does not exist is an
  // answer, and a calm sentence is more use than a red alert with a retry that cannot succeed.
  if (notFound) {
    const said = missing ?? empty;
    return held(<Empty title={said?.title ?? "not found"}
      hint={said?.hint ?? "Whatever this link pointed at is not in this instance."}
      action={said?.action} />);
  }
  if (error) return held(<Failed error={error} retry={reload} read={read} />);
  if (data === null) return held(<Skeleton lines={skeleton} shape={skeletonShape} says={says} />);

  const blank = isEmpty ? isEmpty(data) : Array.isArray(data) && data.length === 0;
  if (blank) {
    /* The order is the meaning. A filter beats a first run: "nothing has ever been here" over
       an active filter is false, in the direction that makes a person stop looking. */
    const kind: EmptyKind = filtered ? "filtered" : firstRun ? "first-run" : "empty";
    return held(<Empty kind={kind} onClear={onClear}
      title={empty?.title ?? (filtered ? "Nothing matches that." : "nothing here yet")}
      hint={empty?.hint} action={empty?.action} />);
  }

  return <>{children(data)}</>;
}
