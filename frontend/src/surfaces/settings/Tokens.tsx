/* The tokens an OpenAI client is given, under the endpoint to copy (Advanced). Each is a row: its name, `oa_…` and its last four characters, its scope, when it was made and when it
 * last answered a call. New token ASKS FOR A NAME FIRST (a live credential is not minted by a stray tap, and a list of "New client 5" cannot be told apart or revoked with confidence),
 * then shows the value once: `POST /tokens` sends it in that one answer, the server keeps only its hash, and this component drops it when the sheet closes. Revoke asks first, as every
 * destructive press does, and then ends the token (`DELETE /tokens/{id}`): its next call is a 401. A token opens the three OpenAI routes (`/v1/models`, `/v1/chat/completions`, `/v1/embeddings`) and no other part of the console. */
import { useEffect, useState } from "react";

import { api, ApiError } from "../../kernel/lib/api";
import { ago, day } from "../../kernel/lib/format";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Field } from "../../kernel/ui/Field";
import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { Group, Item } from "./parts";

type Token = { id: string; name: string; scope: string; tail: string; made_ms: number; last_used_ms: number | null };
type Made = Token & { token: string };

const NAME_MAX = 60;

/** The sheet New token opens: a name for the app or device that will hold the token. The name is required and not one another token wears. */
function NameSheet({ taken, busy, onMake, onClose }: { taken: string[]; busy: boolean; onMake: (name: string) => void; onClose: () => void }) {
  const [name, setName] = useState("");
  const clean = name.trim();
  const same = taken.some((t) => t.toLowerCase() === clean.toLowerCase());
  return (
    <Sheet title="New token" place="center" width="w-[min(26rem,92vw)]" onClose={() => { if (!busy) onClose(); }}
      description="Name the app or device that will use it, so you can tell your tokens apart.">
      <form className="flex flex-col gap-3 p-4" onSubmit={(e) => { e.preventDefault(); if (clean && !same && !busy) onMake(clean); }}>
        <Field label="Name" value={name} autoFocus autoComplete="off" maxLength={NAME_MAX} placeholder="Raycast on my laptop" onChange={(e) => setName(e.target.value)}
          error={same ? "You already have a token with that name." : undefined} />
        <div className="flex justify-end gap-2">
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
          <Button primary type="submit" busy={busy} busyLabel="Creating…" disabled={!clean || same}>Create token</Button>
        </div>
      </form>
    </Sheet>
  );
}

/** The sheet Revoke opens: the token by name, what revoking does, Cancel and a red Revoke. */
function RevokeSheet({ token, busy, onRevoke, onClose }: { token: Token; busy: boolean; onRevoke: () => void; onClose: () => void }) {
  return (
    <Sheet title={`Revoke ${token.name}?`} place="center" width="w-[min(26rem,92vw)]" onClose={() => { if (!busy) onClose(); }}
      description="Anything using this token stops working at once. This can't be undone.">
      <div className="flex justify-end gap-2 px-4 pb-4 pt-4">
        <Button disabled={busy} onClick={onClose}>Cancel</Button>
        <Button tone="stop" busy={busy} busyLabel="Revoking…" onClick={onRevoke}>Revoke</Button>
      </div>
    </Sheet>
  );
}

/** The value, once. */
function Created({ made, onClose }: { made: Made; onClose: () => void }) {
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const copy = (value: string) => {
    setSaid(null);
    (navigator.clipboard?.writeText(value) ?? Promise.reject(new Error("this browser would not copy it")))
      .then(() => setSaid({ text: "Copied." }))
      .catch((e: unknown) => setSaid({ text: `Not copied: ${errorText(e)}`, bad: true }));
  };
  return (
    <Sheet title="Token created" place="center" onClose={onClose} description="Copy it now. It isn't shown again.">
      <div className="flex flex-col gap-3 p-4">
        <div className="flex items-center gap-2 rounded-in bg-surface-2 px-3 py-2.5 font-mono text-meta text-fg">
          <span className="min-w-0 flex-1 select-all [overflow-wrap:anywhere]" data-testid="new-token">{made.token}</span>
          <Button size="xs" ghost label="Copy the token" onClick={() => copy(made.token)}><Icon name="copy" size={12} />Copy</Button>
        </div>
        <p className="m-0 text-meta text-fg-dimmer">Named {made.name}. Revoke it from the list when the client is done.</p>
        <Said text={said?.text ?? null} bad={said?.bad} />
        <div className="flex justify-end"><Button primary onClick={onClose}>Done</Button></div>
      </div>
    </Sheet>
  );
}

