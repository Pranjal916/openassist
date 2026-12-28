/* THE REPLAY HOST (dev only).
 *
 * Mounted by `Chat.tsx` when the URL carries `?replay=<scenario>`. It mints one turn
 * in the real `TurnStore` — the same shape `useChatTurn`'s `send()` mints — and feeds
 * the scenario's canned frames through the SAME `applyFrame` reducer and the SAME
 * `turnSink` the backend's stream uses. The turn then renders through the REAL
 * `Thread` and the REAL `ApprovalSheet`: what a screenshot shows is what the
 * production components draw for those frames, not a second rendering of them.
 *
 * Browser choreography (`scenario.browser`) dispatches into the real
 * `BrowserSessionProvider`, so the dock's live chrome is exercised too. Approval taps
 * flow through the real `ApprovalCard` (the decide POST is answered by the dev-only
 * shim in `kernel/lib/api.ts`) and the tap's verb selects the scenario's resume leg.
 *
 * No model keys, no network, no backend. Not reachable in production: `Chat.tsx`
 * only mounts this when `import.meta.env.DEV` and the param is present.
 */
import { useEffect, useRef, useState } from "react";
import { applyFrame } from "../../kernel/lib/chatframes";
import { useTurnStore } from "../../kernel/lib/TurnStore";
import { turnSink } from "../../kernel/lib/useChatTurn";
import { promptStep } from "../../kernel/lib/tracesteps";
import { useBrowserSession } from "../../kernel/lib/browserSession";
import type { Turn } from "../../kernel/lib/turntypes";
import type { Verb } from "../../kernel/shell/decisionRecords";
import { Thread } from "../../surfaces/chat/Thread";
import { ChatModeContext, useChatMode } from "../../surfaces/chat/modes";
import type { PermissionMode } from "../../contract/wire";
import { ApprovalSheet } from "../../surfaces/chat/ApprovalSheet";
import { scenarioNamed, type BrowserScriptStep, type ReplayFrame, type ReplayScenario } from "./scenarios";

const FRAME_MS = 350;

