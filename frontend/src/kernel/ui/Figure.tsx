/* A figure: one number in the page's sans with the word under it, as the prototype's trace page draws its four. A row of them is a grid that holds two across on a phone and
 * four on a desktop; a value that does not fit wraps whole and never breaks mid-number. */
import type { ReactNode } from "react";

export function Figure({ value, label }: { value: ReactNode; label: ReactNode }) {
  return (
    <div className="min-w-0 rounded-m border border-line bg-surface px-3.5 py-3">
      <div className="text-num font-bold tnum text-fg whitespace-nowrap">{value}</div>
      <div className="mt-0.5 text-meta text-fg-dimmer">{label}</div>
    </div>
  );
}

export function Figures({ children, testId }: { children: ReactNode; testId?: string }) {
  return <div data-testid={testId} className="grid grid-cols-2 gap-3 min-[48rem]:grid-cols-4">{children}</div>;
}
