/* The picker behind "Add a fallback": the models an enrolled provider lists now that the chain does not hold yet, grouped by provider with the ones that stay on this machine
 * first, and a search over them. A provider can list a hundred models, so a group shows its first few and says how many more a search would narrow to; nothing is a flat
 * list of hundreds. A tap adds one and closes.
 *
 * THE ENDPOINT'S OWN WORD HIDES, as in the chat's picker: a model that cannot be used (the router has no key for it or has it switched off, or it was asked and the router does not
 * serve it, `lib/usable`) is not on the list at all (no "Show unavailable", and a search does not find it), so a chain is not filled with models that will never
 * answer. Read from `GET /models` when the sheet opens; a read that fails hides nothing. */
import { useState } from "react";

import { api } from "../lib/api";
import { useResource } from "../lib/useResource";
import type { Provider } from "../../surfaces/models/parts";
import { memberSlug, providerWord } from "../lib/words";
import { unusableWhy, type Usability } from "../lib/usable";
import { visible } from "../lib/visible";
import { Field } from "./Field";
import { Pill } from "./kit";
import { Sheet } from "./Sheet";
import { Shown } from "./Shown";

/** How many models of one provider show before the search is asked to narrow them. */
const SHOWN = 8;

export function ModelPicker({ choices, providers, chain, onPick, onClose, title = "Add a fallback", description }: {
  choices: string[]; providers: readonly Provider[]; chain: string; onPick: (model: string) => void; onClose: () => void;
  /** The sheet's heading and line: Models' empty chain opens it as "Choose a model" for its first member. */
  title?: string; description?: string;
}) {
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const bySlug = new Map(providers.map((p) => [p.slug, p]));
  const listed = useResource<{ data?: Usability[] }>(() => api("/models"), []);
  const down = new Map((listed.data?.data ?? []).flatMap((r) => { const why = unusableWhy(r); return why ? [[r.id, why] as const] : []; }));
  /* A model the router cannot serve is not offered at all, and a search does not find it: a list of hundreds of models that will never answer is no list. */
  const matches = choices.filter((c) => !down.has(c) && (!needle || c.toLowerCase().includes(needle)));
  const groups = new Map<string, string[]>();
  for (const model of matches) groups.set(memberSlug(model)[0], [...(groups.get(memberSlug(model)[0]) ?? []), model]);
  /* On this machine first, then by the provider's name: the models a person trusts with their words come before the rest. */
  const ordered = [...groups].sort(([a], [b]) => Number(bySlug.get(b)?.on_machine ?? false) - Number(bySlug.get(a)?.on_machine ?? false) || a.localeCompare(b));
  return (
    <Sheet title={title} place="center" onClose={onClose} description={description ?? `Tried after the models above it in the ${chain}.`}>
      <div className="flex flex-col gap-3 p-4">
        <Field type="search" label="Search models" labelHidden placeholder="Search models" value={q} onChange={(e) => setQ(e.target.value)} />
        {!choices.length ? <p className="m-0 text-body text-fg-dim">Every model an enrolled provider lists is already in it.</p> : null}
        {choices.length && !matches.length ? <p className="m-0 text-body text-fg-dim">No model matches that.</p> : null}
        <div className="flex max-h-[min(26rem,60vh)] flex-col gap-4 overflow-y-auto">
          {ordered.map(([slug, models]) => {
            const provider = bySlug.get(slug);
            const shown = needle ? models : models.slice(0, SHOWN);
            return (
              <section key={slug} aria-label={provider ? providerWord(provider) : slug}>
                <h3 className="m-0 mb-1 flex items-center gap-2 text-meta font-semibold text-fg-dim">
                  {provider ? providerWord(provider) : slug}
                  {provider ? <Pill tone={provider.on_machine ? "here" : "sent"}>{provider.on_machine ? "Local" : "Cloud"}</Pill> : null}
                </h3>
                <ul className="m-0 list-none p-0">
                  {shown.map((model) => (
                    <li key={model}>
                      <button type="button" aria-label={`add ${visible(model)}`} disabled={down.has(model)} onClick={() => onPick(model)}
                        className="flex min-h-11 w-full cursor-pointer items-center gap-2 rounded-in border-0 bg-transparent px-2 py-1.5 text-left font-mono text-ui text-fg
                                   hover:enabled:bg-surface-2 disabled:cursor-default disabled:opacity-50 [overflow-wrap:anywhere]">
                        <span className="min-w-0 flex-1"><Shown text={memberSlug(model)[1]} /></span>
                        {down.has(model) ? <span className="shrink-0 font-sans text-meta text-fg-dimmer"><Shown text={down.get(model)!} /></span> : null}
                      </button>
                    </li>
                  ))}
                </ul>
                {shown.length < models.length ? <p className="m-0 mt-1 px-2 text-meta text-fg-dimmer">{`${models.length - shown.length} more: type to search them.`}</p> : null}
              </section>
            );
          })}
        </div>
      </div>
    </Sheet>
  );
}
