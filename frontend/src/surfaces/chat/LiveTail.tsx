/* A RUNNING CALL'S LAST LINES, under the working line that names it ("bash · running 3m 12s · 1,230 lines"): the newest `tool_progress` frame, whole
 * lines already cleaned and redacted by the server. Five lines (three on a phone, no wrap), dim and monospace, and "show all" opens the forty the
 * frame keeps in a scrolling box. `aria-live` is off: a reader is not read every line of a build. It goes when the call's span lands
 * (`chatframes`: `toolTail` is cleared), and the stored output takes over. */
import { useState } from "react";

import type { ToolProgressFrame } from "../../contract/wire";

/** The lines drawn closed; a phone draws the last `PHONE_LINES` of them. */
export const TAIL_SHOWN = 5;
const PHONE_LINES = 3;

export function LiveTail({ tail }: { tail: ToolProgressFrame | undefined }) {
  const [open, setOpen] = useState(false);
  const lines = tail?.tail ?? [];
  if (!lines.length) return null;
  const shown = open ? lines : lines.slice(-TAIL_SHOWN);
  return (
    <div data-testid="live-tail" aria-live="off" className="mt-1 text-meta text-fg-dimmer">
      <div data-testid="live-tail-lines"
        className={"m-0 font-mono text-[0.75rem] leading-snug "
          + (open ? "max-h-[40vh] overflow-y-auto whitespace-pre-wrap break-words" : "overflow-hidden whitespace-pre")}>
        {shown.map((line, i) => (
          <div key={`${lines.length - shown.length + i}`}
            className={open ? "" : `overflow-hidden text-ellipsis whitespace-pre${i < shown.length - PHONE_LINES ? " max-nav:hidden" : ""}`}>
            {line || " "}
          </div>
        ))}
      </div>
      {lines.length > TAIL_SHOWN ? (
        <button type="button" data-testid="live-tail-toggle" aria-expanded={open} onClick={() => setOpen(!open)}
          className="mt-0.5 cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline underline-offset-2 hover:text-fg max-nav:min-h-11">
          {open ? "show less" : "show all"}
        </button>
      ) : null}
      {open ? <span className="ml-2 tnum">last {lines.length} of {(tail?.lines ?? lines.length).toLocaleString("en-US")}</span> : null}
    </div>
  );
}
