/* The only loader.
 *
 * ADR-002's checklist item 4, and the reason it is a hook rather than a convention: **a
 * failed fetch that leaves the previous render on screen is the worst failure an instrument
 * can have, because it looks like data.** A component receives `{data, error, loading}` and
 * cannot render `data` without having been handed the other two.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "./api";

export type Resource<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  /** True on the first load only — a refetch triggered by the stream must not blank the
   *  screen the owner is reading. */
  first: boolean;
  /** The server answered, and the answer was "there is no such thing".
   *
   *  Split out from `error` because the two need opposite treatments. A 500 is the
   *  instrument breaking: show it red, offer "try again", the retry might work. A 404 is the
   *  instrument working correctly and telling you the id you followed does not exist: red
   *  is a lie, and "try again" is a button that can only ever fail. A 404 sets `error` too,
   *  so a view that wants the calm copy checks `notFound` first. */
  notFound: boolean;
  reload: () => void;
};

export function useResource<T>(
  load: () => Promise<T>,
  deps: React.DependencyList = [],
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [loading, setLoading] = useState(true);
  const [first, setFirst] = useState(true);
  const [nudge, setNudge] = useState(0);

  // A sequence number, because a slow first request must not overwrite a fast second one.
  const seq = useRef(0);
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    const mine = ++seq.current;
    let alive = true;
    setLoading(true);
    loadRef.current()
      .then((value) => {
        if (!alive || mine !== seq.current) return;
        setData(value);
        setError(null);
        setNotFound(false);
      })
      .catch((caught: unknown) => {
        if (!alive || mine !== seq.current) return;
        const message = caught instanceof ApiError ? caught.message
          : caught instanceof Error ? caught.message : String(caught);
        setNotFound(caught instanceof ApiError && caught.status === 404);
        setError(message);
      })
      .finally(() => {
        if (!alive || mine !== seq.current) return;
        setLoading(false);
        setFirst(false);
      });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nudge]);

  const reload = useCallback(() => setNudge((n) => n + 1), []);
  return { data, error, notFound, loading, first, reload };
}

/** What a read holds, or nothing when its latest read failed: the last answer is kept after a failed re-read (so a screen does not blank),
 *  and a figure drawn from it would sit above its own "Could not read…" looking current. A figure is drawn from this, never from `.data`. */
export function answered<T>(read: Resource<T>): T | null {
  return read.error ? null : read.data;
}
