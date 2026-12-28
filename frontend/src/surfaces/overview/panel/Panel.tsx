/* THE ONE PANEL: opened by pressing anything, closed by Esc or its button. On a desktop it slides in from the right and leaves the map pressable; under the phone line it is a bottom
 * sheet. It never takes the playhead anywhere: what it shows is looked up again on every read, so it is never older than the page. */
import { useEffect } from "react";

import { Icon } from "../../../kernel/ui/Icon";
import { Shown } from "../../../kernel/ui/Shown";
import { PANEL } from "../words";
import type { Described } from "./describe";

/** `top` is where the header ends (window pixels): a desktop panel starts under it, so it never covers the chip however the header is laid out. */
export default function Panel({ described, onClose, top }: { described: Described | null; onClose: () => void; top: number }) {
  const open = described !== null;
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent): void => { if (e.key === "Escape" && !e.defaultPrevented) onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [open, onClose]);
  return (
    <aside aria-label={PANEL.label} aria-hidden={!open} data-testid="panel" data-open={open} style={{ ["--panel-top" as string]: `${top}px` }}
      className={`fixed bottom-0 right-0 top-[var(--panel-top)] z-40 flex w-[392px] flex-col rounded-tl-l border-l border-t border-line bg-surface shadow-3 transition-transform duration-200 max-nav:inset-x-0 max-nav:top-auto max-nav:h-[72vh] max-nav:w-auto max-nav:rounded-t-l max-nav:border-l-0 ${open ? "translate-x-0 max-nav:translate-y-0" : "invisible translate-x-[105%] max-nav:translate-x-0 max-nav:translate-y-[105%]"}`}>
      <div className="flex items-start gap-2.5 border-b border-line px-[18px] pb-3 pt-4">
        <div className="min-w-0">
          <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-fg-dimmer" data-testid="panel-kind">{described ? <Shown text={described.kind} /> : null}</div>
          <h2 className="m-0 mt-1 break-words text-lead font-semibold text-fg" data-testid="panel-title">{described ? <Shown text={described.title} /> : null}</h2>
        </div>
        <button type="button" onClick={onClose} aria-label={PANEL.close} className="ml-auto grid size-[30px] flex-none cursor-pointer place-items-center rounded-pill border border-line bg-surface p-0"><Icon name="close" size={14} /></button>
      </div>
      <div className="overflow-y-auto px-[18px] pb-7 pt-3.5 text-[12.5px] leading-normal">{described?.body}</div>
    </aside>
  );
}
