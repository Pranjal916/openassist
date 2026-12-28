/* A meter: the neutral `.bar-fill` (`ProgressBar`) with the number and its unit beside it, or under it when it is the figure of a stats block (`big`).
 * It never changes colour: a full disk is neither waiting on you nor refused, and a threshold that matters comes from the plugin as a row in words
 * (`docs/specs/6-interface.md`). */
import { ProgressBar } from "./kit";

export function Meter({ value, label, big }: { value: number; label: string; big?: boolean }) {
  const number = `${Number(value.toFixed(1))}%`;
  return big ? (
    <span className="flex flex-col gap-1.5">
      <span>{number}</span>
      <ProgressBar fraction={value / 100} label={label} />
    </span>
  ) : (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span className="w-16 shrink-0"><ProgressBar fraction={value / 100} label={label} /></span>
      <span className="tnum text-fg-dim">{number}</span>
    </span>
  );
}
