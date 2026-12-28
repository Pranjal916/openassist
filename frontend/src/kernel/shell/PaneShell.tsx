/* A room: its list on the left, its work on the right.
 *
 * THE PANE IS NEVER UNMOUNTED WHILE THE ROOM HAS ONE — it renders at width zero when the window is too narrow for it. This is a contract
 * with callers, not an implementation detail: scroll position, an in-progress rename and the selection all survive the window narrowing
 * and widening because the component was never torn down. A caller that writes `{open && <Pane/>}` gets the same pixels and silently
 * breaks it.
 *
 * THE WIDTH IS THE OWNER'S, dragged on the pane's edge (`Splitter`) between `LIST_MIN` and `LIST_MAX` and kept in this browser
 * (`panePrefs`); the pane has no hide control, so the only thing that closes it is a window with no room for it (`columns.ts`), where the
 * room draws its own list as the page.
 *
 * A ROOM MAY KEEP A STUB, and this is the one thing about the closed pane the room decides.
 * Chat declares a `pane` and no stub, so the stub is a capability that nothing uses yet, not
 * something chat depends on. A list can be
 * an instrument as well as an index, saying whether anything is running: `stub` reserves
 * `STUB_W` for a mark like that (the arithmetic is in `columns.ts`) and the pane keeps
 * rendering, so nothing is dropped and nothing is hidden from a keyboard.
 *
 * WHY `stub` IS A BOOLEAN AND NOT A SECOND NODE. The obvious shape — `stub={<Strip/>}`
 * beside `list={<List/>}` — is two components, and a pane that swaps between them unmounts
 * one of them on every close, which is exactly the contract above. So there is ONE pane
 * component, mounted once, and it reads `usePaneOpen()` to choose its own shape: the same
 * fetch, the same rows, the same selection, drawn narrow. Losing that would cost the strip
 * the very fact it exists to show — the strip's mark is computed FROM the list.
 */
import { createContext, useContext, useMemo, type ReactNode } from "react";

import { PANE_LIMITS, setPaneWidth } from "../lib/panePrefs";
import { Splitter } from "../ui/Splitter";
import { LIST_MAX, LIST_MIN } from "./columns";
import type { ShellLayout } from "./useShellLayout";

/** What the pane's own content is allowed to know about the shell: whether it is open.
 *
 *  Default `true` so a pane rendered outside a `PaneShell` — a test mounting it alone, the
 *  ask panel — draws its full shape rather than a strip with no room around it. */
const PaneContext = createContext<{ open: boolean }>({ open: true });

/** For the room's list: is there room to be a list, or only room to be a mark? */
export function usePaneOpen(): boolean {
  return useContext(PaneContext).open;
}

export function PaneShell({ list, label, layout, children }: {
  /** The room's list. Rendered inside the pane, which owns the scroll. */
  list: ReactNode;
  /** What the pane holds, for its landmark's accessible name: e.g. "Chats". */
  label: string;
  /** THE SOLVED LAYOUT, HANDED DOWN. The right-hand inspector is a second column out of the
   *  same arithmetic and lives outside this component, so two callers of `useShellLayout`
   *  would mean two answers to one question about one window. The shell solves once and both
   *  columns read it. */
  layout: ShellLayout;
  /** The room's `<main>`. See the note beside where it renders: it must BE the landmark,
   *  not sit inside a wrapper this component owns. */
  children: ReactNode;
}) {
  const open = layout.list > 0;
  /** What the pane actually renders at: its width when open, the strip when shut with a
   *  stub, and nothing at all otherwise. */
  const width = open ? layout.list : layout.stub;
  const paneState = useMemo(() => ({ open }), [open]);

  return (
    <div className="flex-1 min-h-0 flex">
      {/* Hidden from the accessibility tree only when it is hidden from the eye — which is
          when it has no width at all. A zero-width pane is invisible either way, and without
          this it stays in the tab order and a keyboard reader walks a list nobody can see. */}
      <aside
        id="room-pane"
        aria-label={label}
        /* Only when there is nothing to see. A stub is VISIBLE — hiding it from the
           accessibility tree would leave the mark on screen for the eye and absent
           for everything else, which is the same silence this whole feature exists to
           end. */
        aria-hidden={width > 0 ? undefined : true}
        inert={width === 0}
        style={{ width }}
        className={`shrink-0 min-h-0 overflow-y-auto overflow-x-hidden
                    ${width > 0 ? "border-r border-line" : ""}`}>
        <PaneContext.Provider value={paneState}>{list}</PaneContext.Provider>
      </aside>
      {open ? <Splitter label={`Resize ${label}`} controls="room-pane" value={layout.list} min={LIST_MIN} max={LIST_MAX}
        reset={PANE_LIMITS.list.default} onChange={(width, done) => setPaneWidth("list", width, done)} /> : null}

      {/* THE CHILD IS THE `<main>` ITSELF, and that is a contract rather than a style.
          Anything that scopes to the landmark expects the room's own content, so nav chrome
          inside `<main>` would read as every page's words and controls. The rail already
          sits outside for the same reason. */}
      {children}
    </div>
  );
}
