/* AN ANSWER WITH ITS SOURCES: the `[n]` marks in a settled answer become chips, and the sources it cites are a row under it.
 *
 * A TOOL RESULT IS A STRANGER'S TEXT, SO NOTHING HERE READS A NUMBER OUT OF ONE. The loop handed the model `[Source n]` on each
 * result that worked, and the server lists those sources for the run (`GET /runs/{id}/sources`, `core/reads/citations.py`).
 * A mark becomes a chip only when that list has its number; one it does not have, a number the model made up or copied from a
 * page, is not drawn once the list has been read (a bare "[1]" would point at nothing), and stays the text it was written as until then. A chip opens the source the list holds for that number, drawn as text
 * (`SourceSheet.tsx`), and links nowhere: no address in a result or an answer is ever followed from here.
 *
 * Only an answer with a mark in it asks the server anything, and until the list arrives (or when it cannot, with a Try again) the
 * marks are text. The row adds height after the thread has laid itself out; `scrollAnchor.ts` watches the column for that.
 */
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import type { RunSource, RunSources } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { usePluginNames } from "../../kernel/lib/pluginNames";
import { useResource } from "../../kernel/lib/useResource";
import { citedMarks, Markdown, NO_SOURCE, type FenceRenderers } from "../../kernel/ui/Markdown";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { announceGrowth } from "../../kernel/lib/threadGrowth";
import { visible } from "../../kernel/lib/visible";

import { sourceHead, sourceLine } from "./words";

const LazySourceSheet = lazy(() => import("./SourceSheet"));

/** A bracketed address or path the model wrote in its answer (`[memory/notes.md]`, `[https://…]`), not a link's text. */
const BRACKETED = /\[([^\]\n]{3,300})\](?!\()/g;

/** The tools a run starts and collects its helpers with. */
const HELPER_CALLS = new Set(["spawn", "heavy", "join"]);
/** A path in the memory folder, as the model writes one. */
const NOTE = /^memory\/[\w./-]+\.md$/;

function looksCited(text: string): boolean {
  return /[/.]/.test(text) && !/^\d+$/.test(text);
}

/** THE MODEL'S OWN BRACKETED CITATIONS, bound to the run's sources. A bracket whose words are a source the server
 *  listed for this run (its `about`: the page's address, the note's path) becomes that source's mark, `[n]`, and so the same chip
 *  that opens the source as text and links nowhere. A bracket that matches no listed source is left as the model wrote it. */
export function bindBrackets(source: string, sources: readonly RunSource[]): string {
  return source.replace(BRACKETED, (whole, words: string) => {
    const said = words.trim();
    if (!looksCited(said)) return whole;
    const one = sources.find((s) => s.about.trim() === said || (said.length >= 8 && s.about.includes(said)));
    /* A NOTE OF THE MEMORY FOLDER THAT IS NO SOURCE (the one a turn just wrote) is named as the file it is, not left in a bracket. */
    return one ? `[${one.n}]` : NOTE.test(said) ? `\`${said}\`` : whole;
  });
}

function Bound({ source: written, traceId, fences }: {
  source: string; traceId: string; fences?: FenceRenderers;
}) {
  const listed = useResource<RunSources>(
    () => api<RunSources>(`/runs/${encodeURIComponent(traceId)}/sources`), [traceId]);
  const source = useMemo(() => (listed.data ? bindBrackets(written, listed.data.sources ?? []) : written), [written, listed.data]);
  const marks = useMemo(() => citedMarks(source), [source]);
  const [open, setOpen] = useState<number | null>(null);
  /* THE ROW AND THE LINE UNDER IT ARE HEIGHT THE THREAD DID NOT COMMIT: once the read settles, tell the thread, so a reader pinned
     to the bottom is carried to the end of the answer (`scrollAnchor.ts`). Nothing else announces: a disclosure the reader opens
     must not move them. */
  const grew = useRef<HTMLDivElement | null>(null);
  const missing = useRef<HTMLParagraphElement | null>(null);
  useLayoutEffect(() => {
    if (listed.loading) return;
    announceGrowth(grew.current ?? missing.current);
  }, [listed.loading, listed.data, listed.error]);
  /* The first tap should not wait on a chunk: it is fetched as soon as there is a chip to tap. */
  useEffect(() => { if (listed.data) void import("./SourceSheet"); }, [listed.data]);
  const plugins = usePluginNames();
  /* A HELPER'S START OR COLLECTION IS NO SOURCE: the helper rows are drawn on their own, so a mark on one is not drawn. */
  const bound = new Map((listed.data?.sources ?? []).filter((one) => one.plugin || !HELPER_CALLS.has(one.tool)).map((one) => [one.n, one]));
  const cited = marks.flatMap((n) => bound.get(n) ?? []);
  const opened = open === null ? undefined : bound.get(open);
  /* The name is the plugin's title or the tool's name, written out where a character acts: it is a stranger's string in an attribute. */
  const chip = listed.data ? (n: number, key: string) => {
    const one = bound.get(n);
    /* THE LIST IS READ AND HAS NO SOURCE FOR THIS NUMBER: the mark points at nothing, so it is not drawn (a bare "[1]" under an answer that cites nothing). */
    return one ? (
      <button key={key} type="button" className="cite" data-testid="cite"
        aria-label={`Source ${n}: ${visible(sourceHead(one, plugins))}`} onClick={() => setOpen(n)}>{n}</button>
    ) : NO_SOURCE;
  } : undefined;
  return (
    <>
      <Markdown source={source} fences={fences} cite={chip} breaks />
      {cited.length ? (
        <div ref={grew} className="sources" data-testid="sources" role="group" aria-label="Sources">
          {cited.map((one) => (
            <button key={one.n} type="button" className="src" data-testid="source" onClick={() => setOpen(one.n)}>
              <b aria-hidden="true">{one.n}</b>
              <span><Shown text={sourceLine(one, plugins)} /></span>
            </button>
          ))}
        </div>
      ) : null}
      {listed.error && !listed.loading ? (
        <p ref={missing} data-testid="sources-missing" className="m-0 mt-2 flex items-center gap-2 text-meta text-fg-dimmer">
          The sources behind these marks could not be read.
          {listed.notFound ? null : <Button onClick={listed.reload}>Try again</Button>}
        </p>
      ) : null}
      {opened ? (
        <Suspense fallback={null}>
          <LazySourceSheet source={opened} plugins={plugins} onClose={() => setOpen(null)} />
        </Suspense>
      ) : null}
    </>
  );
}

export function CitedAnswer({ source, traceId, fences }: {
  source: string; traceId?: string | null; fences?: FenceRenderers;
}) {
  const marks = useMemo(() => citedMarks(source), [source]);
  const brackets = useMemo(() => [...source.matchAll(BRACKETED)].some((m) => looksCited((m[1] ?? "").trim())), [source]);
  if (!traceId || (!marks.length && !brackets)) return <Markdown source={source} fences={fences} breaks />;
  return <Bound source={source} traceId={traceId} fences={fences} />;
}
