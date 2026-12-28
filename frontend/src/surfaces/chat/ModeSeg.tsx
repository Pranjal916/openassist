/* THE MODE, in the composer: Manual, Accept edits (the default), Plan and Auto as the prototype's segmented control under the text, the
 * chosen one raised, and Auto's in the brand blue. The hover line is each mode's (`modes.ts`), and the foot says what the chosen one asks for. Buttons that report
 * `aria-pressed` (the kit's `Seg`), so every choice is one Tab and one press away. This is the control that sets how
 * much runs unasked, so its words stay at every width and, on a touch screen, each segment is a 44px target
 * (`.mode-seg` in index.css).
 *
 * ON A PHONE IT IS ONE BUTTON THAT NAMES THE MODE, and the four choices, each with what it asks for, are a sheet it opens
 * (`ModeSheet`): the three segments beside the model pill and Send did not fit one row, so the pill wrapped onto a line
 * of its own and the box took a third of the screen from the words being read. The mode is still
 * on screen, by name, at every width.
 */
import { lazy, Suspense, useState, type ReactNode } from "react";

import { useNarrow } from "../../kernel/lib/useNarrow";
import { Icon } from "../../kernel/ui/Icon";
import { Seg } from "../../kernel/ui/kit";
import { MODE_HINT, MODE_ICON, MODE_LABEL, PERMISSION_MODES, type PermissionMode } from "./modes";

/* Radix rides this chunk (the lazy rule `kernel/ui/Sheet.tsx` states). */
const ModeSheet = lazy(() => import("./ModeSheet"));

/** `note` is the composer foot's plugins line, which a phone (no foot) reads in the sheet. */
export function ModeSeg({ mode, onMode, note = null }: { mode: PermissionMode; onMode: (mode: PermissionMode) => void; note?: ReactNode }) {
  const phone = useNarrow();
  const [open, setOpen] = useState(false);
  if (phone) {
    return (
      <span data-spec="chat.modes" className="inline-flex shrink-0">
        <button type="button" aria-haspopup="dialog" aria-expanded={open} aria-label={`Mode: ${MODE_LABEL[mode]}`} title={MODE_HINT[mode]}
          onClick={() => setOpen(true)}
          className={`inline-flex h-11 cursor-pointer items-center gap-1.5 rounded-pill border border-line bg-surface-2 px-3 text-meta font-semibold
                      ${mode === "auto" ? "text-brand" : "text-fg"} active:bg-surface-3`}>
          <Icon name={MODE_ICON[mode]} size={13} />
          <span data-mode={mode}>{MODE_LABEL[mode]}</span>
          <Icon name="chevron-down" size={12} className="text-fg-dimmer" />
        </button>
        {open ? (
          <Suspense fallback={null}>
            <ModeSheet mode={mode} onMode={(next) => { setOpen(false); if (next !== mode) onMode(next); }} onClose={() => setOpen(false)} note={note} />
          </Suspense>
        ) : null}
      </span>
    );
  }
  return (
    <span data-spec="chat.modes" className="mode-seg inline-flex shrink-0">
      <Seg label="Mode" value={mode} onChange={onMode}
        options={PERMISSION_MODES.map((key) => ({
          key, hint: MODE_HINT[key],
          label: <><Icon name={MODE_ICON[key]} size={13} /><span data-mode={key}>{MODE_LABEL[key]}</span></>,
        }))} />
    </span>
  );
}
