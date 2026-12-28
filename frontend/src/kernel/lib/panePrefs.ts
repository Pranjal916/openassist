/* How wide the owner dragged the nav rail, the chat list and the chat column: kept in this browser and never sent to the server.
 *
 * A width in pixels belongs to a screen, not a person: a 420 px list chosen on a desktop is wrong on a laptop, so this is `localStorage` (`oa.panes.v1`),
 * as `theme.ts` keeps the theme, and not `ui_prefs`, which follows the owner to a phone. Every read and write is wrapped: a private window or blocked
 * storage keeps the defaults for the session and never throws. A saved width is a wish: `columns.ts` still decides what fits. */
import { useSyncExternalStore } from "react";

export const PANES_KEY = "oa.panes.v1";

export type PaneEdge = "rail" | "list" | "thread";
export type PaneWidths = Record<PaneEdge, number>;

/** Each edge's default and limits, in pixels. The defaults equal what the shell drew before a handle existed (`--rail-w`, `LIST_DEFAULT`, `--thread-w`). */
export const PANE_LIMITS: Record<PaneEdge, { min: number; max: number; default: number }> = {
  rail: { min: 200, max: 320, default: 236 },
  list: { min: 220, max: 460, default: 292 },
  thread: { min: 640, max: 1280, default: 760 },
};

export const PANE_DEFAULTS: PaneWidths = { rail: PANE_LIMITS.rail.default, list: PANE_LIMITS.list.default, thread: PANE_LIMITS.thread.default };

/** A width held to its edge's limits, as a whole pixel; anything that is not a finite number is the default. */
export function clampPane(edge: PaneEdge, value: unknown): number {
  const { min, max, default: fallback } = PANE_LIMITS[edge];
  return typeof value === "number" && Number.isFinite(value) ? Math.round(Math.min(max, Math.max(min, value))) : fallback;
}

function read(): PaneWidths {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(PANES_KEY) || "{}");
    const held = raw && typeof raw === "object" ? raw as Record<string, unknown> : {};
    return { rail: clampPane("rail", held.rail), list: clampPane("list", held.list), thread: clampPane("thread", held.thread) };
  } catch {
    return { ...PANE_DEFAULTS };
  }
}

let current: PaneWidths | null = null;
const listeners = new Set<() => void>();

/** The widths this browser keeps, read once and then held in memory. */
export function paneWidths(): PaneWidths {
  current ??= read();
  return current;
}

/** Set one edge's width (clamped) for this tab now; `save` also keeps it in this browser, which a drag does once, on release. */
export function setPaneWidth(edge: PaneEdge, value: number, save = true): void {
  const next = { ...paneWidths(), [edge]: clampPane(edge, value) };
  current = next;
  if (save) {
    try { localStorage.setItem(PANES_KEY, JSON.stringify(next)); } catch { /* a browser that keeps nothing keeps the width until the page is left */ }
  }
  for (const listener of listeners) listener();
}

/** Forget what this tab read, so the next read asks the browser again (another tab saved, or a test). */
export function rereadPaneWidths(): void {
  current = null;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The widths, live: a drag in one component moves every reader. */
export function usePaneWidths(): PaneWidths {
  return useSyncExternalStore(subscribe, paneWidths, paneWidths);
}
