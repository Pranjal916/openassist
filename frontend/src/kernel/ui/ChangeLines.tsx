/* What the owner changed on a plugin, newest first: the sentences the console wrote for the plugin's activity, each with when. The server
 * serves as many as a page should show (`CHANGES_SHOWN`), so this draws them all. Shared by the plugin's page and Settings › Advanced. */
import { whenExact } from "../lib/format";

export type ChangeLine = { at: number; says: string };

/** `plain` draws the time in the page's own type and not in mono: a page that is a log of its own keeps mono, and Settings › Advanced is a page of switches that says what changed in words. */
export function ChangeLines({ lines, plain = false }: { lines: ChangeLine[]; plain?: boolean }) {
  return (
    <ul aria-label="changes" className="m-0 list-none p-0 text-meta text-fg-dim">
      {lines.map((line, i) => (
        <li key={`${line.at}:${i}`} className="py-1"><span className={`mr-2 whitespace-nowrap tnum ${plain ? "text-fg-dimmer" : "font-mono"}`}>{whenExact(line.at)}</span>{line.says}</li>
      ))}
    </ul>
  );
}
