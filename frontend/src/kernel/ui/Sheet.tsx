/* The one dialog. A modal surface should be this component, so a new call site inherits one
 * scrim and one frame instead of whichever it was copied from.
 *
 * The lazy rule: importing Radix Dialog eagerly puts it in first paint. So this module must
 * only ever be reached from a `lazy()` chunk: import `Sheet` from a component that is itself
 * lazily loaded, never from the shell, the rail or a view on the first-paint path.
 */
import { useState, type ReactNode, type KeyboardEvent } from "react";
import * as Dialog from "@radix-ui/react-dialog";

/** Where the panel sits. `top` is for a thing you summoned and will dismiss in a second: a
 *  palette lands under the eye rather than in the middle of the screen. `center` is for a
 *  thing you came to read or fill in. `right` is the full-height drawer, for a panel you work
 *  in while the screen behind it stays the context.
 *
 *  `frame` is `center` with a fixed height rather than one that follows its content. A panel
 *  you navigate inside has to hold still: with a content-sized height, picking a different
 *  group grows or shrinks the dialog and re-centres it under the pointer that is still
 *  reading it. Only its contents may move. */
export type SheetPlace = "top" | "center" | "right" | "frame";

export type SheetProps = {
  /** The accessible name. Always required: Radix warns without one, and a dialog with no name
   *  is unusable with a screen reader. Pass `titleHidden` when the panel's own layout already
   *  shows it, or when it has no visible heading at all. */
  title: string;
  titleHidden?: boolean;
  /** Called when the panel should close: escape, an outside click, or the close button. */
  onClose: () => void;
  place?: SheetPlace;
  /** Tailwind width classes for the panel. A prop rather than a size enum because call sites
   *  want different widths and an enum would just name them. */
  width?: string;
  /** Keys handled on the panel itself. The palette needs it: its input bubbles arrows and
   *  Enter up here. Guard `isComposing` in your handler — an IME commits with Enter. */
  onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => void;
  /** One line saying what this panel does. Radix wants a description or an explicit
   *  declaration that there is none; real words are the better half of that choice wherever
   *  the panel can act on something. */
  description?: ReactNode;
  /** Pass `open` and `onOpenChange` when a parent owns the state. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** The region id for this panel (`data-spec`), when it has one. */
  spec?: string;
  children: ReactNode;
};

/* A sheet arrives once, by entry 10's rise (`oa-sheet`, `oa-sheet-right`: the same keyframes as the turn inspector, in `index.css`). The
   panel frame: the surface ground, the one rule, the card radius and the highest shadow,
   all from the tokens (`sheet-frame` and `sheet-edge` in index.css). A drawer on the right
   edge is the same frame with only the rule on its inner side and no corner. */
const PLACE: Record<SheetPlace, string> = {
  top: "left-1/2 top-[18vh] -translate-x-1/2 max-h-[84vh] overflow-y-auto sheet-frame",
  center: "left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 max-h-[84vh] overflow-y-auto "
        + "sheet-frame",
  /* No `overflow-y-auto` here, deliberately: a frame that scrolls as a whole is the
     content-sized panel again with a scrollbar. The child owns the scroll, which lets the nav
     stay put while the pane beside it moves. */
  frame: "left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 h-[84vh] flex flex-col "
       + "sheet-frame",
  right: "right-0 top-0 h-full overflow-y-auto sheet-edge",
};

export function Sheet({
  title, titleHidden, onClose, place = "center", width = "w-[min(34rem,92vw)]",
  onKeyDown, description, open = true, onOpenChange, spec, children,
}: SheetProps) {
  /* WHERE FOCUS WAS WHEN THE SHEET OPENED, which it goes back to when the sheet closes. Radix gives focus back to its own Trigger only, and this panel is opened by a press elsewhere
     (a button that sets state), so with no Trigger Esc, Cancel and the scrim all dropped focus to <body> and a keyboard started again from the top of the page. Read before Radix moves focus in. */
  const [opener] = useState<Element | null>(() => (typeof document === "undefined" ? null : document.activeElement));
  return (
    <Dialog.Root
      open={open}
      onOpenChange={onOpenChange || ((next) => { if (!next) onClose(); })}>
      <Dialog.Portal>
        {/* One scrim, defined once. The blur is a token so the reduced-transparency media
            query in tokens.css can flatten it without this file knowing. */}
        <Dialog.Overlay
          className="fixed inset-0 z-50"
          style={{ background: "var(--scrim)", backdropFilter: "blur(var(--blur))" }} />
        <Dialog.Content
          /* Radix wires `aria-describedby` to its own Description by default and warns when
             there is none to wire it to. Passing the attribute explicitly as `undefined`
             overrides that default and silences the warning, which is wanted when there is
             nothing to describe and must not happen when there is, or the description stops
             being announced. Hence the spread: omitting the key and setting it to undefined
             are the same to a reader and different to React. */
          {...(description ? {} : { "aria-describedby": undefined })}
          /* The handle tests find the panel by: the role alone is ambiguous once two dialogs
             are mounted. */
          data-testid="sheet"
          data-spec={spec}
          onCloseAutoFocus={(event) => {
            if (opener instanceof HTMLElement && opener !== document.body && opener.isConnected) { event.preventDefault(); opener.focus(); }
          }}
          onKeyDown={onKeyDown}
          className={`fixed z-50 ${PLACE[place]} ${width} ${place === "right" ? "oa-sheet-right" : "oa-sheet"}`}>
          <Dialog.Title
            className={titleHidden ? "sr-only" : "m-0 px-4 pt-4 text-sheet font-bold text-fg"}>
            {title}
          </Dialog.Title>
          {description ? (
            <Dialog.Description className="m-0 mt-1.5 px-4 text-ui text-fg-dim">
              {description}
            </Dialog.Description>
          ) : null}
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** The close button, exported so a panel's footer can use the real Radix close rather than
 *  calling `onClose` by hand — the two differ on focus restoration, and the hand-rolled
 *  version leaves focus on `<body>`. */
export const SheetClose = Dialog.Close;
