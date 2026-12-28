/* THE SHEET REMOVE OPENS: "Remove <name>?", its one line, Goes and Stays, Cancel and a red Remove. Its own chunk, since Radix rides it
 * (`ui/Sheet.tsx`). Escape and the scrim are Cancel, and are held while the delete is out: a DELETE already sent cannot be taken back. */
import { Button } from "../../kernel/ui/kit";
import { Said } from "../../kernel/ui/feedback";
import { Sheet } from "../../kernel/ui/Sheet";
import { RemovalBody, useRemoval } from "./Remove";

export default function RemoveSheet({ plugin, busy, said, onClose, onRemove }: {
  plugin: { name: string; title: string }; busy: boolean; said: string | null; onClose: () => void; onRemove: (reload: () => void) => void;
}) {
  const removal = useRemoval(plugin.name);
  const one = removal.error ? null : removal.data;
  return (
    <Sheet title={`Remove ${plugin.title}?`} description="It stops at once. Chats that need it will say it's gone."
      onClose={() => { if (!busy) onClose(); }} width="w-[min(34rem,92vw)]">
      <RemovalBody removal={removal} />
      <div className="px-4 pt-3"><Said text={said} bad /></div>
      <div className="flex flex-wrap justify-end gap-2 px-4 pb-4 pt-4">
        <Button disabled={busy} title={busy ? "it is being removed" : undefined} onClick={onClose}>Cancel</Button>
        {one?.blocked ? <Button onClick={removal.reload}>Check again</Button> : null}
        {one && !one.blocked ? <Button tone="stop" busy={busy} busyLabel="Removing…" onClick={() => onRemove(removal.reload)}>Remove</Button> : null}
      </div>
    </Sheet>
  );
}
