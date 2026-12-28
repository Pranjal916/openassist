/* Pieces both Agents pages draw. */

/** A value the server could not source is a dash, never a default. */
export function Dash({ value }: { value: string | null }) {
  return value ? <>{value}</> : <span className="text-fg-dimmer">—</span>;
}
