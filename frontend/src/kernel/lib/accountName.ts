/* THE SIGNED-IN ACCOUNT'S NAME, read once by the shell (`shell/PresenceAsk.tsx`) and held here for every approval password field to put in a
 * hidden `autocomplete="username"` input beside it. A password field with no username beside it is one a password manager cannot match to an
 * account, so it may fill another saved password, or none. The field never asks the door itself: it reads this, and
 * an empty name only leaves the hint out. */
import { useSyncExternalStore } from "react";

import { api } from "./api";

let name = "";
let asked = false;
const listeners = new Set<() => void>();

export function setAccountName(next: string): void {
  name = next;
  listeners.forEach((listener) => listener());
}

/** Read `GET /account` once per page; a failed read may be tried again by the next mount. */
export function primeAccountName(): void {
  if (asked) return;
  asked = true;
  Promise.resolve()
    .then(() => api<{ username?: string }>("/account"))
    .then((account) => setAccountName(typeof account?.username === "string" ? account.username : ""), () => { asked = false; });
}

export function useAccountName(): string {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener); }, () => name, () => name);
}
