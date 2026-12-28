/* What ⌘K can DO, as a list anything in the tree may add to.
 *
 * A `Command` is more than a destination: a sub-route can be reached by name, a verb can
 * exist, and a view can offer the one action that only makes sense while you are standing
 * on it. A mounted component calls `useCommandSource` and its rows are in the
 * palette for as long as it is on screen. That is what makes "switch the model" possible
 * without lifting the composer's state into the shell — the chat screen owns that choice, so
 * the chat screen is what offers it, and the verb is simply absent from a palette opened
 * somewhere it would mean nothing.
 *
 * `inert` RATHER THAN `enabled`: a control that cannot act says WHY, in a sentence, or it is a
 * control that quietly does nothing — which is worse than a missing one, because it is read
 * as evidence. `core/settings/store.py::Setting.inert` is the same field with the same
 * contract, called at read time for the same reason: whether a verb can act usually depends
 * on something other than the verb.
 *
 * NO `confirm`, DELIBERATELY, AND NOTHING HERE SPENDS. A palette verb that approves is a
 * chokepoint pressed blind: the whole value of the approvals queue is that you see what you
 * are agreeing to, and a row reading "approve the oldest" hands that away to save one click.
 * A verb that spends is the same hazard: Enter runs the highlighted row at once, so it would
 * spend on a typed name before any screen showed what it costs. So the field is absent
 * rather than declared and unused: an option nothing sets is a permission granted by nobody.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { report } from "../lib/clientError";

export type Command = {
  /** Stable, and unique across every source. The palette keys its rows, and the heading
   *  over each group, by it. */
  id: string;
  /** What the row says. A verb phrase for an action, the screen's name for a destination —
   *  the palette does not add a word of its own, so this is the whole label. */
  title: string;
  /** The heading this row sorts under. Free text: the palette prints each distinct group
   *  once, in first-appearance order, so the order sources register in is the order the
   *  sections read in. */
  group: string;
  /** One line under the title. The view registry's `blurb` for a destination. */
  hint?: string;
  /** Extra words that should MATCH this row without being printed on it — the old name of a
   *  renamed screen, the word the owner uses for it, the glyph of its hotkey. Searching for
   *  "events" has to still find the ledger. */
  keywords?: string;
  /** WHY THIS VERB CANNOT ACT RIGHT NOW, in a sentence, or null when it can. Called when
   *  the palette renders, never stored — see the header. */
  inert?: () => string | null;
  run: () => void;
};

type Source = { key: number; commands: Command[] };

type Registry = {
  all: Command[];
  add: (commands: Command[]) => number;
  remove: (key: number) => void;
};

/* The default is a real empty registry rather than a throw, so a component that offers
   commands can be rendered in isolation — a test harness, a Storybook-shaped one-off —
   without the shell around it. Offering a command nobody collects is inert, not broken. */
const Ctx = createContext<Registry>({ all: [], add: () => 0, remove: () => {} });

let seq = 0;

export function CommandProvider({ children }: { children: React.ReactNode }) {
  const [sources, setSources] = useState<Source[]>([]);

  const add = useCallback((commands: Command[]) => {
    const key = ++seq;
    setSources((was) => [...was, { key, commands }]);
    return key;
  }, []);
  const remove = useCallback((key: number) => {
    setSources((was) => was.filter((s) => s.key !== key));
  }, []);

  /* Registration order, flattened, and never re-sorted by title — which would interleave the
     verbs into the doors alphabetically and leave the empty palette reading as one long list
     of nouns.

     The shell registers first and a screen's own rows land at the end, which is the right way
     round for the reason it looks wrong: a contributed source can be a dozen rows — chat
     offers one per model — and putting those on top would push every door off the fold for
     anybody who opened the palette while a conversation was on screen. Typing is the primary
     path either way; what the empty box owes the reader is the shape of the whole surface,
     not the most specific corner of it. */
  const all = useMemo(() => sources.flatMap((s) => s.commands), [sources]);

  const value = useMemo(() => ({ all, add, remove }), [all, add, remove]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** Offer these commands for as long as this component is mounted.
 *
 *  `deps` rather than an identity check on the array, exactly like `useResource` and for
 *  the same reason: the natural call site builds its rows inline, so every render would be
 *  a new array and an identity check would re-register forever. The caller says what the
 *  rows actually depend on. */
export function useCommandSource(make: () => Command[], deps: React.DependencyList): void {
  const { add, remove } = useContext(Ctx);
  useEffect(() => {
    churned();
    const key = add(make());
    return () => remove(key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, add, remove]);
}

/** How many registrations in one window are absurd. A source re-registers when the facts behind its rows change (a run starts, a model list lands, the owner opens
 *  another chat), which is a handful of times a minute and thousands over a long session: so the ceiling is a RATE, and a count over the life of the page (which an
 *  honest hour of opening chats reached, and reported as a loop) is not one. A real loop does tens of thousands in four seconds. */
const CHURN_CEILING = 500;
const CHURN_WINDOW_MS = 5_000;
let churn = 0;
let windowStart = 0;
let reported = false;

/** Forget the counting: a test's seam, and nothing else calls it. */
export function resetChurn(): void { churn = 0; windowStart = 0; reported = false; }

/** THE ONE FAILURE THIS SEAM CAN HAVE, AND IT IS SILENT.
 *
 *  Registering writes to a context every consumer reads, so a source whose `deps` are not
 *  stable re-registers, which re-renders it, which re-registers. A fresh empty array built
 *  every render (`models.data?.data || []`) is enough: it ran tens of thousands of times in
 *  four seconds where the correct number is two.
 *
 *  Nothing sees it. React does not throw for a passive-effect loop, the frame rate does not
 *  move (the work yields), and the screen is correct throughout.
 *
 *  So the seam counts, and past a ceiling no honest caller reaches it says so ONCE — to the
 *  beacon, and to the console: a loop nothing can see is worse than a loud one. */
function churned(now = Date.now()): void {
  if (now - windowStart > CHURN_WINDOW_MS) { windowStart = now; churn = 0; }
  if (++churn <= CHURN_CEILING || reported) return;
  reported = true;
  const line = `a command source has registered ${churn} times — its \`deps\` are not `
    + `stable, so it is re-registering itself in a loop`;
  report({ kind: "render", where: "useCommandSource", message: line });
  console.error(line);
}

/** Every command on offer right now. */
export function useCommands(): Command[] {
  return useContext(Ctx).all;
}