export function Tokens() {
  /* A server that has no `/tokens` answers 404, which `Loaded` would draw as "not found", the words for an id that is gone: here it is a read that failed. */
  const tokens = useResource<Token[]>(() => api<Token[]>("/tokens").then((rows) => {
    if (!Array.isArray(rows)) throw new Error("the answer was not a list of tokens");
    return rows;
  }, (e: unknown) => { throw e instanceof ApiError && e.status === 404 ? new Error("this server does not offer them") : e; }), []);
  /* "Used" is a fact about calls made from somewhere else, so the list is read again when the owner comes back to this window, and a token used a moment ago does not say never. */
  const { reload } = tokens;
  useEffect(() => {
    window.addEventListener("focus", reload);
    return () => window.removeEventListener("focus", reload);
  }, [reload]);
  const [naming, setNaming] = useState(false);
  const [making, setMaking] = useState(false);
  const [made, setMade] = useState<Made | null>(null);
  const [asking, setAsking] = useState<Token | null>(null);
  const [ending, setEnding] = useState<string | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const make = (name: string) => {
    setMaking(true);
    setRefused(null);
    api<Made>("/tokens", { method: "POST", body: { name } })
      .then((row) => { setNaming(false); setMade(row); tokens.reload(); })
      .catch((e: unknown) => { setNaming(false); setRefused(`Not made: ${errorText(e)}`); tokens.reload(); })
      .finally(() => setMaking(false));
  };
  const revoke = (t: Token) => {
    setEnding(t.id);
    setRefused(null);
    api(`/tokens/${encodeURIComponent(t.id)}`, { method: "DELETE" })
      .then(() => { setToast("Token revoked."); tokens.reload(); })
      .catch((e: unknown) => setRefused(`Not revoked: ${errorText(e)}`))
      .finally(() => { setEnding(null); setAsking(null); });
  };
  return (
    <>
      <Loaded resource={tokens} skeleton={2} read="the client tokens" isEmpty={() => false}>
        {(rows) => (
          <Group label="client tokens">
            {rows.map((t) => (
              <Item key={t.id} data-testid="client-token"
                title={<span className="flex items-center gap-2.5"><span aria-hidden="true" className="grid size-8 shrink-0 place-items-center rounded-pill bg-surface-2 text-fg-dim"><Icon name="key" size={14} /></span><span className="min-w-0 [overflow-wrap:anywhere]">{t.name}</span></span>}
                desc={`oa_…${t.tail} · ${t.scope} · made ${day(t.made_ms)} · used ${t.last_used_ms ? ago(t.last_used_ms) : "never"}`}>
                <Button size="xs" ghost label={`Revoke ${t.name}`} onClick={() => setAsking(t)}>Revoke</Button>
              </Item>
            ))}
            <li className="border-t border-line first:border-t-0">
              <button type="button" onClick={() => setNaming(true)} disabled={making}
                className="flex min-h-14 w-full cursor-pointer items-center gap-2 border-0 bg-transparent px-4 py-3 text-left text-lead font-semibold text-brand hover:bg-surface-2 disabled:cursor-default disabled:opacity-60">
                <Icon name="plus" size={14} />New token
              </button>
            </li>
          </Group>
        )}
      </Loaded>
      <Said text={refused} bad />
      {naming ? <NameSheet taken={tokens.data?.map((t) => t.name) ?? []} busy={making} onMake={make} onClose={() => setNaming(false)} /> : null}
      {asking ? <RevokeSheet token={asking} busy={ending === asking.id} onRevoke={() => revoke(asking)} onClose={() => setAsking(null)} /> : null}
      {made ? <Created made={made} onClose={() => setMade(null)} /> : null}
      {toast ? <Toast message={toast} onGone={() => setToast(null)} /> : null}
    </>
  );
}
