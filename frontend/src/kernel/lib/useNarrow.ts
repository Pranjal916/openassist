/* Is the window under the product's phone line (`nav`, 47.5rem in index.css)? For the one thing CSS cannot do: put a
 * control in a different place in the tree, so that exactly one copy of it exists. Anything that only needs to look
 * different is a `max-nav:` class. Without `matchMedia` (a test) it is false: the desktop shape. */
import { useSyncExternalStore } from "react";

const PHONE = "(width < 47.5rem)";

const subscribe = (onChange: () => void): (() => void) => {
  if (typeof matchMedia !== "function") return () => {};
  const query = matchMedia(PHONE);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
};

const snapshot = (): boolean => typeof matchMedia === "function" && matchMedia(PHONE).matches;

export function useNarrow(): boolean {
  return useSyncExternalStore(subscribe, snapshot, () => false);
}
