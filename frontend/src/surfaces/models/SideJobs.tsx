/* The side jobs on the chat model, in one tap, and the safety check's model on this page.
 *
 * Each side job has a lever, on two pages, and a trace row alone does not say so. `SideJobs` writes every one of them to the chat model in one
 * `PUT /settings` when the owner taps it: the page reader to `chat`, the safety check to `chain` (the run's own models), the summariser to `chat/*` (it follows
 * the chain) and the utility model, which has no such marker, to the first model of the chain as it stands. A job stays a role the owner points at any model:
 * nothing here says local or cloud, nothing is written until the tap, and every row below can still be changed on its own. `ReviewerRow` is Settings › Safety's
 * `models.reviewer` picker, drawn here too so every side job is on the Models page. */
import { useState } from "react";

import { AUTO_MODEL, useModelChoices } from "../../kernel/lib/modelchoice";
import { memberSlug, REVIEWER_AUTO, reviewerPlace, reviewerWords } from "../../kernel/lib/words";
import { Said, saidOf } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { ModelMenu } from "../../kernel/ui/ModelMenu";
import type { Save, Setting } from "../settings/parts";

/** The values that put every side job on the chat model whose first member is `first`. */
export function sideJobsOnChat(first: string): Record<string, unknown> {
  return { "models.reader_class": "chat", "models.reviewer": REVIEWER_AUTO, "models.summariser": "chat/*", "models.utility": first };
}

export function SideJobs({ chain, byKey, saveAll }: {
  chain: Setting | undefined; byKey: Map<string, Setting>; saveAll: (values: Record<string, unknown>) => Promise<void>;
}) {
  const [said, setSaid] = useState<string | null>(null);
  const first = Array.isArray(chain?.value) && typeof chain.value[0] === "string" ? chain.value[0] : "";
  const wanted = first ? sideJobsOnChat(first) : {};
  const done = Boolean(first) && Object.entries(wanted).every(([key, value]) => byKey.get(key)?.value === value);
  const use = () => {
    setSaid(null);
    saveAll(wanted).catch((err: unknown) => setSaid(saidOf(err)));
  };
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
      <div className="min-w-[11rem] flex-1">
        <p className="m-0 text-ui font-medium text-fg">All side jobs on your chat model</p>
        <p className="m-0 text-body text-fg-dim" data-testid="side-jobs-state">
          {!first ? "Choose a main model first."
            : done ? `The page reader, the safety check, the summariser and the utility model use ${memberSlug(first)[1]}, your chat model.`
              : `The page reader, the safety check, the summariser and the utility model can all use ${memberSlug(first)[1]}, your chat model. Each can still be changed below.`}
        </p>
        <Said text={said} bad />
      </div>
      {first && !done ? <Button size="xs" onClick={use}>Use my chat model for all side jobs</Button> : null}
    </li>
  );
}

/** `models.reviewer`: the second model that reads a card's call before the owner does. Auto is `chain`, the run's own models; the sentence is `reviewerWords`'. */
export function ReviewerRow({ lever, save }: { lever: Setting; save: Save }) {
  const choices = useModelChoices();
  const [said, setSaid] = useState<string | null>(null);
  const value = typeof lever.value === "string" && lever.value !== REVIEWER_AUTO ? lever.value : AUTO_MODEL;
  const pick = (id: string) => {
    if (id === value) return;
    setSaid(null);
    save(lever.key, id === AUTO_MODEL ? REVIEWER_AUTO : id).catch((err: unknown) => setSaid(saidOf(err)));
  };
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-[11rem] flex-1">
        <p className="m-0 text-ui font-medium text-fg">Safety check</p>
        <p className="m-0 text-body text-fg-dim">{reviewerWords(reviewerPlace(lever.value, choices.models.data?.data ?? [])).safety}</p>
        <Said text={said} bad />
      </div>
      <ModelMenu value={value} onChange={pick} models={choices.models.data?.data ?? []} chain={choices.chain.data}
        label={value === AUTO_MODEL ? "Auto" : memberSlug(value)[1]} title="The model for the safety check" />
    </li>
  );
}
