/* The small mark a plugin wears wherever it is drawn (the Plugins pages, a space's plugins): its tier, as its word and three bars, as many filled as its rank. The bars are
 * neutral, since a tier is not a state. The avatar is `kernel/ui/PluginAvatar`. */
const RANK: Record<string, number> = { low: 1, medium: 2, high: 3 };

export function Bars({ tier }: { tier: string }) {
  const rank = RANK[tier] ?? 0;
  return (
    <span aria-hidden="true" className="inline-flex shrink-0 items-end gap-px">
      {[1, 2, 3].map((n) => <i key={n} className={`block w-[0.1875rem] rounded-[0.0625rem] ${n <= rank ? "bg-fg-dim" : "bg-line-hi"}`}
        style={{ height: `${0.25 + n * 0.1875}rem` }} />)}
    </span>
  );
}

/** THE METER SAYS WHAT IT MEASURES: "Low risk", so three bars never read as signal strength. `bare` is for a place that labels it already (the Access card's
 *  "Risk" row), where the word alone follows the label. */
export function TierMark({ tier, reason, bare = false }: { tier: string; reason?: string; bare?: boolean }) {
  const word = tier.charAt(0).toUpperCase() + tier.slice(1);
  return (
    <span title={reason} className="inline-flex items-center gap-1.5 text-meta font-medium text-fg-dim">
      <Bars tier={tier} />
      <span className="whitespace-nowrap">{bare ? word : `${word} risk`}</span>
    </span>
  );
}
