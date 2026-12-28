/* A tag: one word in sentence case on a soft plate. `signal` is the amber of something waiting on you, `stop` of something refused or
 * failed; each means nothing else. */
import type { ReactNode } from "react";

const PLATE = { neutral: "bg-surface-3 text-fg-dim", signal: "bg-signal-soft text-signal", stop: "bg-stop-soft text-stop" };

export function Tag({ tone = "neutral", title, children }: { tone?: keyof typeof PLATE; title?: string; children: ReactNode }) {
  return (
    <span title={title} className={`inline-flex h-5.5 shrink-0 items-center rounded-sm px-2 text-meta font-medium whitespace-nowrap ${PLATE[tone]}`}>
      {children}
    </span>
  );
}
