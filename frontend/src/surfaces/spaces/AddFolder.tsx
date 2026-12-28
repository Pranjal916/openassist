/* The "Add a folder" sheet of a space's Sources (the prototype's, `addFolderSheet`): the owner walks the folders of this machine in the shared tree
 * (`kernel/ui/FolderTree`, the plugin page's picker), chooses the access, and adds the folder it is in to the plugin's folder slot with
 * `POST /plugins/{name}/folders`. The route is the one writer of a plugin's folders, so its rules are the sheet's: a mode may tighten the slot's ceiling and
 * never widen it, a high tier's folders are read-only, a full slot is a 409, and a refusal is shown as the route's sentence. Whether the broker will mount the
 * folder is the broker's, and the tree offers only folders it would give. Read-only until widened: a first folder starts with the least reach.
 *
 * Reached only through `lazy()` (the Sheet's Radix rule, as Customize is from the space page). A sheet is static: it takes no motion of its own. */
import { useState } from "react";

import type { Mode } from "../plugins/types";
import { api } from "../../kernel/lib/api";
import { Said, declined, errorText, notSaved } from "../../kernel/ui/feedback";
import { FolderTree, leaf, useFolderWalk } from "../../kernel/ui/FolderTree";
import { Button } from "../../kernel/ui/kit";
import { Seg } from "../../kernel/ui/Seg";
import { Sheet } from "../../kernel/ui/Sheet";
import { ADD_FOLDER } from "./words";

export default function AddFolder({ plugin, title, ceiling, high, onAdded, onClose }: {
  /** The plugin's name, which the route is under, and the title the sheet says it by. */
  plugin: string;
  title: string;
  /** The widest the slot was accepted with: a folder may be read-only under a read-write slot and never the other way. */
  ceiling: Mode;
  /** The plugin is held to a high tier, whose folders are read-only whatever it declared. */
  high: boolean;
  /** The folder was added: the list is read again and the sheet closed by the caller. */
  onAdded: () => void;
  onClose: () => void;
}) {
  const walk = useFolderWalk("");
  const { list } = walk;
  const [mode, setMode] = useState<Mode>("ro");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const ready = !!list && list.pickable;

  const add = () => {
    if (!list || !list.pickable || busy) return;
    setBusy(true);
    setSaid(null);
    /* A mode goes only where it tightens what the slot was accepted with: an absent one is the ceiling, as the plugin page saves it. */
    api(`/plugins/${encodeURIComponent(plugin)}/folders`, { method: "POST", body: { host_dir: list.path, ...(mode === ceiling ? {} : { mode }) } })
      .then(() => onAdded())
      .catch((e: unknown) => setSaid(declined(e) ? notSaved(e) : ADD_FOLDER.notAdded(errorText(e))))
      .finally(() => setBusy(false));
  };

  return (
    <Sheet title={ADD_FOLDER.title} onClose={onClose} width="w-[min(38rem,92vw)]" description={ADD_FOLDER.sees(title)}>
      <div className="px-4 pb-4 pt-3">
        <FolderTree walk={walk} />
        <div className="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <span className="text-ui font-medium text-fg">{ADD_FOLDER.access}</span>
          {ceiling === "rw" ? (
            <span className="mode-seg">
              <Seg label={ADD_FOLDER.access} value={mode} onChange={setMode}
                options={[{ key: "ro", label: ADD_FOLDER.ro }, { key: "rw", label: ADD_FOLDER.rw, disabled: high, hint: high ? ADD_FOLDER.high : undefined }]} />
            </span>
          ) : <span className="text-meta text-fg-dim">{ADD_FOLDER.declaredRo(title)}</span>}
        </div>
        {ceiling === "rw" && high ? <p className="m-0 mt-1.5 text-meta text-fg-dim">{ADD_FOLDER.high}</p> : null}
        <p className="m-0 mt-3 text-meta text-fg-dim">{ADD_FOLDER.note(title)}</p>
        <Said text={said} bad />
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <Button ghost onClick={onClose}>{ADD_FOLDER.cancel}</Button>
          <Button primary busy={busy} busyLabel={ADD_FOLDER.adding} disabled={!ready} title={ADD_FOLDER.pick} onClick={add}>
            {ready ? ADD_FOLDER.add(leaf(list.path)) : ADD_FOLDER.addNone}
          </Button>
        </div>
      </div>
    </Sheet>
  );
}
