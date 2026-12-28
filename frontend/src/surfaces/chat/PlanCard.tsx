/* THE PLAN CARD: what Plan mode holds a turn on, drawn as the prototype's `plan` article. A header (the request, and that the plan is
 * waiting for you), the model's numbered steps each with the tools it would call and, where it will need your tap, the reason it asks,
 * and a footer of Accept plan, Edit and Reject. Nothing has run, and closing the tab leaves it held (`needs_spec` is the pause Plan mode makes).
 *
 * WHAT ACCEPT SENDS IS WHAT THE CARD SHOWED: the words come from the server with the pause (`spec_prompt`), saying the plan
 * is approved, so the run that follows is the one the plan allowed. A tool on a step is the model's own claim, kept only where the
 * server found it among the tools the turn is offered; it grants nothing: a write still asks, one by one.
 */
import { useCallback, useState } from "react";

import { Icon } from "../../kernel/ui/Icon";
import { Tag } from "../../kernel/ui/Tag";
import type { TaskSpecView } from "../../kernel/lib/turntypes";
import { pluginOf } from "../../kernel/lib/pluginName";
import { plainWire } from "../../kernel/lib/words";

import { useChatMode } from "./modes";

export type CardProps = {
  spec: TaskSpecView;
  /** Exactly what accepting will send — composed server-side, never rebuilt here. */
  prompt: string;
  /** The question this plan belongs to. Sending REPLACES it, so the held turn leaves the transcript instead of sitting above its own
   *  answer as a second question about the same thing. */
  replaces?: number;
  /** `planApproved` is the plan card's Approve: the words go back as they are AND say the plan is approved, so the run that follows is the
   *  one the plan allowed. */
  onSend: (text: string, opts: { replaces?: number; planApproved?: boolean }) => void;
};

/** The plan's numbered steps when the model wrote none: the goal's own lines (a numbered list is unnumbered first). A one-line goal is a
 *  one-step plan. */
export function planSteps(spec: TaskSpecView, prompt: string): string[] {
  const goal = (spec.goal || prompt).split("\n")
    .map((line) => line.replace(/^\s*(?:\d+[.)]|[-*•])\s*/, "").trim()).filter(Boolean);
  return goal;
}

type Step = { text: string; asks?: string; tools?: string[] };

/** The model's own steps; the goal's lines, with no tools and no asks, when it wrote none. */
const stepsOf = (spec: TaskSpecView, prompt: string): { steps: Step[]; written: boolean } => spec.steps?.length
  ? { steps: spec.steps, written: true }
  : { steps: planSteps(spec, prompt).map((text) => ({ text })), written: false };

/** Tools as the page draws them: `mcp__files__list_items` is `files.list_items`, and the next of the same plugin's is its bare
 *  name ("files.list_items, get_item"). A built-in tool is its own name. */
export function toolsTag(names: readonly string[]): string {
  let last: string | null = null;
  return names.map((name) => {
    const plugin = pluginOf(name);
    if (!plugin) { last = null; return name; }
    const bare = name.slice(`mcp__${plugin}__`.length);
    const out = plugin === last ? bare : `${plugin}.${bare}`;
    last = plugin;
    return out;
  }).join(", ");
}

/** The header's name for the plan: the request's first line, cut to a title's length. */
const titleOf = (spec: TaskSpecView, prompt: string): string => {
  const line = (spec.goal || prompt).split("\n").map((l) => l.trim()).find(Boolean) ?? "";
  return line.length > 60 ? `${line.slice(0, 59).trimEnd()}…` : line;
};

/** A step's tag, in the prototype's mono: its tools on a neutral plate, and the reason it asks on the amber one. It WRAPS: a tag with a
 *  long reason or a long list of tools grows taller instead of squeezing the step's words or being cut at the card's edge. */
function StepTag({ tone, testId, children }: { tone?: "signal"; testId: string; children: string }) {
  return (
    <span data-testid={testId} className={`inline-flex min-h-5.5 max-w-full items-center rounded-sm px-2 py-0.5 font-mono text-meta font-medium [overflow-wrap:anywhere] ${
      tone === "signal" ? "bg-signal-soft text-signal" : "bg-surface-3 text-fg-dim"}`}>{children}</span>
  );
}

