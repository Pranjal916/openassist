/* The shell's one asker for the owner's password on a route that loosens (`lib/presence.ts`). Mounted once; it draws nothing until
 * `api()` asks, and then a sheet with the password field, loaded lazily so the dialog is not on first paint. */
import { lazy, Suspense, useEffect, useState } from "react";

import { primeAccountName } from "../lib/accountName";
import { setPresenceAsker, type PresenceAsk as Ask } from "../lib/presence";

const PresenceSheet = lazy(() => import("../ui/PresenceSheet"));

type Asking = Ask & { answer: (password: string | null) => void };

export function PresenceAsk() {
  const [asking, setAsking] = useState<Asking | null>(null);
  /* The account's name for every password field's hidden username (`lib/accountName.ts`), read once here, where the shell mounts. */
  useEffect(() => { primeAccountName(); }, []);
  useEffect(() => {
    /* ONE ASK AT A TIME: a second gated call while the sheet is open waits for the first to be answered, so neither is dropped. */
    let queue: Promise<unknown> = Promise.resolve();
    setPresenceAsker((ask) => {
      const asked = queue.then(() => new Promise<string | null>((resolve) => {
        setAsking({ ...ask, answer: (password) => { setAsking(null); resolve(password); } });
      }));
      queue = asked.catch(() => undefined);
      return asked;
    });
    return () => setPresenceAsker(null);
  }, []);
  if (!asking) return null;
  return <Suspense fallback={null}><PresenceSheet action={asking.action} said={asking.said} onAnswer={asking.answer} /></Suspense>;
}
