/* A part of the map the owner can press: a group with a button's role, its name and the keys a button answers to. Whatever it holds may style itself from `group-data-[sel=true]` and
 * `group-focus-visible`, so a selection and a focus draw on the shapes themselves. */
import type { ReactNode } from "react";

export function Node({ label, id, selected, onPress, className = "", children }: { label: string; id: string; selected: boolean; onPress: () => void; className?: string; children: ReactNode }) {
  return (
    <g role="button" tabIndex={0} aria-label={label} aria-expanded={selected} data-node={id} data-sel={selected}
      className={`group cursor-pointer outline-none ${className}`} onClick={onPress}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPress(); } }}>
      {children}
    </g>
  );
}
