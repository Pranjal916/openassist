/* The Proactivity dial (Settings, and the first-run steps): how much it suggests unasked, as the prototype's three-level dial (`assistant.proactivity`, `PUT /settings`). Quiet suggests nothing, Balanced a short
 * morning brief and cards worth an interruption, Proactive drafts, ideas and goals as well. The dial only changes what is suggested: whatever arrives is a card set to Ask, a
 * level never lifts an Ask, and nothing here lets it contact anyone. The write is held while it is in flight and a refusal is said under the dial. */
import { useState } from "react";

import { Said, errorText } from "./feedback";

/** What the dial needs of the lever, so a screen that reads it any way can draw it. */
export type Lever = { key: string; value: unknown; choices: string[] };

const LEVELS: { key: string; name: string; says: string; level: number }[] = [
  { key: "quiet", name: "Quiet", says: "Only what you ask for. Morning cards still wait on Today.", level: 1 },
  { key: "balanced", name: "Balanced", says: "A short morning brief and cards worth an interruption.", level: 2 },
  { key: "proactive", name: "Proactive", says: "Suggests drafts, ideas and goals. Never contacts anyone on its own.", level: 3 },
];

export function Proactivity({ row, save }: { row: Lever; save: (key: string, value: unknown) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const value = String(row.value);
  const choose = (key: string) => {
    if (busy || key === value) return;
    setBusy(true);
    setSaid(null);
    save(row.key, key).catch((e: unknown) => setSaid(errorText(e))).finally(() => setBusy(false));
  };
  return (
    <>
      <div role="radiogroup" aria-label="Proactivity" aria-busy={busy || undefined} className="grid grid-cols-1 gap-3 min-[40rem]:grid-cols-3">
        {LEVELS.filter((l) => row.choices.includes(l.key)).map((l) => (
          <button key={l.key} type="button" role="radio" aria-checked={value === l.key} onClick={() => choose(l.key)}
            /* THE CHOSEN LEVEL WEARS A BLUE RING, drawn as a style: `.card` sets its own shadow outside the utility layer, so a ring utility never showed. */
            style={value === l.key ? { boxShadow: "0 0 0 2px var(--brand), var(--shadow-1)" } : undefined}
            className="card flex min-h-11 cursor-pointer flex-col items-start gap-1.5 p-4 text-left hover:bg-surface-2">
            <b className="flex items-center gap-2 text-ui font-semibold text-fg">
              <span aria-hidden="true" className="inline-flex gap-[3px]">
                {[1, 2, 3].map((i) => <i key={i} className={`block h-1 w-3.5 rounded-sm ${i <= l.level ? "bg-brand" : "bg-line-hi"}`} />)}
              </span>
              {l.name}
            </b>
            <span className="text-body text-fg-dim">{l.says}</span>
          </button>
        ))}
      </div>
      <Said text={said} bad />
    </>
  );
}
