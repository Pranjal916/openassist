/* The MCP registry's half of the Marketplace: the search box's words, sent to `GET /plugins/registry?q=` once the owner stops typing, and what the registry found, the
 * servers a room can run first, each with who published it and its own line. The console searches through the edge as the install's own principal, on the one
 * query shape the sentinel admits; this page never reaches the registry. Add on a server starts the install of its name, whose own page shows its card and its checks
 * (`InstallPage`); one that cannot run here says why, in the sentence an install of it would end with, and has no Add. Every error is said here, under the box, and the box keeps what was typed. */
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../../kernel/lib/api";
import { errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Fold } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Tag } from "../../kernel/ui/Tag";
import { REGISTRY } from "./words";
import { CARDS } from "./CheckedCard";
import type { RegistryHit, RegistrySearch } from "./types";

/** How long the box waits after the last key before it asks, and the fewest characters it asks with (the console's `bad_query` floor). */
const SETTLE_MS = 400;
export const SEARCH_MIN = 2;

type Found = { state: "idle" } | { state: "short" } | { state: "searching"; q: string } | { state: "found"; q: string; found: RegistrySearch }
  | { state: "failed"; q: string; why: string };

/** The search behind the box: idle until there are words, then the answer for the newest words the owner settled on, never an older one that came back later. */
export function useRegistrySearch(words: string): Found & { retry: () => void } {
  const q = words.trim();
  const [found, setFound] = useState<Found>({ state: "idle" });
  const [nudge, setNudge] = useState(0);
  const asked = useRef(0);
  useEffect(() => {
    const ticket = ++asked.current;
    if (!q) { setFound({ state: "idle" }); return; }
    if (q.length < SEARCH_MIN) { setFound({ state: "short" }); return; }
    setFound({ state: "searching", q });
    const timer = setTimeout(() => {
      api<RegistrySearch>(`/plugins/registry?${new URLSearchParams({ q })}`)
        .then((answer) => { if (ticket === asked.current) setFound({ state: "found", q, found: answer }); })
        .catch((e: unknown) => { if (ticket === asked.current) setFound({ state: "failed", q, why: e instanceof ApiError ? e.message : errorText(e) }); });
    }, SETTLE_MS);
    return () => clearTimeout(timer);
  }, [q, nudge]);
  return { ...found, retry: () => setNudge((n) => n + 1) };
}

/** One server a room can run: its tile, title and who published it, its own line, its registry name, and Add (or Installed). */
function HitCard({ hit, start, starting }: { hit: RegistryHit; start: (source: string) => void; starting: string | null }) {
  return (
    <li className="flex flex-col gap-3 rounded-l border border-line bg-surface-2 p-4">
      <div className="flex items-center gap-3">
        <PluginAvatar name={hit.title} />
        <div className="min-w-0">
          <b className="block truncate text-body text-fg"><Shown text={hit.title} /></b>
          <span className="block truncate text-meta text-fg-dim" title={REGISTRY.byWhy}><Shown text={REGISTRY.by(hit.publisher)} /></span>
        </div>
      </div>
      {hit.description ? <p className="m-0 text-ui text-fg-dim"><Shown text={hit.description} /></p> : null}
      <span className="font-mono text-micro text-fg-dimmer [overflow-wrap:anywhere]">
        <Shown text={hit.name} />{hit.version ? <> · v<Shown text={hit.version} /></> : null}{hit.status === "deprecated" ? ` · ${REGISTRY.deprecated}` : ""}
      </span>
      <div className="mt-auto flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1 text-meta text-fg-dimmer"><Icon name="info" size={12} />{REGISTRY.source}</span>
        {hit.installed ? <Tag>Installed</Tag> : (
          <Button size="xs" label={`Add ${hit.name}`} busy={starting === hit.source} onClick={() => start(hit.source)}>Add</Button>
        )}
      </div>
    </li>
  );
}

/** One server that cannot run here: what it is and the registry's case for why, with nothing to tap. */
function CannotRow({ hit }: { hit: RegistryHit }) {
  return (
    <li className="flex flex-col gap-0.5 border-t border-line py-2.5 first:border-t-0">
      <span className="text-ui text-fg"><b><Shown text={hit.title} /></b> <span className="text-fg-dim"><Shown text={REGISTRY.by(hit.publisher)} /></span></span>
      <span className="font-mono text-micro text-fg-dimmer [overflow-wrap:anywhere]"><Shown text={hit.name} /></span>
      {hit.why ? <span className="text-meta text-fg-dim"><Shown text={hit.why} /></span> : null}
    </li>
  );
}

/** The registry's section for the box's words: a line while it searches or when it can't, then the servers that run here and, folded, the ones that do not. */
export function RegistryResults({ words, start, starting, alone }: {
  words: string; start: (source: string) => void; starting: string | null;
  /** The MCP registry filter is on: the section says what the registry is before anything is typed. */
  alone?: boolean;
}) {
  const found = useRegistrySearch(words);
  const head = <h2 className="m-0 text-body font-semibold text-fg">{REGISTRY.title}</h2>;
  if (found.state === "idle" || found.state === "short") {
    if (!alone) return null;
    return (
      <section aria-label={REGISTRY.title} className="flex flex-col gap-1.5">
        {head}
        <p className="m-0 text-meta text-fg-dim">{REGISTRY.intro}</p>
        <p className="m-0 text-meta text-fg-dimmer">{found.state === "short" ? REGISTRY.short : REGISTRY.prompt}</p>
      </section>
    );
  }
  if (found.state === "searching") {
    return <section aria-label={REGISTRY.title} className="flex flex-col gap-1.5">{head}<p role="status" className="m-0 text-meta text-fg-dim">{REGISTRY.searching(found.q)}</p></section>;
  }
  if (found.state === "failed") {
    return (
      <section aria-label={REGISTRY.title} className="flex flex-col gap-1.5">
        {head}
        <div role="alert" className="flex flex-wrap items-center gap-2 text-meta text-stop">
          <span>{REGISTRY.failed(found.why)}</span>
          <Button size="xs" onClick={found.retry}>Retry</Button>
        </div>
      </section>
    );
  }
  const { servers, more, query } = found.found;
  const runs = servers.filter((hit) => hit.installable);
  const cannot = servers.filter((hit) => !hit.installable);
  return (
    <section aria-label={REGISTRY.title} className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        {head}
        <p role="status" className="m-0 text-meta text-fg-dim">{servers.length ? REGISTRY.found(servers.length, query, runs.length) : REGISTRY.none(query)}</p>
      </div>
      {runs.length ? (
        <ul aria-label="servers that can run here" className={CARDS}>
          {runs.map((hit) => <HitCard key={hit.name} hit={hit} start={start} starting={starting} />)}
        </ul>
      ) : null}
      {cannot.length ? (
        <Fold key={query} defaultOpen={!runs.length} label={<span>{REGISTRY.cannot(cannot.length)}</span>} labelClassName="text-ui font-semibold text-fg hover:text-fg-dim">
          <ul aria-label="servers that can't run here yet" className="m-0 mt-1 list-none p-0">{cannot.map((hit) => <CannotRow key={hit.name} hit={hit} />)}</ul>
        </Fold>
      ) : null}
      {more ? <p className="m-0 text-meta text-fg-dimmer">{REGISTRY.more}</p> : null}
    </section>
  );
}
