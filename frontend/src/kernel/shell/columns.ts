/* How wide everything is, as one pure function.
 *
 * Two properties are easy to lose and are the reason this is a solver and not a few fixed
 * width stops:
 *
 *   1. **It is a pure function of `(viewport, preferences)`.** No hysteresis, no "remember
 *      that we auto-collapsed", no state machine. So narrowing a window and widening it again
 *      returns EXACTLY the layout you had; a solver with hidden state cannot promise that,
 *      and the sizes would differ between the owner's screen and any screenshot of it.
 *
 *   2. **It is a concession chain with a fixed order.** When there is not enough room,
 *      exactly one thing gives, and it is always the same thing in the same order: the list
 *      pane shrinks to its floor, then closes; the content column never goes below its floor;
 *      the rail never concedes at all. A layout where two columns negotiate is a layout that
 *      oscillates.
 *
 * The pane CLOSES to width zero rather than unmounting, and that is this file's contract with
 * its callers rather than an implementation note: scroll position, selection and any
 * in-flight edit in the pane survive a close and a reopen, because the component was never
 * torn down. A caller that renders `{open && <Pane/>}` breaks that promise silently.
 *
 * ZERO IS THE WRONG FLOOR FOR A LIST THAT CARRIES A MARK. A list may say more than what it
 * indexes, such as whether anything is running. A pane that closes to zero drops that mark
 * with no error anywhere — the correct screen, minus the one fact it existed to carry. So a
 * room may declare a STUB: a floor this solver reserves for it while closed, so the
 * collapsed pane still has somewhere to stand. A room with no stub closes to zero. No
 * shipped view declares a stub today, so no screen reserves one yet.
 */

/** The nav rail. Fixed, and the one column that never concedes.
 *
 *  236px (the prototype's) because the doors carry their names ON THE ROW rather than under the glyph. An
 *  icon-only rail was ruled out: a glyph vocabulary is something a reader has to be taught,
 *  and a contributed rail's glyph is one the reader has never seen.
 *
 *  It MUST EQUAL what `Rail.tsx` renders, which is `--rail-w` (`columns.test.ts` reads it out
 *  of `tokens.css`):
 *  the number is subtracted from the viewport before anything negotiates, so a stale one
 *  hands the concession chain pixels the rail is occupying, and the columns still add up on
 *  screen while the arithmetic believes a different screen. */
export const RAIL_W = 236;
/** The rail's handle limits: the owner may drag it between these; the rest of this file reads the dragged width as the rail. */
export const RAIL_MIN = 200;
export const RAIL_MAX = 320;

/** Below this the rail is gone and takes no width at all: `PhoneBars` is the nav.
 *
 *  The `nav` breakpoint in `index.css` (47.5rem), where the shell swaps its own shape. The
 *  solver subtracts the rail before anything negotiates, so it has to know: a pure function of
 *  the viewport has to be a function of what the viewport actually renders. */
export const RAIL_IS_A_BAR_UNDER = 760;

/** What a closed pane keeps when the room declared a stub.
 *
 *  Fifty-six pixels: room for the mark a collapsed list carries. It is a floor, not a
 *  preference: nothing drags it, and it is the same on every screen that asks for one, so a
 *  reader learns the width once.
 *
 *  It is subtracted from the content column like any other: a strip that overlaps the
 *  transcript is a strip that costs a line of it. */
export const STUB_W = 56;

/** The list pane's floor and ceiling.
 *
 *  220 is where a conversation title stops being readable in two lines; 460 is where the
 *  pane stops being a list and starts competing with the thing it indexes. */
export const LIST_MIN = 220;
export const LIST_MAX = 460;

/** How wide the pane is by default: the prototype's 292, wide enough that a conversation's title and its last line read in full. Its handle
 *  (`PaneShell`) moves it between `LIST_MIN` and `LIST_MAX`, and a double-click puts this back. The inspector's column folds into a sheet below `INSPECTOR_FROM`, which this width sets. */
export const LIST_DEFAULT = 292;