const BUTTON = "inline-flex h-7 pointer-coarse:h-11 cursor-pointer items-center justify-center gap-1.5 rounded-in border px-2.5 text-body font-[550]";
const PRIMARY = `${BUTTON} border-brand bg-brand text-brand-ink hover:bg-brand-2 hover:border-brand-2`;
const LINE = `${BUTTON} border-line-hi bg-surface text-fg hover:bg-surface-2`;
const GHOST = `${BUTTON} border-transparent bg-transparent text-fg-dim hover:bg-surface-3 hover:text-fg`;

export function PlanCard({ spec, prompt, replaces, onSend }: CardProps) {
  const { onChangePlan, onRejectPlan } = useChatMode();
  const [rejected, setRejected] = useState(false);
  const [refused, setRefused] = useState(false);
  const { steps, written } = stepsOf(spec, prompt);
  const accept = useCallback(
    () => onSend(prompt, { replaces, planApproved: true }), [onSend, prompt, replaces]);
  /* THE LINE WAITS FOR THE CANCEL: the card says "rejected" only once the server took it, and a
     cancel that throws, or answers nothing, is a refusal like any other — the card stays and says so. */
  const reject = useCallback(() => {
    setRefused(false);
    void Promise.resolve(onRejectPlan?.()).then((landed) => {
      if (landed === true) setRejected(true); else setRefused(true);
    }).catch(() => setRefused(true));
  }, [onRejectPlan]);
  return (
    <article aria-label="Plan" data-testid="plan-card" style={{ boxShadow: "var(--shadow-2)" }}
      className="@container mt-3 mb-1 overflow-hidden rounded-l bg-surface">
      <div className="flex items-center gap-2.5 border-b border-line px-4 py-3 text-body">
        <span className="text-fg-dimmer"><Icon name="plan" size={15} /></span>
        <b className="min-w-0 truncate text-ui font-[650] text-fg">Plan: {titleOf(spec, prompt)}</b>
        <span className="ml-auto shrink-0">{rejected ? <Tag tone="stop">Rejected</Tag> : <Tag tone="signal">Waiting for you</Tag>}</span>
      </div>
      <ol className="m-0 list-none py-1.5 pl-0">
        {steps.map((step, i) => (
          <li key={i} className="grid grid-cols-[1.625rem_minmax(0,1fr)_fit-content(40%)] items-start gap-x-2.5 gap-y-1.5 px-4 py-2.5 text-ui @max-[34rem]:grid-cols-[1.625rem_1fr]">
            <span aria-hidden="true" className="grid size-5.5 place-items-center rounded-full bg-surface-3 text-meta font-bold text-fg-dim tnum">
              {i + 1}
            </span>
            <span data-testid="step-text" className="min-w-0 font-[550] text-fg">{plainWire(step.text)}</span>
            <span className="flex flex-wrap justify-end gap-1.5 @max-[34rem]:col-start-2 @max-[34rem]:justify-start">
              {step.tools?.length ? <StepTag testId="step-tools">{toolsTag(step.tools)}</StepTag> : null}
              {step.asks ? <StepTag tone="signal" testId="step-asks">{`asks you · ${step.asks}`}</StepTag> : null}
            </span>
          </li>
        ))}
      </ol>
      {written ? null : <p className="m-0 px-4 pb-3 text-body text-fg-dimmer">
        The plan could not be written, so this shows your request.</p>}
      <div className="flex flex-wrap items-center gap-2 border-t border-line bg-surface-2 px-4 py-3">
        {rejected ? (
          <span role="status" data-testid="plan-rejected" className="text-body text-fg-dim">Nothing ran.</span>
        ) : (
          <>
            <button type="button" className={PRIMARY} onClick={accept}>Accept plan</button>
            <button type="button" className={LINE} onClick={onChangePlan}><Icon name="pen" size={15} />Edit</button>
            <button type="button" className={GHOST} onClick={reject}>Reject</button>
            <span className="ml-auto text-meta text-fg-dimmer">Writes still ask, one by one.</span>
          </>
        )}
      </div>
      {refused ? <p role="alert" className="m-0 border-t border-line px-4 py-2.5 text-body text-fg-dim">
        The plan was not rejected: the server did not take the cancel. It is still held; try again.</p> : null}
    </article>
  );
}
