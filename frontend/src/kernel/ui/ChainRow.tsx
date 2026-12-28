/* chat models, in order — `models.chain`, each member's health from `GET /models/chain`,
 * reordered, removed and added from the models an enrolled provider lists now (the page narrows
 * `choices` to `GET /models/roles`'s), written through `PUT /settings`. Test is one real call to the
 * first member, the same probe `openassist providers test` makes.
 *
 * `models.background` (the chain for work nobody is watching, drawn on the Models page) reorders, adds and removes
 * exactly the same way and shares this component with `withHealth={false}`: `GET
 * /models/chain` describes the CHAT chain only (`core/inference/chain.describe`), so showing its
 * answer beside the background chain's members — or its "no chain is set" note, which is about
 * `models.chain` — would be naming the wrong list. Test still works with health off: it
 * calls the member's own provider, not the chain endpoint.
 *
 * `name` IS IN EVERY CONTROL'S ACCESSIBLE NAME. The Models page draws two of these rows, and one
 * model can sit in both chains, so "Test", "add a model" and "remove <model>" would each name
 * two controls — a screen reader, or a test asking for one, could not tell which list it acts
 * on.
 *
 * A member `choices` no longer lists is gone (its provider was forgotten), and the row says so. A member `held` (a backup the owner never kept, `GET /models/resolved`)
 * does not answer: its row says "Not in use yet" with Use as fallback, which writes the chain as it stands and so keeps it (Undo writes it without the backups), and Remove. */
import { lazy, Suspense, useState } from "react";

import type { Chain, Provider } from "../../surfaces/models/parts";
import type { Save, Setting } from "../../surfaces/settings/parts";
import { api } from "../lib/api";
import { healthWords } from "../lib/modelchoice";
import { markerWords, memberSlug, providerWord, slowStartWords, windowWords } from "../lib/words";
import { useResource } from "../lib/useResource";
import { visible } from "../lib/visible";
import { Said, saidOf } from "./feedback";
import { Icon } from "./Icon";
import { Button, Pill } from "./kit";
import { Shown } from "./Shown";
import { Toast } from "./Toast";

/* The picker is a sheet, so its chunk loads when the owner taps Add a fallback and not with the page. */
const ModelPicker = lazy(() => import("./ModelPicker").then((m) => ({ default: m.ModelPicker })));

const PLATE = "overflow-hidden rounded-card bg-surface shadow-rest";

