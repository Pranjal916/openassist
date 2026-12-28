/* The sun-or-moon switch, in the rail's foot and on the phone's top bar. It flips the look for THIS browser (the theme is kept here and nowhere else, `lib/theme.ts`)
 * and follows the theme whoever changed it (the palette's theme verbs, Appearance, another tab, the OS) because it reads the document, not a copy. */
import { useSyncExternalStore } from "react";

import { applyTheme } from "../lib/theme";
import { Icon } from "../ui/Icon";

export const isDarkNow = () => document.documentElement.dataset.theme
  ? document.documentElement.dataset.theme === "dark"
  : typeof matchMedia === "function" && matchMedia("(prefers-color-scheme: dark)").matches;

export function watchTheme(tell: () => void) {
  const attr = new MutationObserver(tell);
  attr.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  const os = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)") : null;
  os?.addEventListener("change", tell);
  return () => { attr.disconnect(); os?.removeEventListener("change", tell); };
}

/** Apply a theme at once and keep it in this browser; null follows the OS. */
export function saveTheme(value: string | null) {
  applyTheme(value);
}

export function ThemeToggle({ className = "" }: { className?: string }) {
  const dark = useSyncExternalStore(watchTheme, isDarkNow);
  return (
    <button type="button" onClick={() => saveTheme(dark ? "light" : "dark")}
      aria-label={`Switch to ${dark ? "light" : "dark"} mode`}
      className={`grid h-8 w-8 place-items-center rounded-in text-fg-dim hover:bg-surface-3
                  hover:text-fg active:bg-surface-3 ${className}`}>
      <Icon name={dark ? "sun" : "moon"} size={18} />
    </button>
  );
}
