/* The space's quick asks, as the prototype draws them: a row of pills under the tabs. A pill opens a new chat filed under this space with the words in its composer, to send or to
 * change; it sends nothing. The words of a pill are the manifest's, a printable line each. The dashboard has no ask box of its own: the one a space has is its documents search,
 * a block, and any other question is a new chat. */
import { ASK } from "./words";

export function Asks({ asks, onAsk, busy }: { asks: string[]; onAsk: (ask: string) => void; busy: boolean }) {
  if (!asks.length) return null;
  return (
    <div role="group" aria-label={ASK.group} className="-mt-1 mb-4 flex flex-wrap gap-2">
      {asks.map((ask) => (
        <button key={ask} type="button" disabled={busy} onClick={() => onAsk(ask)}
          className="inline-flex h-8 max-w-full cursor-pointer items-center rounded-pill border border-line-hi bg-surface px-[0.8125rem] text-body
                     font-medium text-fg-dim hover:enabled:border-line-ctl hover:enabled:text-fg active:enabled:bg-surface-3 disabled:cursor-default
                     disabled:opacity-60 max-nav:h-11">
          <span className="truncate">{ask}</span>
        </button>
      ))}
    </div>
  );
}
