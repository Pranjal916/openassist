/* A look pref's pick, shared by the Appearance rows: swap the <html> dataset now, then save. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { applyChrome } from "../../kernel/lib/stream";
import { errorText } from "../../kernel/ui/feedback";

export type LookKey = "density" | "motion";

/** A look pref's value, its pick (swap the <html> dataset now, then save; `done` is told the value it was, once the save landed) and the failure line. */
export function useLook(key: LookKey, saved: unknown, first: string) {
  const [chosen, setChosen] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const value = chosen ?? (typeof saved === "string" ? saved : first);
  const pick = (next: string, done?: (was: string) => void) => {
    const was = value;
    setChosen(next);
    setSaid(null);
    applyChrome(key, next === first ? null : next);
    api("/ui/layout", { method: "PUT", body: { [key]: next } })
      .then(() => done?.(was))
      .catch((err: unknown) => setSaid(`applied here, not saved — ${errorText(err)}`));
  };
  return { value, pick, said };
}
