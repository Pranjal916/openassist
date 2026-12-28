/* A job that runs on one model the owner picks, on any provider they connected: the same row for every such job, so the next one (the summariser) is an entry in `JOBS` and no new component.
 *
 * A JOB IS A ROLE, NEVER A PLACE. Nothing here says a job is local or cloud: the row names the model it uses and says plainly where that one runs, and leaving it alone keeps the default shown
 * in the same words. The pick is the model menu's (`ui/ModelMenu`, without Auto, which is the chat chain's): any model that can be used. "Use the default" puts the lever back
 * (`DELETE /settings/<key>`). */
import { useState } from "react";

import { useModelChoices } from "../../kernel/lib/modelchoice";
import { reviewerWords, memberSlug } from "../../kernel/lib/words";
import { Said, saidOf } from "../../kernel/ui/feedback";
import { Button, Pill } from "../../kernel/ui/kit";
import { ModelMenu, shortModel } from "../../kernel/ui/ModelMenu";
import { Shown } from "../../kernel/ui/Shown";
import type { Save, Setting } from "../settings/parts";
import type { Provider, Role } from "./parts";

/** The jobs drawn as one-model rows, in the order the page shows them: the lever, the role it answers, its name and one plain sentence for what it does. `follows` is for a job whose default is
 *  not a model of its own: the value the lever holds then, and what the row says in its place. */
export const JOBS: readonly { key: string; role: Role["role"]; title: string; does: string; follows?: { value: string; says: string } }[] = [
  /* Its sentence is `reviewerWords`' (`kernel/lib/reviewerWords`), from `models.reviewer`, which decides whether it also does the check a card shows: Models passes it. */
  { key: "models.utility", role: "utility", title: "Utility", does: reviewerWords("auto").utility },
  { key: "models.summariser", role: "summariser", title: "Summariser", follows: { value: "chat/*", says: "your chat model" },
    does: "Writes the summary of a long chat so it can carry on, and the chat waits while it writes. Until you pick one it is your chat model; a faster model makes the wait shorter. Any model works, and the one you pick is sent the whole conversation." },
];

export function JobRow({ row, job, save, reset, providers = [], does }: {
  row: Setting; job: (typeof JOBS)[number]; save: Save; reset: () => Promise<void>;
  /** The catalog, so the row can say whether the model runs on this machine. */
  providers?: Provider[];
  /** What the job does, when another lever decides part of it (Utility's share of the safety check is `models.reviewer`'s); else `job.does`. */
  does?: string;
}) {
  const [said, setSaid] = useState<string | null>(null);
  const choices = useModelChoices();
  const value = String(row.value ?? "");
  const isDefault = row.source !== "set";
  const follows = job.follows !== undefined && value === job.follows.value;
  const provider = follows ? undefined : providers.find((p) => p.slug === memberSlug(value)[0]);
  const pick = (id: string) => {
    if (id === value) return;
    setSaid(null);
    save(row.key, id).catch((err: unknown) => setSaid(saidOf(err)));
  };
  return (
    <li data-role={job.role} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-[11rem] flex-1">
        <p className="m-0 text-ui font-medium text-fg">{job.title}</p>
        <p className="m-0 text-body text-fg-dim">
          Uses <span className="font-mono text-fg" data-testid={`${job.role}-model`}>{follows ? job.follows!.says : value ? <Shown text={value} /> : "no model yet"}</span>
          {isDefault && value ? " · the default" : ""}
        </p>
        <p className="m-0 text-meta text-fg-dimmer" title={row.help}>{does ?? job.does}</p>
        <Said text={said} bad />
      </div>
      {provider ? <Pill tone={provider.on_machine ? "here" : "sent"}>{provider.on_machine ? "Local" : "Cloud"}</Pill> : null}
      <div className="flex flex-wrap items-center gap-2">
        <ModelMenu noAuto name={`model for ${job.title}`} value={follows ? "" : value} onChange={pick} models={choices.models.data?.data ?? []} chain={choices.chain.data}
          label={follows ? job.follows!.says : value ? shortModel(value) : "Pick a model"} title={`The model for ${job.title.toLowerCase()}`} />
        {!isDefault ? (
          <Button size="xs" ghost label={`Use the default for ${job.title}`}
            onClick={() => { setSaid(null); reset().catch((err: unknown) => setSaid(saidOf(err))); }}>Use the default</Button>
        ) : null}
      </div>
    </li>
  );
}
