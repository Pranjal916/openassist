/* THE BROWSER SESSION, as state the dock renders.
 *
 * Browser automation is NOT built on the backend: no wire frame carries a session,
 * and this file invents none. The state exists so the dock (`surfaces/chat/BrowserDock`)
 * has ONE shape to render — and so a future producer (real wire frames, when the
 * capability lands) has one place to write. Until then the dock's live chrome can only
 * ever appear under the replay harness (`dev/replay/`), which is the session's only
 * producer. With no session the dock renders its honest "Planned" placeholder and
 * no live chrome exists anywhere.
 *
 * The shape mirrors the `browser-dock` section of the first UI prototype (removed for its personal sample data).
 */
import { createContext, useContext, useMemo, useReducer } from "react";
import type { ReactNode } from "react";

/** Where a narrated step stands: finished, the one the agent is on, or not reached. */
export type BrowserStepState = "done" | "live" | "todo";

export type BrowserStep = {
  n: number;
  text: string;
  state: BrowserStepState;
};

/** What the agent is doing with the viewport right now. */
export type BrowserRunState = "live" | "paused" | "takeover" | "closed";

export type BrowserSession = {
  /** Stable id for the session, so a future backend can reconcile runs. */
  id: string;
  title: string;
  subtitle: string;
  url: string;
  state: BrowserRunState;
  steps: BrowserStep[];
  /** The sensitive-form warning line, shown only when the session sets it. */
  watchBanner?: string;
  /** The viewport's page stand-in: a harness-supplied sketch of what the agent sees.
   *  Never a real page — only the replay harness sets this, and only under `?replay=`. */
  page?: { kicker: string; field: string; submit: string };
  /** The trust-boundary line — always the prototype's own words, never invented. */
  scopeChip: string;
  collapsed: boolean;
};

type Action =
  | { type: "session"; session: BrowserSession }
  | { type: "step"; n: number; state: BrowserStepState; text?: string }
  | { type: "addStep"; step: BrowserStep }
  | { type: "run"; state: BrowserRunState }
  | { type: "watch"; banner?: string }
  | { type: "collapse"; collapsed: boolean }
  | { type: "clear" };

/** Exported for the replay-harness test; the provider is the only production caller. */
export function reduce(session: BrowserSession | null, action: Action): BrowserSession | null {
  switch (action.type) {
    case "session":
      return action.session;
    case "clear":
      return null;
    case "collapse":
      return session ? { ...session, collapsed: action.collapsed } : session;
    case "run":
      return session ? { ...session, state: action.state } : session;
    case "watch":
      return session ? { ...session, watchBanner: action.banner } : session;
    case "step":
      return session
        ? {
            ...session,
            steps: session.steps.map((s) =>
              s.n === action.n
                ? { ...s, state: action.state, text: action.text ?? s.text }
                : s,
            ),
          }
        : session;
    case "addStep":
      return session ? { ...session, steps: [...session.steps, action.step] } : session;
  }
}

const Ctx = createContext<{
  session: BrowserSession | null;
  dispatch: React.Dispatch<Action>;
} | null>(null);

export function BrowserSessionProvider({ children }: { children: ReactNode }) {
  const [session, dispatch] = useReducer(reduce, null);
  const value = useMemo(() => ({ session, dispatch }), [session]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** The session and its dispatcher. `session` is `null` when there is none, and the inline
 *  dock then renders nothing. */
export function useBrowserSession() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useBrowserSession needs a BrowserSessionProvider above it");
  return ctx;
}
