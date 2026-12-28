/* THE SHEET DELETE TASK OPENS, as a chat's Delete does (`chat/ThreadMenu.tsx`): the name, what goes and what stays, Cancel and a red Delete. Deleting a task is as final as deleting a chat,
 * so both ask first. Its own chunk, since Radix rides it (`ui/Sheet.tsx`); Escape and the scrim are Cancel, and are held while the delete is out. */
import { useState } from "react";

import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { TASK } from "./words";

export default function DeleteTaskSheet({ title, onClose, onDelete }: { title: string; onClose: () => void; onDelete: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  return (
    <Sheet title={title} onClose={() => { if (!busy) onClose(); }} place="center" width="w-[min(26rem,92vw)]" description={TASK.deleteAsk(title)}>
      <div className="flex justify-end gap-2 px-4 pb-4 pt-4">
        <Button disabled={busy} onClick={onClose}>{TASK.cancel}</Button>
        <Button tone="stop" busy={busy} busyLabel="Deleting…" onClick={() => { setBusy(true); void onDelete().finally(() => setBusy(false)); }}>{TASK.delete}</Button>
      </div>
    </Sheet>
  );
}
