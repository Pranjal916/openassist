/* Edit exclusions: the names and paths the index never lists or reads. The shipped ones are shown and stay (a key, `.env`, `.git` are not the owner's to turn on); the owner adds
 * their own and takes their own away. A save replaces the list (`PUT /spaces/{name}/files/exclusions`), has every folder listed again, and tells the route's own sentence when a
 * pattern is refused. Reached only through `lazy()` (the Sheet's Radix rule). */
import { useState, type FormEvent } from "react";

import type { SpaceFiles } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { Tag } from "../../kernel/ui/Tag";
import { DOCS } from "./words";

export default function EditExclusions({ name, files, onSaved, onClose }: { name: string; files: SpaceFiles; onSaved: () => void; onClose: () => void }) {
  const [own, setOwn] = useState<string[]>(files.never.own);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const add = (event: FormEvent) => {
    event.preventDefault();
    const next = text.trim();
    if (!next || own.includes(next) || own.length >= files.never.max) return;
    setOwn([...own, next]);
    setText("");
  };
  const save = () => {
    setBusy(true); setSaid(null);
    api(`/spaces/${encodeURIComponent(name)}/files/exclusions`, { method: "PUT", body: { patterns: own } })
      .then(() => onSaved())
      .catch((e: unknown) => setSaid(DOCS.edit.notSaved(errorText(e))))
      .finally(() => setBusy(false));
  };
  return (
    <Sheet title={DOCS.edit.title} onClose={onClose} width="w-[min(34rem,92vw)]" description={DOCS.edit.hint}>
      <div className="px-4 pb-4 pt-3">
        <div className="flex flex-wrap gap-1.5" aria-label="shipped patterns">
          {files.never.shipped.map((p) => <Tag key={p}><span className="font-mono">{p}</span></Tag>)}
        </div>
        <h3 className="m-0 mb-1 mt-4 text-ui font-semibold text-fg">{DOCS.never.own}</h3>
        {own.length === 0 ? <p className="m-0 text-body text-fg-dim">{DOCS.edit.none}</p> : (
          <ul className="m-0 flex list-none flex-col p-0" aria-label="your patterns">
            {own.map((p) => (
              <li key={p} className="flex min-h-11 items-center gap-2 border-t border-line first:border-t-0">
                <span className="min-w-0 flex-1 break-all font-mono text-ui text-fg">{p}</span>
                <button type="button" aria-label={DOCS.edit.remove(p)} title={DOCS.edit.remove(p)} onClick={() => setOwn(own.filter((x) => x !== p))}
                  className="inline-grid size-11 shrink-0 cursor-pointer place-items-center rounded-sm border-0 bg-transparent text-fg-dim hover:bg-surface-3 hover:text-fg nav:size-8">
                  <Icon name="trash" size={16} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={add} className="mt-3 flex gap-2">
          <label className="sr-only" htmlFor="exclusion">{DOCS.edit.patternLabel}</label>
          <input id="exclusion" value={text} onChange={(e) => setText(e.target.value)} placeholder={DOCS.edit.placeholder} maxLength={120}
            className="h-11 min-w-0 flex-1 rounded-sm border border-line-ctl bg-surface px-3 font-mono text-ui text-fg placeholder:text-fg-dimmer focus:border-brand" />
          <Button type="submit" disabled={!text.trim() || own.length >= files.never.max}>{DOCS.edit.add}</Button>
        </form>
        <Said text={said} bad />
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <Button ghost onClick={onClose}>{DOCS.edit.cancel}</Button>
          <Button primary busy={busy} busyLabel={DOCS.edit.saving} onClick={save}>{DOCS.edit.save}</Button>
        </div>
      </div>
    </Sheet>
  );
}
