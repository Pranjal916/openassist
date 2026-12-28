/* The chip.
 *
 * A chip is a small neutral tag: outlined, a pill in shape, a fixed height. It says something
 * that is not a state (a place, a size, a count), so it spends no hue; the four hues are on
 * the badge (`Pill` in kit.tsx). With an `onClick` it is a button. `mono` carries a
 * measurement or an id, `soft` is the quiet one, `on` is the selected one of a row of filters.
 */
import type { ReactNode } from "react";

export type ChipVariant = "default" | "mono" | "soft" | "on";

const CHIP_VARIANTS: Record<ChipVariant, string> = {
  default: "chip",
  mono: "chip chip-mono",
  soft: "chip chip-soft",
  on: "chip chip-on",
};

export function Chip({ variant = "default", onClick, title, children }: {
  variant?: ChipVariant;
  onClick?: () => void;
  title?: string;
  children: ReactNode;
}) {
  if (onClick) {
    return (
      <button type="button" onClick={onClick} title={title}
        aria-pressed={variant === "on"} className={CHIP_VARIANTS[variant]}>
        {children}
      </button>
    );
  }
  return <span title={title} className={CHIP_VARIANTS[variant]}>{children}</span>;
}
