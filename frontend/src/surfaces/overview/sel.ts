/* What the page has open in its one panel. A selection names a thing the read holds; the panel looks it up again on every read, so what it shows is never older than the page. */
export type Sel =
  | { k: "span"; key: string }
  | { k: "cross"; key: string }
  | { k: "run"; trace: string }
  | { k: "return"; trace: string }
  | { k: "room"; room: string }
  | { k: "host"; room: string }
  | { k: "keys" }
  | { k: "provider" }
  | { k: "wall"; wall: "sentinel" | "smokescreen" }
  | { k: "earlier" }
  | { k: "report" };

/** One string per selection, to tell whether two are the same thing. */
const selId = (s: Sel | null): string => (s ? JSON.stringify(s) : "");
export const same = (a: Sel | null, b: Sel | null): boolean => selId(a) === selId(b);
