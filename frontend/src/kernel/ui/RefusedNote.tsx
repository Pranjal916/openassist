/* WHAT THE NIGHT REFUSED, said where the night is read: the parks a task's bounds turned away, and the searches and page reads that carried
 * private data and were refused with nobody to ask, never parked. Counted from the sentinel's own audit lines, which the
 * agent cannot write, so a model that stays silent about a refusal cannot hide it. `--stop` is the colour of a refusal and means nothing else.
 * The detail is one tap away and holds the sentinel's own sentence for each, drawn as text. */
import { useState } from "react";

import type { ParkedRefused } from "../../contract/wire";
import { agoWords, MORNING, refusedLine, taskTitle } from "../lib/morning";
import { Icon } from "./Icon";
import { Shown } from "./Shown";

export function RefusedNote({ refused, now }: { refused: ParkedRefused | null; now: number }) {
  const [open, setOpen] = useState(false);
  const line = refusedLine(refused);
  if (!refused || !line) return null;
  const items = Array.isArray(refused.items) ? refused.items : [];
  return (
    <div data-testid="refused-overnight" className="mt-3 text-body">
      <p className="m-0 flex flex-wrap items-center gap-x-2 text-stop">
        <Icon name="alert" size={14} />
        <span className="[overflow-wrap:anywhere]">{line}</span>
        {items.length ? (
          <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
            className="cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dimmer underline max-nav:min-h-11">{open ? MORNING.hide : MORNING.why}</button>
        ) : null}
      </p>
      {open ? (
        <ul className="m-0 mt-2 flex list-none flex-col gap-1.5 p-0 text-fg-dim">
          {items.map((item, i) => (
            <li key={`${item.run_trace}:${item.span_id}:${i}`} className="[overflow-wrap:anywhere]">
              <span className="tnum text-fg-dimmer">{agoWords(item.ts_ms, now)}</span> · {taskTitle(item.task)} · <span className="font-mono"><Shown text={item.tool} /></span>
              {item.why ? <> · <Shown text={item.why} /></> : null}
            </li>
          ))}
          {refused.count > items.length ? <li className="text-fg-dimmer">{MORNING.moreRefused(refused.count - items.length)}</li> : null}
        </ul>
      ) : null}
    </div>
  );
}
