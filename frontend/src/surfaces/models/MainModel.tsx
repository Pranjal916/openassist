/* The chat chain while it is empty: one decision, said plainly. "Main model" with a "Choose a model" button that opens the same picker "Add a fallback" does (the models an
 * enrolled provider lists now), and "Backup model (optional)", which waits for a main model. A pick writes `models.chain` as a one-model list through `PUT /settings`, and
 * from then on the page draws the chain itself (`ChainRow`), where the backups are added. */
import { lazy, Suspense, useState } from "react";

import { Said, saidOf } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import type { Save, Setting } from "../settings/parts";
import type { Provider } from "./parts";

const ModelPicker = lazy(() => import("../../kernel/ui/ModelPicker").then((m) => ({ default: m.ModelPicker })));

const PLATE = "m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest";
const ROW = "flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0";

export function NoMainModel({ row, save, providers = [] }: { row: Setting; save: Save; providers?: Provider[] }) {
  const [picking, setPicking] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const choices = row.choices;
  const pick = (model: string) => {
    setPicking(false);
    setSaid(null);
    save(row.key, [model]).catch((e: unknown) => setSaid(saidOf(e)));
  };
  return (
    <>
      <ul className={PLATE} aria-label="chat models">
        <li className={ROW} data-testid="main-model">
          <div className="min-w-[11rem] flex-1">
            <p className="m-0 text-ui font-medium text-fg">Main model</p>
            <p className="m-0 text-body text-fg-dim"><span className="text-signal">No model chosen yet.</span> It answers your chats. Until you choose one, chat cannot reply.</p>
            {choices.length ? null : <p className="m-0 text-meta text-fg-dimmer">First connect a provider under Providers below. Its models then show here.</p>}
            <Said text={said} bad />
          </div>
          <Button primary disabled={!choices.length} title={choices.length ? undefined : "connect a provider first"} onClick={() => setPicking(true)}>Choose a model</Button>
        </li>
        <li className={ROW} data-testid="backup-model">
          <div className="min-w-[11rem] flex-1">
            <p className="m-0 text-ui font-medium text-fg">Backup model (optional)</p>
            <p className="m-0 text-body text-fg-dim">Answers when the main model is down or busy. Choose a main model first.</p>
          </div>
        </li>
      </ul>
      {picking ? (
        <Suspense fallback={null}>
          <ModelPicker choices={choices} providers={providers} chain="chat chain" title="Choose a model"
            description="This model answers your chats. You can add a backup after." onClose={() => setPicking(false)} onPick={pick} />
        </Suspense>
      ) : null}
    </>
  );
}
