/* THE PRODUCT MARK, live: the "Window" (`docs/specs/6-interface.md`). A rounded square with one lit pane, a light on at home. Four states, one drawing:
 *
 *   idle      the lit pane rests in the lower right, in the brand blue
 *   thinking  the lit pane walks the four panes, slowly: the one loop the product has, and it replaces every generic spinner and set of reading dots
 *   waiting   the pane rests in amber: the run is waiting on you, and amber means nothing else
 *   stopped   a filled square with a bar, in the stop red: it cannot be misread as a pane, at any size
 *
 * Two shapes and no diagonals, so it stays crisp at 16px. `prefers-reduced-motion` (and the motion setting) stops the walk and holds the pane on the third quarter, so every state still reads by
 * where the pane sits and its colour (`index.css`). The stroke thickens as the mark shrinks. The ink is `--fg` through `currentColor`, the pane `--brand`, the same in both themes.
 */

export type MarkState = "idle" | "thinking" | "waiting" | "stopped";

/** The stroke ladder, in the drawing's 24 units. */
const strokeOf = (size: number) => (size <= 16 ? 2.4 : size <= 24 ? 2.1 : 1.8);

export function Mark({ size = 24, state = "idle", className, title }: {
  /** Rendered edge, in CSS pixels. */
  size?: number;
  state?: MarkState;
  className?: string;
  /** The accessible name. Without one the mark is decoration and hidden from assistive tech. */
  title?: string;
}) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      className={`oa-mark st-${state} ${className ?? ""}`}
      data-state={state}
      {...(title ? { role: "img", "aria-label": title } : { "aria-hidden": true })}
      focusable="false"
    >
      <g className="oa-nm">
        <rect className="oa-frame" x="3.5" y="3.5" width="17" height="17" rx="3" strokeWidth={strokeOf(size)} />
        <rect className="oa-pane" x="12" y="12" width="5.5" height="5.5" rx="1.2" />
      </g>
      <g className="oa-stop">
        <rect x="3" y="3" width="18" height="18" rx="4" />
        <rect className="oa-bar" x="7" y="10.8" width="10" height="2.4" rx=".5" />
      </g>
    </svg>
  );
}
