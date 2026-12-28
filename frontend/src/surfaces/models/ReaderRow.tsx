/* `models.reader_class` — the model that reads each web page, so the chat model is handed a short answer and never
 * the page (`core/inference/resolve.py`). The choices are the registry's own: `auto`, `local`, `chat` and each
 * model the install offers. `auto` is what nothing-picked means and the lever's help says what it is on this machine;
 * a pick is the owner's, stored as itself, so it is never swapped when a model goes away (the run says so instead).
 *
 * THE THREE KINDS ARE A SWITCH and a specific model is the model menu (`ui/ModelMenu`, the one the composer and a task use): grouped, searchable, and listing only the models that can be used (a
 * model the router cannot serve is not on it, the owner's current pick always is), so the page does not carry a dropdown of every id a provider lists. */
import { useState } from "react";

import { AUTO_MODEL, useModelChoices } from "../../kernel/lib/modelchoice";
import { memberSlug } from "../../kernel/lib/words";
import { Said, saidOf } from "../../kernel/ui/feedback";
import { ModelMenu } from "../../kernel/ui/ModelMenu";
import { Seg } from "../../kernel/ui/Seg";
import type { Save, Setting } from "../settings/parts";
import { firstClause } from "./parts";

/** The three classes the registry names, in the words a person says them; a model is shown as `<provider>/<model>`, as the chain lists it. The value saved is always the choice itself. */
export const READER_WORDS: Record<string, string> = { auto: "Auto", local: "A model on this machine", chat: "The chat model" };

/** What the switch's segments say: shorter than the lever's own words, which a menu row and the line under the page's title still use. */
const KINDS = [{ key: "auto", label: "Auto" }, { key: "local", label: "On this machine" }, { key: "chat", label: "The chat model" }];

export function ReaderRow({ row, save }: { row: Setting; save: Save }) {
  const [said, setSaid] = useState<string | null>(null);
  const choices = useModelChoices();
  const value = String(row.value ?? "");
  const kind = Object.hasOwn(READER_WORDS, value);
  /* A pick the choices no longer list (its provider was forgotten) stays on screen as itself, said gone: a menu given a value it cannot find would otherwise read as Auto. */
  const gone = Boolean(value) && !kind && !row.choices.includes(value);
  const pick = (next: string) => {
    if (next === value) return;
    setSaid(null);
    save(row.key, next).catch((err: unknown) => setSaid(saidOf(err)));
  };
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-[11rem] flex-1">
        <p className="m-0 text-ui font-medium text-fg">Reads web pages and attachments</p>
        {/* One clause: while Auto is in force the answer is who it reads with, the lever's own closing sentence. */}
        <p className="m-0 text-body text-fg-dim" title={row.help}>
          {(value === "auto" && /Auto reads with .+ here\.?$/.exec(row.help)?.[0]) || firstClause(row.help)}
        </p>
        <Said text={said} bad />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Seg label="page reader" options={KINDS} value={kind ? value : ""} onChange={pick} />
        <ModelMenu value={kind ? "" : value} onChange={(id) => pick(id === AUTO_MODEL ? "auto" : id)} models={choices.models.data?.data ?? []} chain={choices.chain.data}
          label={kind ? "A specific model" : gone ? `${memberSlug(value)[1]} · gone` : memberSlug(value)[1]} title={gone ? `${value} is not offered now: pick another` : "Read with one model of yours"} />
      </div>
      {row.source !== "set" ? <span className="text-meta text-fg-dimmer">the default</span> : null}
    </li>
  );
}
