/* "Add a plugin" for a space (also what "Add a source" is when none of the space's plugins takes a folder): the checked list's plugins this space does not name yet, one
 * row each. Choosing one names it in the space (`PUT /spaces/{name}/plugins {add}`), which puts it among the space's Sources and Plugins; a plugin that is not installed then opens its
 * install card, which installs nothing until the owner accepts it, and an installed one is simply used here. Naming a plugin neither installs nor removes anything.
 *
 * Reached only through `lazy()` (the Sheet's Radix rule, as Customize is from the space page). */
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Sheet } from "../../kernel/ui/Sheet";
import { Loaded } from "../../kernel/ui/State";
import type { Checked } from "../plugins/types";
import { BIND } from "./words";

const CHECKED = "checked:";

export default function AddPlugin({ space, named, onNamed, onClose }: {
  space: string;
  /** The sources the space names now, so the sheet offers only the rest. */
  named: string[];
  /** A plugin was named in the space: the page reads the space again, and the sheet is closed by the caller. */
  onNamed: () => void;
  onClose: () => void;
}) {
  const checked = useResource<Checked[]>(() => api<Checked[]>("/plugins/checked"), []);
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const add = (entry: Checked) => {
    setBusy(entry.name);
    setSaid(null);
    /* Two steps and two sentences: naming the plugin in the space, which is done once the route answers, and then (for one that is not installed) starting its install card. */
    api(`/spaces/${encodeURIComponent(space)}/plugins`, { method: "PUT", body: { add: `${CHECKED}${entry.name}` } })
      .then(() => {
        onNamed();
        if (entry.installed) { onClose(); return undefined; }
        return api<{ job: string }>("/plugins/install", { method: "POST", body: { source: `${CHECKED}${entry.name}` } })
          .then(({ job }) => navigate(`/plugins/install/${encodeURIComponent(job)}`))
          .catch((error: unknown) => { setSaid(BIND.namedNotStarted(entry.title, errorText(error))); setBusy(null); });
      }, (error: unknown) => { setSaid(BIND.notAdded(errorText(error))); setBusy(null); });
  };
  return (
    <Sheet title={BIND.title} description={BIND.hint} onClose={onClose} width="w-[min(34rem,92vw)]">
      <div className="px-4 pb-4 pt-3">
        <Loaded resource={checked} read="the checked list" skeleton={2} skeletonShape="row" empty={{ title: BIND.none }}
          isEmpty={(list) => list.filter((e) => !named.includes(`${CHECKED}${e.name}`)).length === 0}>
          {(list) => (
            <ul aria-label={BIND.title} className="m-0 list-none overflow-hidden rounded-l border border-line p-0">
              {list.filter((e) => !named.includes(`${CHECKED}${e.name}`)).map((entry) => (
                <li key={entry.name} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
                  <PluginAvatar name={entry.title} />
                  <div className="min-w-0 flex-1">
                    <b className="block break-words text-lead font-medium text-fg">{entry.title}</b>
                    <div className="break-words text-body text-fg-dim">{entry.blurb ?? ""}</div>
                    <div className="text-meta text-fg-dimmer">{entry.installed ? BIND.installed : BIND.notInstalled}</div>
                  </div>
                  <Button size="xs" label={`${BIND.add} ${entry.title}`} busy={busy === entry.name} busyLabel={BIND.adding} disabled={busy !== null}
                    title={`${BIND.add} ${entry.title}`} onClick={() => add(entry)}>{entry.installed ? BIND.use : BIND.add}</Button>
                </li>
              ))}
            </ul>
          )}
        </Loaded>
        <Said text={said} bad />
        <div className="mt-4 flex justify-end"><Button ghost onClick={onClose}>Close</Button></div>
      </div>
    </Sheet>
  );
}
