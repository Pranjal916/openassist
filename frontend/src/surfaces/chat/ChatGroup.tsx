/* A FOLDABLE GROUP HEADING in the Chats pane (`tgh`): a chevron, the name in small capitals, and how many are inside. A real
 * `<button aria-expanded>`, so the keyboard folds it as the pointer does.
 */
import type { ReactNode } from "react";

import { Icon } from "../../kernel/ui/Icon";

export function ChatGroup({ name, count, shut, onToggle, aside, children }: {
  name: ReactNode; count?: number; shut: boolean; onToggle: () => void;
  /** A control that sits at the heading's right instead of the count (a folder's +). */
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section>
      <div className="mx-2 mb-1 mt-3 flex items-center gap-1.5 max-nav:min-h-11 pointer-coarse:min-h-11">
        <button type="button" aria-expanded={!shut} onClick={onToggle}
          className="flex min-w-0 flex-1 self-stretch cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-left text-eyebrow
                     font-bold uppercase tracking-wide text-fg-dimmer hover:text-fg">
          <span className={`inline-flex transition-[rotate] duration-[var(--dur-fast)] ${shut ? "" : "rotate-90"}`}>
            <Icon name="chevron-right" size={12} />
          </span>
          <span className="truncate">{name}</span>
        </button>
        {aside ?? (count != null ? <span className="text-meta font-medium normal-case tracking-normal tnum text-fg-dimmer">{count}</span> : null)}
      </div>
      {shut ? null : children}
    </section>
  );
}