export function ReplayHost({ name, onMode }: {
  name: string;
  /** Tells the page the scenario's mode, so the header chip and the Mode control wear it. */
  onMode?: (mode: PermissionMode) => void;
}) {
  const scenario = scenarioNamed(name);
  const outer = useChatMode();
  const { turns, setTurns } = useTurnStore();
  const { dispatch: browserDispatch } = useBrowserSession();
  const keyRef = useRef<number>(0);
  const queueRef = useRef<ReplayFrame[]>([]);
  const fedRef = useRef(0);
  const [fed, setFed] = useState(0);
  const [held, setHeld] = useState(false);
  const [done, setDone] = useState(false);
  const scenarioRef = useRef<ReplayScenario | null>(null);

  const turn: Turn | undefined = turns.find((t) => t.key === keyRef.current);

  // Mint the turn and arm the queue, once per scenario.
  useEffect(() => {
    if (!scenario || scenarioRef.current === scenario) return;
    scenarioRef.current = scenario;
    onMode?.(scenario.mode ?? "accept_edits");
    const key = Date.now();
    keyRef.current = key;
    fedRef.current = 0;
    queueRef.current = [...scenario.frames];
    setFed(0);
    setHeld(false);
    setDone(false);
    browserDispatch({ type: "clear" });
    setTurns((prev) => [
      ...prev,
      {
        key, session: "replay", prompt: scenario.prompt, output: "", trace: [],
        state: "running", approvals: [], spent: 0, startedMs: Date.now(),
        thinking: [], steps: [promptStep(scenario.prompt, Date.now())],
      },
    ]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenario]);

  // Feed one frame per tick; browser steps ride the frame index.
  useEffect(() => {
    if (!scenario || held || done) return;
    // `window.setInterval`, not the bare global — the same idiom `stream.tsx` and
    // `Thinking.tsx` use: the rule bans polling on a timer, and this
    // interval fetches nothing.
    const timer = window.setInterval(() => {
      const next = queueRef.current.shift();
      if (!next) {
        setDone(true);
        clearInterval(timer);
        return;
      }
      const into = turnSink(setTurns, keyRef.current);
      if (next.kind === "patch") {
        setTurns((prev) => prev.map((t) => (t.key === keyRef.current ? { ...t, ...next.patch } : t)));
        fedRef.current += 1;
        setFed(fedRef.current);
        return;
      }
      /* The two members `turnSink` does not carry stay at the call site, the same
         composition `useChatTurn`'s own reattach paths use: the harness spends nothing
         real and has no live trace to remember. */
      applyFrame(next.kind, next.frame, { ...into, addCost: () => {}, rememberTrace: () => {} });
      const at = fedRef.current;
      for (const step of scenario.browser ?? []) {
        if (step.at === at) applyBrowserStep(step);
      }
      fedRef.current = at + 1;
      setFed(at + 1);
      if (scenario.holdAfter !== undefined && at + 1 >= scenario.holdAfter
          && queueRef.current.length > 0) {
        setHeld(true);
      }
    }, FRAME_MS);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenario, held, done]);

  function applyBrowserStep(step: BrowserScriptStep) {
    switch (step.action) {
      case "session":
        browserDispatch({ type: "session", session: step.session });
        break;
      case "step":
        browserDispatch({ type: "step", n: step.n, state: step.state, text: step.text });
        break;
      case "run":
        browserDispatch({ type: "run", state: step.state });
        break;
      case "watch":
        browserDispatch({ type: "watch", banner: step.banner });
        break;
    }
  }

  function onApprovalDecided(_traceId: string, verb: Verb) {
    const legs = scenarioRef.current?.resume;
    if (!legs) return;
    // A denied tool call is reported and skipped, and the run resumes past it — the
    // real decide route's behaviour (`apiv1/approvals.py`), not a failed turn.
    queueRef.current = [...(verb === "deny" ? legs.deny : legs.approve)];
    setDone(false);
    setHeld(false);
  }

  /* THE PLAN CARD'S VERBS, as the harness plays them: Approve runs on inside the plan, Change
     shows the revised plan (the draft goes to the composer through the page's own context),
     Reject ends the turn with nothing run. */
  function playPlan(leg: "approve" | "reject") {
    const legs = scenarioRef.current?.plan;
    if (!legs) return;
    setTurns((prev) => prev.map((t) => (t.key === keyRef.current
      ? { ...t, state: "running" as const, spec: undefined } : t)));
    queueRef.current = [...legs[leg]];
    setDone(false);
    setHeld(false);
  }
  const planContext = {
    ...outer,
    mode: scenario?.mode ?? outer.mode,
    onRejectPlan: async () => { playPlan("reject"); return true; },
  };

  function reset() {
    const sc = scenarioRef.current;
    if (!sc) return;
    const oldKey = keyRef.current;
    const key = Date.now();
    keyRef.current = key;
    fedRef.current = 0;
    queueRef.current = [...sc.frames];
    setFed(0);
    setHeld(false);
    setDone(false);
    browserDispatch({ type: "clear" });
    setTurns((prev) => [
      ...prev.filter((t) => t.key !== oldKey),
      {
        key, session: "replay", prompt: sc.prompt, output: "", trace: [],
        state: "running", approvals: [], spent: 0, startedMs: Date.now(),
        thinking: [], steps: [promptStep(sc.prompt, Date.now())],
      },
    ]);
  }

  if (!scenario) {
    return (
      <div className="grid flex-1 place-items-center p-8">
        <p className="font-mono text-[0.75rem] text-fg-dim">
          Unknown replay scenario “{name}”.
        </p>
      </div>
    );
  }

  const total = fed + queueRef.current.length;

  return (
    <ChatModeContext.Provider value={planContext}>
      <div data-testid="replay-banner"
        className="flex shrink-0 items-center gap-3 border-b border-dashed border-line
                   bg-surface-2 px-3.5 py-1.5 font-mono text-[0.6875rem] text-fg-dim">
        <span className="rounded bg-surface-3 px-1.5 py-0.5 text-[0.625rem] font-semibold
                         uppercase tracking-[0.08em] text-fg-dim">
          Replay
        </span>
        <span className="truncate">{scenario.label}</span>
        <span className="ml-auto shrink-0 tnum">
          {fed}/{total} frames
        </span>
        {held ? (
          <button type="button" onClick={() => setHeld(false)}
            className="shrink-0 cursor-pointer rounded border border-line-hi bg-surface
                       px-2 py-0.5 text-fg hover:bg-surface-3">
            Continue
          </button>
        ) : null}
        <button type="button" onClick={reset} data-testid="replay-reset"
          className="shrink-0 cursor-pointer rounded border border-line-hi bg-surface
                     px-2 py-0.5 text-fg hover:bg-surface-3">
          Reset
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <Thread messages={[]} turns={turn ? [turn] : []} busy={turn?.state === "running"}
          onSend={(_text, opts) => { if (opts && "planApproved" in opts) playPlan("approve"); }}
          onRetry={() => {}} pinned onPinnedChange={() => {}} fill />
      </div>
      <ApprovalSheet messages={[]} turns={turn ? [turn] : []}
        onApprovalDecided={onApprovalDecided} />
    </ChatModeContext.Provider>
  );
}