export function ChainRow({ row, save, name, withHealth = true, providers = [], keepOne = withHealth, autoMeans, held = [] }: {
  row: Setting; save: Save;
  /** Which chain this is, as it reads in a sentence: "chat chain", "background chain". */
  name: string;
  withHealth?: boolean;
  /** The catalog, so a member names its provider and says whether its words stay here; a chain draws without it. */
  providers?: Provider[];
  /** The chat chain always holds a model, since a turn with none is refused: its last member cannot be removed. The background chain may be empty, and `auto` then answers. */
  keepOne?: boolean;
  /** What a chain left empty uses, in words ("your chat models"), so an empty row says which model answers and not only that none was picked. */
  autoMeans?: string;
  /** The backups the owner never kept: they do not answer until kept. */
  held?: readonly string[];
}) {
  const health = useResource<Chain>(
    () => (withHealth ? api<Chain>("/models/chain") : Promise.resolve({})), [withHealth]);
  const members = Array.isArray(row.value) ? row.value.map(String) : [];
  const [picking, setPicking] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [testing, setTesting] = useState(false);
  /* What the last change was and the list it came from: the toast offers the way back until it goes. */
  const [undo, setUndo] = useState<{ words: string; before: string[] } | null>(null);
  /* `before` is what Undo writes back: the list as it answered, which for Use as fallback is the chain without its held backups. */
  const write = (next: string[], words?: string, before: string[] = members) => {
    setSaid(null);
    setUndo(null);
    save(row.key, next).then(() => { if (withHealth) health.reload(); if (words) setUndo({ words, before }); })
      .catch((e: unknown) => setSaid({ text: saidOf(e), bad: true }));
  };
  const up = (i: number) => {
    const next = [...members];
    const [one] = next.splice(i, 1);
    if (one === undefined) return;
    next.splice(i - 1, 0, one);
    write(next, `${visible(one)} moved up.`);
  };
  const test = () => {
    const first = members[0];
    if (!first) return;
    const [slug, model] = memberSlug(first);
    setTesting(true);
    setSaid(null);
    api<{ model?: string; substituted?: boolean; latency_ms?: number; requested?: string }>(
      `/providers/${encodeURIComponent(slug)}/test`, { method: "POST", body: { model } })
      .then((r) => setSaid({ text: r.substituted
        ? `asked for ${r.requested}; ${r.model} answered in ${((r.latency_ms || 0) / 1000).toFixed(1)} s`
        : `answered as itself in ${((r.latency_ms || 0) / 1000).toFixed(1)} s` }))
      .catch((e: unknown) => setSaid({ text: saidOf(e), bad: true }))
      .finally(() => setTesting(false));
  };
  const healthOf = new Map((health.data?.chain || []).map((m) => [m.model, m]));
  const bySlug = new Map(providers.map((p) => [p.slug, p]));
  const addable = row.choices.filter((c) => !members.includes(c));
  const full = row.maximum !== null && members.length >= row.maximum;
  return (
    <div className={PLATE}>
      {members.length ? (
        <ol className="m-0 list-none p-0" data-testid="model-chain" aria-label={`the ${name}, in order`}>
          {members.map((member, i) => {
            const h = healthOf.get(member);
            const gone = !row.choices.includes(member);
            const provider = bySlug.get(memberSlug(member)[0]);
            const word = gone ? "gone · pick another" : !h ? "" : healthWords(h);
            const slow = slowStartWords(h?.typical_ms);
            const last = keepOne && members.length === 1;
            const idle = held.includes(member);
            const named = markerWords(member)?.name ?? visible(member);
            return (
              <li key={member} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-line px-4 py-3 first:border-t-0">
                <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-m bg-surface-3 text-ui font-bold text-fg-dim tnum">{i + 1}</span>
                <div className="min-w-[11rem] flex-1">
                  <p className="m-0 text-ui font-medium text-fg [overflow-wrap:anywhere]">{markerWords(member)?.name ?? <Shown text={member} />}</p>
                  <p className="m-0 text-body text-fg-dim">
                    {markerWords(member) ? `${markerWords(member)!.note} · ` : provider ? `${providerWord(provider)} · ` : ""}{idle ? <span className="text-signal">Not in use yet</span> : i === 0 ? "first choice" : "if the one above fails"}
                    {word ? <> · <span className={gone || (h && (!h.available || h.last_failed)) ? "text-stop" : ""} title={h?.last_error || undefined}>{word}</span></> : null}
                    {slow ? <> · <span className="text-signal" title="Its first word usually takes this long, so a turn that falls through to it waits that long.">{slow}</span></> : null}
                    {h?.window ? <> · <span title="How much one request to it may hold. Set it on the provider's sheet below.">{windowWords(h.window)}</span></> : null}
                  </p>
                </div>
                {provider ? <Pill tone={provider.on_machine ? "here" : "sent"}>{provider.on_machine ? "Local" : "Cloud"}</Pill> : null}
                {idle ? (
                  <span className="flex gap-1">
                    <Button size="xs" label={`Use ${named} as a fallback`} onClick={() => write(members, `${named} kept as a fallback.`, members.filter((m) => !held.includes(m)))}>Use as fallback</Button>
                    <Button size="xs" label={`remove ${named} from the ${name}`} onClick={() => write(members.filter((m) => m !== member), `${named} removed.`)}>Remove</Button>
                  </span>
                ) : <span className="flex gap-1">
                  <Button size="xs" ghost label={`move ${markerWords(member)?.name ?? visible(member)} up the ${name}`} disabled={i === 0} title={i === 0 ? "it is already first" : undefined}
                    onClick={() => up(i)}><Icon name="arrow-up" size={14} /></Button>
                  <Button size="xs" ghost label={`remove ${markerWords(member)?.name ?? visible(member)} from the ${name}`} disabled={last}
                    title={last ? `a ${name} keeps at least one model` : undefined}
                    onClick={() => write(members.filter((m) => m !== member), `${named} removed.`)}><Icon name="close" size={14} /></Button>
                </span>}
              </li>
            );
          })}
        </ol>
      ) : (
        /* The chat chain empty waits on the owner; the background chain empty is a choice (`auto` answers, and the lever's help says what that is). */
        <p className="m-0 px-4 py-3 text-body text-fg-dim">
          {withHealth ? <><span className="text-signal">not set</span> · a turn with no pick is refused until you add one below</>
            : autoMeans ? `Uses ${autoMeans} · the default` : "empty · auto answers"}
        </p>
      )}
      <div className={`flex flex-wrap items-center justify-between gap-2 px-4 py-2 ${members.length ? "border-t border-line" : ""}`}>
        <Button ghost label={`Add a fallback to the ${name}`} disabled={!addable.length || full}
          title={full ? `the chain holds at most ${row.maximum}` : !addable.length ? "every model is already in it" : undefined}
          onClick={() => setPicking(true)}>
          <span className="inline-flex items-center gap-1.5 font-semibold text-brand"><Icon name="plus" size={14} />Add a fallback</span>
        </Button>
        <Button size="xs" ghost label={`Test the ${name}`} busy={testing} disabled={!members.length}
          onClick={test} title={`one real call to the first model in the ${name}`}>Test</Button>
      </div>
      {health.data?.note || said ? (
        <div className="px-4 pb-3">
          {health.data?.note ? <p className="m-0 text-meta text-fg-dim">{health.data.note}</p> : null}
          <Said text={said?.text ?? null} bad={said?.bad} />
        </div>
      ) : null}
      {picking ? (
        <Suspense fallback={null}>
          <ModelPicker choices={addable} providers={providers} chain={name} onClose={() => setPicking(false)}
            onPick={(model) => { setPicking(false); write([...members, model], `${visible(model)} added.`); }} />
        </Suspense>
      ) : null}
      {undo ? (
        <Toast message={undo.words} onGone={() => setUndo(null)} testId="chain-undo-toast"
          action={{ label: "Undo", run: () => write(undo.before) }} />
      ) : null}
    </div>
  );
}

