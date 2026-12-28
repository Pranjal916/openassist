/* The folder a card's call was made in, said quietly. The fingerprint a tap signs binds it with the tool and its arguments, so a card that takes the row off its call box
 * (`cardframe.withoutScratchDir`) does not drop it: it is one tap away, closed, in the card's own small type. Drawn as text, never as markup. */
import { Fold } from "./kit";
import { Shown } from "./Shown";

export function WorkingFolder({ path }: { path: string | null }) {
  if (!path) return null;
  return (
    <Fold label="working folder" testId="working-folder" className="mt-1"
      labelClassName="text-meta text-fg-dimmer hover:text-fg max-nav:min-h-11 max-nav:items-center">
      <p data-testid="working-folder-path" className="m-0 mt-1 font-mono text-meta text-fg-dimmer [overflow-wrap:anywhere]"><Shown text={path} /></p>
    </Fold>
  );
}