/** The content column's floor. Below this a transcript reflows to something nobody wants to
 *  read, so the pane concedes instead. */
export const CONTENT_MIN = 560;

/** Under this viewport the pane auto-closes — and the PREFERENCE IS KEPT, so widening the
 *  window opens it again at the width the owner chose. This is the line between "responsive"
 *  and "it forgot what I did". */
export const AUTO_CLOSE_UNDER = 1024;

/** The right-hand column, and it is a fixed width by design rather than by omission.
 *
 *  The design draws 290 on every screen board and states the reason on the widths board: a
 *  card must lay itself out from the width it was handed, "because a plugin will drop it
 *  into a 290px inspector". A number that moved would make that sentence untestable.
 *
 *  It holds what is TRUE ABOUT WHAT YOU ARE LOOKING AT and cannot be edited — this turn's
 *  model, where it ran, what it reached for, and the three verbs for when it goes wrong. */
export const INSPECTOR_W = 290;

/** THE CONTENT COLUMN'S CEILING, AND IT MUST EQUAL `--measure-max` IN `tokens.css`.
 *
 *  92rem at a 16px root. The ceiling itself is applied in CSS — `App.tsx` puts
 *  `max-w-[var(--measure-max)]` on the content column and centres it — and this file needs
 *  the same number for a different question: it is the width past which extra room is NOT
 *  the content column's, so it is the width at which the inspector may start taking it.
 *
 *  Two files holding one number is pinned rather than trusted: `columns.test.ts` reads
 *  `tokens.css` and fails if they drift. */
export const CONTENT_MAX = 1472;

/** How wide the inspector may grow before the rest becomes gutters.
 *
 *  The design's widths board says "extra space goes to the inspector, then to gutters",
 *  which is a claim about ORDER: with the order inverted, extra width at 2560 all goes to
 *  the gutters while the inspector sits at 290.
 *
 *  It starts growing exactly when the content column stops, which is what makes the rule
 *  one rule rather than two thresholds. 380 because the pack's own 2560 board draws its
 *  inspector at a scale that lands between 350 and 425 — and past that the answer it draws
 *  is a SECOND panel, not a wider one.
 *
 *  `INSPECTOR_W` is still the width a card is designed against and the floor it can never
 *  drop below; a card that lays itself out from the width it was handed is unaffected by a
 *  ceiling that is larger, which is the whole point of a container query. */
export const INSPECTOR_MAX = 380;

/** Under this viewport the inspector folds into a sheet you pull up.
 *
 *  The first width where the rail, the default list, the inspector and the content floor all
 *  stand: 236 + 236 + 290 + 560. `App.tsx` flips its column to a row at the same line
 *  (`max-[1325px]:flex-col`), so the two must move together. */
export const INSPECTOR_FROM = RAIL_W + LIST_DEFAULT + INSPECTOR_W + CONTENT_MIN;

export type ColumnPrefs = {
  /** How wide the pane is asked to be, in pixels. Clamped here, never at the call site. */
  width: number;
  /** How wide the owner dragged the rail (`RAIL_MIN`–`RAIL_MAX`); `RAIL_W` when not given. Clamped here, and still subtracted before anything
   *  negotiates: the rail never concedes. */
  rail?: number;
  /** Whether the pane is wanted at all. Distinct from whether it FITS. */
  open: boolean;
  /** Does this room's list still say something when it is closed? A room that answers yes
   *  keeps `STUB_W` while shut; a room that answers no closes to nothing. A property of the
   *  ROOM rather than of the preference: it is not a thing the owner chooses, it is whether
   *  there is anything left to show. */
  stub?: boolean;
  /** Has anything CLAIMED the right-hand column on this screen? A room's fact, like `stub`:
   *  reserving 290px on a screen with nothing to put there would be dead space arguing that
   *  there is nothing to say, which the design's own rule about empty columns forbids. */
  inspector?: boolean;
};

