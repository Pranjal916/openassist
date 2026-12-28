import { useEffect, useState } from "react";

/* The wait before the first word while the loop writes a checkpoint of a long conversation: one quiet line under the running turn, for as long as the `compacting` frame says it lasts,
   with where the summariser runs and how long it has taken ("Summarising the chat to fit (local model, 1m 20s)…"). A summary whose budget ran out leaves the line that says what
   stood in for it, until the turn ends. */
export const TRIMMED = "Summary took too long; trimmed older steps instead";

const spell = (seconds: number): string => (seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`);

export function CompactingNote({ since, local, trimmed = false }: { since?: number; local?: boolean; trimmed?: boolean }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (trimmed) return undefined;
    // A CLOCK, NOT A REFRESH: no frame arrives while the summariser reads the conversation, so the elapsed time would stand still.
    const tick = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(tick);
  }, [trimmed]);
  if (trimmed) return <p role="status" data-testid="compacting" className="m-0 mt-1 text-meta text-fg-dimmer">{TRIMMED}</p>;
  const facts = [local === true ? "local model" : local === false ? "cloud model" : "", since ? spell(Math.max(0, Math.floor((now - since) / 1000))) : ""].filter(Boolean);
  return <p role="status" data-testid="compacting" className="m-0 mt-1 text-meta text-fg-dimmer">Summarising the chat to fit{facts.length ? ` (${facts.join(", ")})` : ""}…</p>;
}
