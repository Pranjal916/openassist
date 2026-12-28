/* A titled list of plain lines, as the cards of a plugin's page draw what core composed for them: Can and Can't, and what a removal
 * takes and leaves. */
import { Shown } from "../../kernel/ui/Shown";

export const EYEBROW = "m-0 font-mono text-eyebrow uppercase text-fg-dimmer";

export function Lines({ title, lines, label }: { title: string; lines: string[]; label?: string }) {
  return (
    <div className="min-w-0">
      <h3 className={EYEBROW}>{title}</h3>
      <ul aria-label={label} className="m-0 mt-2 list-none p-0 text-ui text-fg">
        {lines.map((line, i) => <li key={`${i}:${line}`} className="mt-1 first:mt-0 [overflow-wrap:anywhere]"><Shown text={line} /></li>)}
      </ul>
    </div>
  );
}
