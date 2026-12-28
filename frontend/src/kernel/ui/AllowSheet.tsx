/* The warning before an Allow, drawn as a sheet: the question, the fixed line and the server's reason, with the two taps under them. The
 * words are `AllowWarning`'s; this is its place on a page that asks for the Allow from a card. Its own chunk, since Radix rides it
 * (`ui/Sheet.tsx`). Escape and the scrim are Keep. */
import { cap, reasonSentence, WARNING_LINE } from "./AllowWarning";
import { Sheet } from "./Sheet";
import { Button } from "./kit";
import { Shown } from "./Shown";

export default function AllowSheet({ tool, posture, reason, onConfirm, onKeep }: {
  tool: string; posture: string; reason: string; onConfirm: () => void; onKeep: () => void;
}) {
  return (
    <Sheet title={`Allow ${tool} without asking?`} description={WARNING_LINE} onClose={onKeep} width="w-[min(30rem,92vw)]">
      <p className="m-0 mt-3 px-4 text-body text-fg"><Shown text={reasonSentence(reason)} /></p>
      <div className="flex justify-end gap-2 px-4 pb-4 pt-4">
        <Button onClick={onKeep}>Keep {cap(posture)}</Button>
        <Button primary label={`Allow ${tool} without asking`} onClick={onConfirm}>Allow</Button>
      </div>
    </Sheet>
  );
}
