/* The ` ```chart ` fence renderer, lazily loaded. The Suspense fallback and the malformed-spec
 * fallback are the same picture, a literal code block, so a reader on a slow chunk fetch and a
 * reader of a broken spec both see the block the markdown promised them.
 *
 * Opt-in by name: a surface that renders `<Markdown>` without this map (a note, a run's
 * output) keeps a chart block as a code sample. That is the `fences` contract: a surface asks
 * for an expensive renderer, it never inherits one.
 */
import { Suspense, lazy, useLayoutEffect, useRef } from "react";

import { announceGrowth } from "../lib/threadGrowth";

const LazyChartFence = lazy(() => import("../../kernel/ui/ChartFence"));

/** The figure, committed only once its chunk has loaded (it sits inside the Suspense boundary, so its effect runs after the code
 *  block is replaced): the figure is taller than the block it replaced, and a thread pinned to the bottom is told so it can follow. */
function Drawn({ body }: { body: string }) {
  const at = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => announceGrowth(at.current), []);
  return <div ref={at}><LazyChartFence body={body} /></div>;
}

export function ChartBlock({ body }: { body: string }) {
  return (
    <Suspense fallback={
      <pre className="scroll-x bg-surface-2 rounded-sm p-3 my-2">
        <code className="font-mono text-xs text-fg">{body}</code>
      </pre>
    }>
      <Drawn body={body} />
    </Suspense>
  );
}
