/* A SOURCE, OPENED: where a cited result came from, what the call was asked, and what it gave back, all as text.
 *
 * The result is a stranger's (a mail, a page, a plugin's JSON), so it is drawn through `Shown`, which writes out any
 * character that acts, and nothing in it is a link. The server cuts a long one (`truncated`); the turn's trace holds the
 * whole. Its own chunk, since Radix rides it (`kernel/ui/Sheet.tsx`). */
import type { RunSource } from "../../contract/wire";
import type { Named } from "../../kernel/lib/pluginName";
import { Sheet } from "../../kernel/ui/Sheet";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";

import { aboutOf, sourceHead } from "./words";

export default function SourceSheet({ source, plugins, onClose }: {
  source: RunSource; plugins: readonly Named[]; onClose: () => void;
}) {
  return (
    <Sheet title={`Source ${source.n}`} onClose={onClose} width="w-[min(38rem,94vw)]"
      description={<Shown text={`${sourceHead(source, plugins)}${source.plugin ? ` · ${source.tool}` : ""}`} />}>
      <div className="grid gap-3 px-4 pb-4 pt-3">
        {aboutOf(source) ? (
          <p data-testid="source-about" className="m-0 font-mono text-meta text-fg-dimmer">
            <Shown text={aboutOf(source)} />
          </p>
        ) : null}
        {source.says ? (
          <pre data-testid="source-says"
            className="m-0 max-h-[50vh] overflow-auto whitespace-pre-wrap rounded-in border border-line
                       bg-surface-2 p-3 font-mono text-ui [overflow-wrap:anywhere]">
            <Shown text={source.says} lines />
          </pre>
        ) : (
          <p data-testid="source-empty" className="m-0 text-ui text-fg-dim">No text was kept for this result.</p>
        )}
        {source.truncated ? (
          <p className="m-0 text-meta text-fg-dimmer">Cut here. The whole result is in the turn's trace.</p>
        ) : null}
        <div className="flex justify-end"><Button onClick={onClose}>Close</Button></div>
      </div>
    </Sheet>
  );
}
