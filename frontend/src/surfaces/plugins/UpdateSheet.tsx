/* THE SHEET UPDATE OPENS: "Update <name>?", what the update changes, and Cancel and Update. Its own chunk, since Radix rides it (`ui/Sheet.tsx`). What it says is the
 * console's read before anything is fetched (`GET /plugins/{name}/update`): the versions and what each runs, and what the checked list's entry now lets the plugin do
 * that the accepted one did not, in the lines the update's card would print. It says plainly what is only known once the new build is fetched (its tools), and that
 * anything it can newly do still comes as a card first. Update starts the job and opens its page; Escape and the scrim are Cancel, held while the start is out. */
import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { errorText, Said } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { Shown } from "../../kernel/ui/Shown";
import { titleOf } from "../../kernel/lib/pluginName";
import { fetchingWords, UPDATE, cap } from "./words";
import { pageOf } from "./again";
import type { ImageRef, UpdatePreview } from "./types";

const same = (a: ImageRef, b?: ImageRef) => b !== undefined && a.kind === b.kind && a.ref === b.ref && (a.digest ?? "") === (b.digest ?? "")
  && (a.extra ?? []).join(" ") === (b.extra ?? []).join(" ");

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1 border-t border-line px-4 py-3 first:border-t-0">
      <span className="text-meta font-semibold text-fg-dim">{label}</span>
      <div className="text-ui text-fg">{children}</div>
    </div>
  );
}

/** What the plugin runs now and what it would run: the same program, or the new one with what it replaces under it. */
function Program({ preview }: { preview: UpdatePreview }) {
  const to = preview.to?.image;
  /* The same image names the same bytes, but for `bundled`: its source is this OpenAssist's own, and a new build of it is the change. */
  if (to && same(preview.from.image, to)) return <p className="m-0">{to.kind === "bundled" ? UPDATE.rebuilt : UPDATE.sameProgram}</p>;
  const now = fetchingWords(preview.from.image);
  const next = to ? fetchingWords(to) : null;
  return (
    <div className="flex flex-col gap-1">
      {next ? <span className="font-mono text-micro text-fg [overflow-wrap:anywhere]"><Shown text={next.detail} /></span> : null}
      <span className="font-mono text-micro text-fg-dimmer [overflow-wrap:anywhere]">was <Shown text={now.detail} /></span>
    </div>
  );
}

export default function UpdateSheet({ name, onClose }: { name: string; onClose: () => void }) {
  const preview = useResource<UpdatePreview>(() => api<UpdatePreview>(`/plugins/${encodeURIComponent(name)}/update`), [name]);
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const one = preview.data;
  const title = one?.title ?? titleOf(name);
  const start = () => {
    setBusy(true);
    setSaid(null);
    api<{ job: string }>(`/plugins/${encodeURIComponent(name)}/update`, { method: "POST" })
      .then(({ job }) => navigate(`/plugins/install/${encodeURIComponent(job)}`, { state: { again: pageOf(name) } }))
      .catch((e: unknown) => { setSaid(UPDATE.notStarted(errorText(e))); setBusy(false); });
  };
  return (
    <Sheet title={UPDATE.title(title)} description={one ? UPDATE.versions(one.from.version, one.to?.version ?? null) : UPDATE.reading}
      onClose={() => { if (!busy) onClose(); }} width="w-[min(34rem,92vw)]">
      {preview.error ? <div className="px-4 pt-3"><Said text={UPDATE.notStarted(preview.error)} bad plain /></div> : null}
      {one ? (
        <div className="mx-4 mt-3 rounded-m border border-line">
          <Row label={UPDATE.program}><Program preview={one} /></Row>
          <Row label={UPDATE.reach}>
            {one.grows === null ? <p className="m-0">{UPDATE.reachLater}</p> : one.grows.length === 0 ? <p className="m-0">{UPDATE.reachSame}</p> : (
              <>
                <p className="m-0">{UPDATE.reachMore}</p>
                <ul aria-label="what it would newly do" className="m-0 mt-1 list-disc pl-5">{one.grows.map((line) => <li key={line}><Shown text={cap(line)} /></li>)}</ul>
              </>
            )}
          </Row>
          <Row label="Before anything changes">
            <p className="m-0">{UPDATE.card}</p>
            <p className="m-0 mt-1 text-fg-dim">{UPDATE.tools}</p>
          </Row>
        </div>
      ) : null}
      <div className="px-4 pt-3"><Said text={said} bad plain /></div>
      <div className="flex flex-wrap justify-end gap-2 px-4 pb-4 pt-4">
        <Button disabled={busy} title={busy ? "the update is starting" : undefined} onClick={onClose}>{UPDATE.cancel}</Button>
        {one ? <Button primary busy={busy} busyLabel="Starting…" label={`Update ${name} now`} onClick={start}>{UPDATE.confirm}</Button> : null}
      </div>
    </Sheet>
  );
}
