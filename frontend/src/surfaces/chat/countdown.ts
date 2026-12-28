/* WHOLE SECONDS UNTIL A MOMENT, counting down on this machine's clock. A SELF-RESCHEDULING `setTimeout` that stops at zero:
 * it polls nothing (the moment came from a read the page already holds) and cannot pile up. Zero for no moment or one that
 * has passed. */
import { useEffect, useState } from "react";

const left = (at: number | null | undefined): number => (at ? Math.max(Math.ceil((at - Date.now()) / 1000), 0) : 0);

export function useSecondsUntil(at: number | null | undefined): number {
  const [seconds, setSeconds] = useState(() => left(at));
  useEffect(() => {
    setSeconds(left(at));
    if (!left(at)) return undefined;
    let live = true;
    let timer = 0;
    const tick = () => {
      if (!live) return;
      const now = left(at);
      setSeconds(now);
      if (now) timer = window.setTimeout(tick, 1000);
    };
    timer = window.setTimeout(tick, 1000);
    return () => { live = false; window.clearTimeout(timer); };
  }, [at]);
  return seconds;
}

/** A cooldown that ends by itself: the reasons `core/inference/chain.py` writes for a member that will answer again. A member
 *  marked dead (404, no upstream) or refused at the gate is waiting for the owner to change something, not for time. */
const BUSY = /^(slow|timed out|rate-limited|failing|cooling down)/;
export const busyReason = (reason: string | null | undefined): boolean => BUSY.test(reason ?? "");

/** A wait as a person says it, rounded up so "retry in" is never too soon: `58 s`, `4 min`, `2 h` (the chain's own `_wait`). */
export function waitWords(seconds: number): string {
  if (seconds < 90) return `${seconds} s`;
  if (seconds < 90 * 60) return `${Math.ceil(seconds / 60)} min`;
  return `${Math.ceil(seconds / 3600)} h`;
}

type Member = { unavailable_until_ms?: number | null; reason?: string | null };

/** The soonest moment a member that is only busy is back, or null when none is. Read from `GET /models/chain`. */
export function modelBackAt(chain: { chain?: Member[]; answers_now?: string | null } | null | undefined): number | null {
  if (!chain || chain.answers_now) return null;
  const times = (chain.chain ?? []).filter((m) => busyReason(m.reason)).map((m) => m.unavailable_until_ms ?? 0).filter((t) => t > Date.now());
  return times.length ? Math.min(...times) : null;
}