export type Columns = {
  rail: number;
  /** The pane's rendered width. Zero means closed — still mounted, still holding its state. */
  list: number;
  /** The strip a closed pane keeps, or zero. Never both this and `list`: a pane is either
   *  open at `list` or shut at `stub`, and the one number the content column subtracts is
   *  whichever of them is not zero. */
  stub: number;
  /** The inspector's rendered width, or zero when it folds into a sheet instead. Zero is
   *  not "there is no inspector": a view that claimed the column still renders its content,
   *  as a pull-up, because the facts in it are the same facts at every width. */
  inspector: number;
  content: number;
};

/**
 * The whole layout, from the viewport and what the owner asked for.
 *
 * `viewport` is the window's inner width. Everything is integers: a fractional column edge
 * lands on a half-pixel border that renders at a different weight than its neighbours.
 */
export function computeColumns(viewport: number, prefs: ColumnPrefs): Columns {
  const rail = viewport < RAIL_IS_A_BAR_UNDER ? 0 : Math.round(Math.min(RAIL_MAX, Math.max(RAIL_MIN, prefs.rail ?? RAIL_W)));
  const room = Math.max(0, Math.round(viewport) - rail);
  /* THE STUB IS NOT A CONCESSION and does not join the chain below. It is what is left of the
     pane when the pane is shut, so it is reserved before anything negotiates and never
     traded away — a strip that disappears when the window narrows is missing on exactly the
     screen where the reader has least room to go looking for the fact it carried. Bounded by
     the room itself so a viewport narrower than the strip cannot hand the content column a
     negative width. */
  const stub = prefs.stub ? Math.min(STUB_W, room) : 0;

  /* WOULD THE PANE FIT AT ALL, at its own floor? A question about the WINDOW, asked before the preference. Under `AUTO_CLOSE_UNDER`
     there is no room for two columns at all; above it there may still be no room for the pane's FLOOR beside the content column's
     floor, which is the same answer arrived at by arithmetic. */
  const fits = viewport >= AUTO_CLOSE_UNDER && room - CONTENT_MIN >= LIST_MIN;

  /* THE LIST IS SOLVED FIRST AND THE INSPECTOR TAKES WHAT IS LEFT, and the order is the
     whole of the policy. Solving the inspector first would let a right-hand column nobody
     asked to open close a conversation list somebody did — a panel arriving and taking a
     preference away. So the inspector is spent out of the content column's surplus after the
     concession chain, and folds into a pull-up the moment that surplus is not there. "Extra
     space goes to the inspector, then to gutters" is a claim about the SURPLUS, not about
     priority. */
  const spare = (used: number) => {
    if (!prefs.inspector || viewport < INSPECTOR_FROM) return 0;
    const free = room - used - CONTENT_MIN;
    if (free < INSPECTOR_W) return 0;
    /* AND THEN IT GROWS INTO WHAT THE CONTENT COLUMN CANNOT USE. Above `CONTENT_MAX` the
       content column stops and the remainder is gutters; this hands the inspector the first
       slice of that remainder, in the order the design says. Below the ceiling `beyond` is
       negative and nothing changes, so every width the reference layout was tuned against is
       untouched. */
    const beyond = room - used - INSPECTOR_W - CONTENT_MAX;
    return Math.min(INSPECTOR_MAX, INSPECTOR_W + Math.max(0, Math.round(beyond)));
  };

  const laid = (list: number, stubW: number) => {
    const inspector = spare(list + stubW);
    return { rail, list, stub: stubW,
             inspector, content: room - list - stubW - inspector };
  };

  /* Closed — by the arithmetic, or by a preference not to have it. Widening the window brings back the width that was asked for. */
  if (!fits || !prefs.open) return laid(0, stub);

  const wanted = Math.round(Math.min(LIST_MAX, Math.max(LIST_MIN, prefs.width)));

  // Enough room for what the owner asked for.
  if (room - wanted >= CONTENT_MIN) return laid(wanted, 0);

  /* The pane concedes first, down to its floor — and never below it, because `fits` above
     has already established that the floor is available. This is the last branch: "not even
     the floor fits" is unreachable by construction. */
  return laid(room - CONTENT_MIN, 0);
}
