/* The phone's mode choice (`ModeSeg`): Manual, Accept edits, Plan and Auto, each with what it asks for (`MODE_SCOPE`, the line a desk's composer foot carries), the chosen one
 * pressed, and under them the foot's other line, which plugins the chat uses (`PluginsHere`). Lazy, since Radix rides `Sheet`. */
import type { ReactNode } from "react";

import { Icon } from "../../kernel/ui/Icon";
import { Sheet } from "../../kernel/ui/Sheet";
import { MODE_ICON, MODE_LABEL, MODE_SCOPE, PERMISSION_MODES, type PermissionMode } from "./modes";

export default function ModeSheet({ mode, onMode, onClose, note = null }: { mode: PermissionMode; onMode: (mode: PermissionMode) => void; onClose: () => void; note?: ReactNode }) {
  return (
    <Sheet title="Mode" description="How much runs before it asks you." width="w-[min(26rem,94vw)]" onClose={onClose}>
      <div role="group" aria-label="Mode" className="grid gap-2 p-1">
        {PERMISSION_MODES.map((key) => (
          <button key={key} type="button" aria-pressed={key === mode} onClick={() => onMode(key)}
            className="flex min-h-11 cursor-pointer items-start gap-3 rounded-in border border-line bg-surface px-3 py-2.5 text-left
                       hover:bg-surface-2 aria-pressed:border-line-hi aria-pressed:bg-surface-2">
            <span className={`mt-0.5 ${key === "auto" ? "text-brand" : "text-fg-dim"}`}><Icon name={MODE_ICON[key]} size={16} /></span>
            <span className="min-w-0">
              <span className="block text-ui font-semibold text-fg">{MODE_LABEL[key]}</span>
              <span className="block text-meta text-fg-dim">{MODE_SCOPE[key]}</span>
            </span>
          </button>
        ))}
      </div>
      {/* `note` is a component that may draw nothing (still loading, no plugin): the line takes no room then. */}
      {note ? <p className="m-0 px-1 pt-2 text-meta text-fg-dim empty:hidden">{note}</p> : null}
    </Sheet>
  );
}
