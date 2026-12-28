/* `models.embedder_on` and `models.embedder` — what lets memory be searched by meaning (`core/memory/adapters/embedder.py`). A switch (`Toggle`), on by default, and the model it uses. Only a model of
 * this machine is ever offered, since a vector is the owner's text in another form: the choices are the embedders Ollama lists here, drawn as a segmented switch when there is more than one
 * and named in the row's words when there is one. Off, memory is searched by its words alone and Today says why. On, `health` (`GET /memory/embedder`) says how many claims have a vector,
 * whether the model is on this machine, and the last failure while any claim has none. */
import { useState } from "react";

import { Said, notSaved } from "../../kernel/ui/feedback";
import { Toggle } from "../../kernel/ui/Field";
import { Seg } from "../../kernel/ui/Seg";
import type { Save, Setting } from "../settings/parts";
import { firstClause } from "./parts";

/** `GET /memory/embedder`. `present` is null before this machine's models were listed; `done` of `total` live claim texts have a vector. */
export type EmbedderHealth = {
  on: boolean; model: string; present: boolean | null; done: number; total: number; last_error: { reason: string; at: number } | null;
};

export function EmbedderRow({ on, model, save, health }: { on: Setting; model?: Setting; save: Save; health?: EmbedderHealth | null }) {
  const [said, setSaid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const enabled = on.value === true;
  const write = (key: string, value: unknown) => {
    setBusy(true); setSaid(null);
    save(key, value).catch((err: unknown) => setSaid(notSaved(err))).finally(() => setBusy(false));
  };
  const name = String(model?.value ?? "nomic-embed-text");
  const several = model && model.choices.length > 1;
  return (
    <>
      <li className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
        <div className="min-w-[11rem] flex-1">
          <p className="m-0 text-ui font-medium text-fg">Find notes by meaning</p>
          <p className="m-0 text-body text-fg-dim">
            <span title={on.help}>{firstClause(on.help)}</span>
            {" · "}<span className="font-mono text-fg" data-testid="embedder-model">{name}</span>
            {on.source !== "set" ? <> · <span>the default</span></> : null}
          </p>
        </div>
        <Toggle label="On" ariaLabel="Find notes by meaning" checked={enabled} busy={busy} onChange={(next) => write(on.key, next)} testId="embedder-switch" />
      </li>
      {several ? (
        <li className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3">
          <p className="m-0 min-w-[11rem] flex-1 text-body text-fg-dim" title={model.help}>{firstClause(model.help)}</p>
          <Seg label="embedding model" value={name} busy={busy} onChange={(key) => write(model.key, key)}
            options={model.choices.map((choice) => ({ key: choice, label: choice, hint: "On this machine" }))} />
        </li>
      ) : null}
      {enabled && health ? (
        <li className="px-4 pb-3 text-body text-fg-dim" data-testid="embedder-health">
          {health.present === false ? <p className="m-0 text-fg">{name} is not installed on this machine: run <span className="font-mono">ollama pull {name}</span>.</p> : null}
          <p className="m-0">{health.done} of {health.total} claims searchable by meaning.</p>
          {health.done < health.total && health.last_error ? <p className="m-0">Last error: {health.last_error.reason}</p> : null}
        </li>
      ) : null}
      {said ? <li className="px-4 pb-3"><Said text={said} bad /></li> : null}
    </>
  );
}
