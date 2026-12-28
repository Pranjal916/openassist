/* The shell's live layout: the viewport, and the columns it leaves.
 *
 * `columns.ts` is the arithmetic and this is the window that feeds it, with the widths the owner dragged (`panePrefs`, kept in this browser):
 * the rail's and the Chats pane's. A dragged width is a wish. What still moves is the window: under `AUTO_CLOSE_UNDER`, or when it cannot hold the pane beside the content column's floor, the pane concedes (to its
 * floor, then to nothing) and widening the window brings it back at exactly the same width.
 */
import { useEffect, useState } from "react";

import { usePaneWidths } from "../lib/panePrefs";
import { computeColumns, type Columns } from "./columns";

export type ShellLayout = Columns;

function useViewport(): number {
  const [width, setWidth] = useState(
    () => (typeof window === "undefined" ? 1440 : window.innerWidth));
  useEffect(() => {
    const measure = () => setWidth(window.innerWidth);
    window.addEventListener("resize", measure);
    /* Measured once on mount as well as on resize: the first render happens before the
       browser has necessarily settled on a width, and a shell that is right only after you
       resize it is the complaint restated. */
    measure();
    return () => window.removeEventListener("resize", measure);
  }, []);
  return width;
}

/* `stub` is the ROOM's fact, so it is passed per call rather than stored: whether a closed pane still has something to say depends on
   which room you are standing in. No screen claims a right-hand inspector, so none is reserved. */
export function useShellLayout(stub = false): ShellLayout {
  const widths = usePaneWidths();
  return computeColumns(useViewport(), { width: widths.list, rail: widths.rail, open: true, stub, inspector: false });
}
