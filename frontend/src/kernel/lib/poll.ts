/* Read again every quarter minute while a page is open and showing: the one timer behind the reads that no stream revision moves (a room starts when a call needs it, a part of the
 * product stops answering). Never in a hidden tab, and read once on coming back; the next read is timed from the last one's answer, so a read that fails is asked less often (the
 * pause doubles, to a minute) and not at the same pace. `window.` because the bare `setInterval` is banned (`eslint.config.js`). */
import { useEffect, useRef } from "react";

import type { Resource } from "./useResource";

const EVERY_MS = 15_000;
/** The longest pause between reads while they are failing: a minute, not a quarter of one. */
const FAILING_EVERY_MS = 60_000;

export function usePoll({ reload, loading, error }: Pick<Resource<unknown>, "reload" | "loading" | "error">): void {
  /* HOW MANY READS IN A ROW FAILED, counted as each settles; the first that lands zeroes it. */
  const failed = useRef(0);
  useEffect(() => {
    if (!loading) failed.current = error ? failed.current + 1 : 0;
  }, [loading, error]);
  useEffect(() => {
    if (loading) return undefined;
    let timer = window.setTimeout(function tick() {
      if (document.visibilityState === "visible") reload();
      else timer = window.setTimeout(tick, EVERY_MS);
    }, Math.min(EVERY_MS * 2 ** failed.current, FAILING_EVERY_MS));
    const back = () => {
      if (document.visibilityState !== "visible") return;
      window.clearTimeout(timer);
      reload();
    };
    document.addEventListener("visibilitychange", back);
    return () => { window.clearTimeout(timer); document.removeEventListener("visibilitychange", back); };
  }, [loading, reload]);
}
