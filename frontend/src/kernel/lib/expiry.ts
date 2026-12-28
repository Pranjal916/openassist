/* WHEN A CARD CLOSES UNANSWERED: no card said, and the owner could not tell a card that would wait from one that would lapse. The
 * server's deadline (`Approval.expires_at`: a day after the card was filed, a morning card's park's end; `approval_queue._deadline`) is said on the card,
 * counted down on this machine's clock, and at that moment the card is withdrawn with what happened: it expired and nothing ran. The server closes it then
 * too (its sweep wakes at the deadline, and a tap after it is refused), so the words never promise a time the server does not keep.
 *
 * A self-rescheduling `setTimeout`, never an interval: it ticks when the words would change (each minute in the last ninety, every ten before) and stops at
 * the deadline. */
import { useEffect, useState } from "react";

/** What a card that reached its deadline says, where it stood. */
export const EXPIRED_WORDS = "Expired, nothing ran";

const MINUTE = 60_000;
/** Below this the deadline is said in minutes, above it in hours. */
const IN_MINUTES = 90 * MINUTE;

/** A deadline as the card says it: "expires in 23 h", "expires in 12 min", "expires in under a minute". */
export function expiresWords(leftMs: number): string {
  if (leftMs <= 0) return EXPIRED_WORDS;
  if (leftMs <= MINUTE) return "expires in under a minute";
  return leftMs < IN_MINUTES ? `expires in ${Math.ceil(leftMs / MINUTE)} min` : `expires in ${Math.round(leftMs / (60 * MINUTE))} h`;
}

/** The card's deadline as words, and whether it has passed; nothing for a card the server gave no deadline. */
export function useExpiry(at: number | null | undefined): { words: string | null; expired: boolean } {
  const due = typeof at === "number" && Number.isFinite(at) && at > 0 ? at : null;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (due === null) return undefined;
    let timer = 0;
    const tick = () => {
      const at = Date.now();
      setNow(at);
      const left = due - at;
      if (left > 0) timer = window.setTimeout(tick, Math.min(left + 50, left > IN_MINUTES ? 10 * MINUTE : MINUTE));
    };
    tick();
    return () => window.clearTimeout(timer);
  }, [due]);
  if (due === null) return { words: null, expired: false };
  return { words: expiresWords(due - now), expired: due <= now };
}
