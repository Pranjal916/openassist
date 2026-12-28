/* The password sheet a route that loosens asks through (`shell/PresenceAsk.tsx`): what is being allowed, in the SERVER's words from
 * its refusal (`action`, drawn as text), then the same field and sentence as a card's (`PasswordStep`). A dialog because the change was asked
 * for on a page, not on a card. Loaded lazily (`Sheet`'s rule). */
import { PASSWORD_ASKS, PasswordStep } from "./PasswordStep";
import { Sheet } from "./Sheet";
import { Shown } from "./Shown";

export default function PresenceSheet({ action, said, onAnswer }: {
  action: string; said: string | null; onAnswer: (password: string | null) => void;
}) {
  return (
    <Sheet title="Your password" description={PASSWORD_ASKS} place="center" width="w-[min(28rem,calc(100vw-2rem))]" onClose={() => onAnswer(null)}>
      <div className="p-4">
        <p data-testid="presence-action" className="m-0 text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={action} /></p>
        <PasswordStep quiet verbLabel="Continue" busy={false} error={said} onSubmit={(password) => onAnswer(password)} onCancel={() => onAnswer(null)} />
      </div>
    </Sheet>
  );
}
