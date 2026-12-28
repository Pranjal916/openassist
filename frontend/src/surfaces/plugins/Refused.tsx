/* Why the rooms broker last refused to start this plugin (`last_refusal` on `GET /plugins/{name}`): its own sentence, which names the folder the
 * owner gave, and when. The broker keeps it until a start works, so a folder mended here shows it still until the room has started once. The
 * sentence is text from outside this page: `shown` writes out every control and bidi character in it, and its own `<bdi>` keeps it from
 * reordering what is around it. A refusal of a folder links to Files, where the folder is changed. A plugin the broker rests after repeated failed starts (`code: "resting"`, with
 * `until` in epoch seconds) has Try now beside the time in the browser's clock: it asks the console's own route (`POST /plugins/{name}/try-now`) to end the rest. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { when } from "../../kernel/lib/format";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button, Card } from "../../kernel/ui/kit";
import type { StartRefusal } from "./types";
import { FILES_ID, shown } from "./words";

export const REFUSED_TITLE = "Its last start was refused";
export const CHANGE_FOLDER = "Change the folder under Access";

/** The codes of the rules a folder breaks (`core/rooms/domain/mounts.py`); a refusal for another reason has no folder to change. */
const isFolderRefusal = (code: string) => code.startsWith("mount_");

/** The code of a plugin the broker rests after repeated failed starts (`core/rooms/app/rests.py`); its refusal carries `until`, in epoch seconds. */
export const RESTING = "resting";

export const TRY_NOW = "Try now";
export const TRY_NOW_HINT = "Ends the rest and starts it at the next call. A start that fails again counts toward the next rest.";

/** `until` (epoch seconds, as the broker sends it) in the browser's own time: the sentence above carries the broker's clock, and this is the one the owner reads. */
export const restsUntil = (until: number): string => `Rests until ${new Date(until * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}.`;

export function RefusedCard({ refusal, name, reload }: { refusal: StartRefusal; name?: string; reload?: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const resting = refusal.code === RESTING && typeof refusal.until === "number" && name !== undefined;
  /* Try now is the owner's route (`POST /plugins/{name}/try-now`): the broker forgets the failed starts and the next call starts the room; the page reads again to see the refusal gone. */
  const tryNow = () => {
    setBusy(true);
    setSaid(null);
    api<{ lifted: boolean }>(`/plugins/${encodeURIComponent(name ?? "")}/try-now`, { method: "POST" })
      .then(() => { setBusy(false); reload?.(); })
      .catch((e: unknown) => { setBusy(false); setSaid({ text: `Not tried — ${errorText(e)}`, bad: true }); });
  };
  return (
    <Card title={REFUSED_TITLE} subtitle={when(refusal.at)} tone="signal" strip>
      <p className="m-0 text-ui text-fg [overflow-wrap:anywhere]"><bdi>{shown(refusal.sentence)}</bdi></p>
      {resting ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button size="xs" label={`Try ${name} now`} title={TRY_NOW_HINT} busy={busy} busyLabel="Trying…" onClick={tryNow}>{TRY_NOW}</Button>
          <span className="text-meta text-fg-dim">{restsUntil(refusal.until as number)}</span>
        </div>
      ) : null}
      <Said text={said?.text ?? null} bad={said?.bad} plain />
      {isFolderRefusal(refusal.code) ? (
        <p className="m-0 mt-3 text-meta"><a href={`#${FILES_ID}`} className="text-brand no-underline hover:underline">{CHANGE_FOLDER}</a></p>
      ) : null}
    </Card>
  );
}
