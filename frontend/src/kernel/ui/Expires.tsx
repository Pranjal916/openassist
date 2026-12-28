/* A card's deadline in words, ticking ("expires in 23 h", then "expires in 12 min"), for a list that draws a card's line and not the card (`kernel/lib/expiry`). */
import { useExpiry } from "../lib/expiry";

export function Expires({ at, className }: { at?: number | null; className?: string }) {
  const { words } = useExpiry(at);
  return words ? <span data-testid="approval-expires" className={className}>{words}</span> : null;
}
