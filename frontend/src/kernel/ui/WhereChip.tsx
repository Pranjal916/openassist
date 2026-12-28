/* Where a tool call ran. The wire's per-tool `box` (an id a call recorded before boxes were removed) and `isolated`
 * (false on the compose lane) worn as one neutral chip: "box a1b2c3d4" when the row names a box, "no box" on the
 * compose lane, nothing at all when the wire made no claim. The box kind is not on the wire, so it is not shown. */
const SHORT = 8;
const CHIP = "shrink-0 rounded-full border border-line px-2 py-0.5 font-mono text-meta text-fg-dim";

export default function WhereChip({ box, isolated }: { box?: string; isolated?: boolean }) {
  const inBox = typeof box === "string" && box.length > 0;
  if (!inBox && isolated !== false) return null;
  if (!inBox) {
    return <span data-testid="where-chip" title="not in a box" aria-label="not in a box" className={CHIP}>no box</span>;
  }
  return (
    <span data-testid="where-chip" title={`in box ${box}`} aria-label={`in box ${box}`} className={CHIP}>
      {`box ${box.slice(0, SHORT)}`}
    </span>
  );
}
