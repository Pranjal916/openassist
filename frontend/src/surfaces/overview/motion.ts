/* Whether motion is off: the system's setting, or the owner's own switch (`data-motion="reduced"` on the page, Settings › Appearance). The page draws no animation when it is. */
import { useSyncExternalStore } from "react";

const QUERY = "(prefers-reduced-motion: reduce)";

function subscribe(onChange: () => void): () => void {
  const query = typeof matchMedia === "function" ? matchMedia(QUERY) : null;
  query?.addEventListener("change", onChange);
  const watch = typeof MutationObserver === "function" ? new MutationObserver(onChange) : null;
  watch?.observe(document.documentElement, { attributes: true, attributeFilter: ["data-motion"] });
  return () => { query?.removeEventListener("change", onChange); watch?.disconnect(); };
}

const snapshot = (): boolean => document.documentElement.dataset.motion === "reduced" || (typeof matchMedia === "function" && matchMedia(QUERY).matches);

export const useReducedMotion = (): boolean => useSyncExternalStore(subscribe, snapshot, () => false);
