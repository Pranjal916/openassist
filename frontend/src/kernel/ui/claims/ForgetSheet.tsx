/* Forget this? The claim, and under it every claim that was built from it, read fresh when the sheet opens, since a curation run may have
 * built one since the page was read. Then where its words still are: the owner's phrases (the claim's words to start), counted exactly in each
 * store a forget leaves alone, so nothing says "gone" while a past chat still holds them. Cancel comes before Forget, which says how many it
 * takes. Undo is on the toast that follows. Reached only from a lazy import. */
import { useState } from "react";

import type { Claim, Remains } from "../../../contract/wire";
import { api } from "../../lib/api";
import { useResource } from "../../lib/useResource";
import { Button } from "../kit";
import { Sheet } from "../Sheet";
import { Skeleton } from "../State";

import { LabelTag } from "./parts";
import { FORGET, sourceLine } from "./words";

const lines = (text: string) => text.split("\n").map((p) => p.trim()).filter(Boolean);

export default function ForgetSheet({ claim, onForget, onClose }: {
  claim: Claim; onForget: (claim: Claim, phrases: string[]) => Promise<void>; onClose: () => void;
}) {
  const built = useResource<{ claims: Claim[] }>(
    () => api<{ claims: Claim[] }>(`/memory/claims/${encodeURIComponent(claim.id)}/derived`), [claim.id]);
  const [words, setWords] = useState(claim.text);
  const [asked, setAsked] = useState(claim.text);
  const remains = useResource<Remains>(
    () => api<Remains>("/memory/remains", { method: "POST", body: { phrases: lines(asked) } }), [asked]);
  const [busy, setBusy] = useState(false);
  const kids = built.data?.claims ?? [];
  const ready = built.data !== null;
  const chats = remains.data?.held.find((h) => h.store === "chats")?.count;
  return (
    <Sheet title={FORGET.title} onClose={onClose} description={`“${claim.text}”`} width="w-[min(30rem,92vw)]">
      <div className="px-4 pt-3">
        {!ready && !built.error ? <Skeleton lines={2} /> : null}
        {built.error ? (
          <p role="alert" className="m-0 text-ui text-stop">Could not check what was built from it: {built.error}. Nothing is forgotten until you tap Forget.</p>
        ) : null}
        {ready && kids.length ? (
          <>
            <p className="m-0 mb-1 text-ui font-semibold text-fg-dim">{FORGET.also}</p>
            <ul aria-label="also forgotten" className="m-0 mb-3 flex list-none flex-col gap-1.5 border-l-2 border-line-hi p-0 pl-3 text-ui">
              {kids.map((k) => <li key={k.id}>{k.text} <LabelTag label={k.label} /></li>)}
            </ul>
          </>
        ) : null}
        {ready && !kids.length ? <p className="m-0 text-ui text-fg-dim">{FORGET.nothing}</p> : null}
        <label className="mt-3 block text-ui font-semibold text-fg-dim">{FORGET.phrases}
          <textarea value={words} onChange={(e) => setWords(e.target.value)} rows={2}
            className="mt-1 block w-full rounded border border-line bg-surface-2 px-3 py-1.5 text-meta font-normal text-fg focus:border-brand focus:outline-none" />
        </label>
        <div className="mt-2 flex items-start justify-between gap-2">
          <div className="min-w-0 text-ui">
            <p className="m-0 font-semibold text-fg-dim">{FORGET.where}</p>
            {remains.error ? <p role="alert" className="m-0 text-stop">Could not count: {remains.error}</p> : null}
            {!remains.data && !remains.error ? <Skeleton lines={1} /> : null}
            {remains.data ? (
              <ul aria-label="where the words still are" className="m-0 list-none p-0 text-fg-dim">
                {remains.data.held.map((h) => <li key={h.store}>{FORGET.held(h.store, h.count)}</li>)}
              </ul>
            ) : null}
          </div>
          <Button ghost size="xs" disabled={words === asked || !lines(words).length} onClick={() => setAsked(words)}>{FORGET.recount}</Button>
        </div>
        {chats ? <p className="m-0 mt-2 text-ui text-fg">{FORGET.findable}</p> : null}
        <p className="m-0 mt-2 text-ui text-fg-dimmer">
          {FORGET.literal} {remains.data ? FORGET.untouched(remains.data.untouched) : null}
        </p>
        <p className="m-0 mt-3 text-ui italic text-fg-dimmer">{FORGET.stays(sourceLine(claim).text)}</p>
      </div>
      <div className="flex flex-wrap justify-end gap-2 p-4">
        <Button ghost size="xs" onClick={onClose}>{FORGET.cancel}</Button>
        <button type="button" disabled={busy || (!ready && !built.error) || !lines(words).length} aria-busy={busy || undefined}
          onClick={() => { setBusy(true); void onForget(claim, lines(words)).finally(() => setBusy(false)); }}
          className="h-9 cursor-pointer rounded-sm border border-stop bg-stop px-3.5 max-nav:min-h-11 text-ui font-semibold text-bg
                     hover:enabled:opacity-90 disabled:cursor-default disabled:opacity-40">
          {FORGET.confirm(kids.length)}
        </button>
      </div>
    </Sheet>
  );
}
