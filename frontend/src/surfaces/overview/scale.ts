/* How much the Overview draws before it folds. One place, so the map, the strip and their tests agree on what "busy" is. */

/** Rooms drawn on the map; past this the least recent fold into one row per group (Public, LAN, Sealed). */
export const ROOMS_SHOWN = 8;
/** Lanes in the strip; past this a "+n lanes" row holds the rest. */
export const LANES = 4;
export const LANES_PHONE = 3;
/** Marks a wall keeps in view, per room row. A refusal in the window is always kept. The server keeps the day's newest this many (`overview_walls.WALL_MARKS_DAY`, held equal by a contract test). */
export const WALL_MARKS = 5;
/** Readers stacked under their parent on the map; past this "+n readers". */
export const READERS_SHOWN = 2;

/** How long a run that has ended stays on the map. */
export const LINGER_MS = 15_000;
/** The strip shows at least this much time, and at most the server's window: it widens to the oldest run still going or ended within `AXIS_RECENT_MS`, and what is older is "earlier". */
export const MIN_AXIS_MS = 90_000;
export const AXIS_RECENT_MS = 10 * 60_000;
/** The quiet after a change in the rooms, or in the calls, before the page reads the day over once more (a call's crossings are written after the call). */
export const SETTLE_MS = 5_000;
/** The width of the details panel on a desktop (`panel/Panel.tsx`, `w-[392px]`): the page stands back from the right edge by what the panel would cover. */
export const PANEL_PX = 392;
