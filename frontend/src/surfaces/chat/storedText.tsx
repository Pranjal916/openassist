/* THE WORDS OF A MODEL CALL, WHEN THE OWNER KEPT THEM (`retention.days`, Settings > Advanced).
 * A `model_call` step carries `request` and `response` while they are kept; a step with neither
 * carries `retention`, the line that says why (`retention off: text not stored`, or `text no
 * longer kept` once the prune emptied it). Lazy with the trace bodies that draw it. Untrusted
 * text, always a text node. */
import type { TraceStep } from "../../contract/wire";

type Call = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;

/** A stored request (the messages after the system prompt, as JSON) as readable lines; the raw
 *  string when it is not the list the writer stores. */
export function sentWords(request: string): string {
  try {
    const messages: unknown = JSON.parse(request);
    if (Array.isArray(messages)) {
      return messages.map((m: { role?: string; content?: unknown; tool_calls?: unknown }) => {
        const said = typeof m.content === "string" && m.content ? m.content
          : JSON.stringify(m.tool_calls ?? m.content ?? "");
        return `${m.role ?? "message"}: ${said}`;
      }).join("\n\n");
    }
  } catch { /* not JSON: shown as stored */ }
  return request;
}

/** The text rows a call's detail adds: what it was sent and what the model said, or why not. */
export function CallWords({ step, dt }: { step: Call; dt: string }) {
  if (step.request == null && step.response == null) {
    return step.retention ? (
      <>
        <dt className={dt}>Text</dt>
        <dd data-testid="call-retention" className="m-0">{step.retention}</dd>
      </>
    ) : null;
  }
  const box = "m-0 mb-2.5 whitespace-pre-wrap rounded-in border border-line bg-surface-2 px-3 py-2.5 "
    + "font-mono text-ui [overflow-wrap:anywhere]";
  return (
    <>
      {step.request != null ? (
        <><dt className={dt}>Sent</dt>
          <dd className="m-0 min-w-0"><pre data-testid="call-sent" className={box}>{sentWords(step.request)}</pre></dd></>
      ) : null}
      {step.response != null ? (
        <><dt className={dt}>Said</dt>
          <dd className="m-0 min-w-0"><pre data-testid="call-said" className={box}>{step.response}</pre></dd></>
      ) : null}
    </>
  );
}
