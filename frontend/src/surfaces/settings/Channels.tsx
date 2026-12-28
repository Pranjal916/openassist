/* The chat apps the owner talks to the assistant from: one row in Notifications per platform the channels service runs, saying whether its bot is enrolled,
 * live, and who it is, with Check, Remove, and the enrol card. Nothing here names a platform: each row is drawn from `available` in
 * `GET /channels`, the registry row's title, card, manual, links and the token field (`core/channels/registry.py`). The writes, all
 * relayed to the channels service, which runs the client with the token the vault lends it: `PUT /channels/{platform}` (owner-present: this page, signed in; the card's
 * "I understand" is part of the body), `POST /channels/{platform}/check` (connects and names the bot) and `DELETE /channels/{platform}`.
 *
 * No id is typed. The token alone connects a bot that obeys nobody; Pair (`POST /channels/{platform}/pair`) shows a one-time code the owner
 * sends the bot from their own account (or opens the row's `pair_link`, which sends it), `GET /channels`'s `pairing` names who sent it, and Enrol (`PUT` with `pair`) makes that account theirs.
 * The secret field lives in this component until the answer and is never drawn back; the code is never in a read. */
import { useEffect, useRef, useState } from "react";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Field } from "../../kernel/ui/Field";
import { errorText, Said } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Item } from "./parts";

type Binding = { platform: string; owner_id: string; scope_id: string; channel_ids: string[]; dm: boolean };
type Identity = { bot_user_id: string; application_id: string; bot_name: string; scopes_seen: string[]; intents: string[] };
type Enrolled = { binding: Binding; connected: boolean; identity: Identity | null; closed?: string };
export type FormField = { key: string; label: string; hint: string; placeholder: string; secret: boolean };
export type Available = { platform: string; title: string; card: string; manual: string; invite: string; pair_link?: string; fields: FormField[] };
type Pairing = { expires_s: number; claimed: { user_id: string; name: string; place: "dm" | "channel" } | null };
export type ChannelsRead = {
  platforms: string[]; channels: Enrolled[]; drops: Record<string, number>; available: Available[]; pairing?: Record<string, Pairing>;
  /** Set alone where no channels service is deployed (the host lane): what to say instead of any platform. */
  unavailable?: string;
};
/** How often the card asks whether the code was sent, while one is shown. */
const POLL_MS = 3000;
/** Said when hostd no longer holds the shown code: its 10 minutes ran out, 5 messages from anyone else spent it, or hostd restarted. */
export const CODE_EXPIRED = "That code expired. Press Pair for a new one.";

function state(title: string, one: Enrolled | undefined): string {
  if (!one) return `Not set up. Talk to the assistant from a private ${title} bot: make the bot, paste its token, then pair your account.`;
  const where = one.binding.channel_ids.length ? " and in your channel" : "";
  const owner = one.binding.owner_id;
  if (!one.connected || !one.identity) {
    const why = one.closed ? ` (closed: ${one.closed})` : "";
    return `${owner ? `Enrolled for your ID ${owner}` : "Token held"}, not connected${why}. Press Check.`;
  }
  if (!owner) return `Live as ${one.identity.bot_name} · obeys nobody yet. Press Pair.`;
  return `Live as ${one.identity.bot_name} · answers your DMs${where} · obeys your ID ${owner} only`;
}

function ignored(drops: Record<string, number>): string | null {
  const n = Object.entries(drops).filter(([why]) => why !== "duplicate").reduce((sum, [, count]) => sum + count, 0);
  return n ? `${n} message${n === 1 ? "" : "s"} from anyone else or anywhere else ignored since the channels service started.` : null;
}

function minutes(seconds: number): string {
  const n = Math.max(1, Math.ceil(seconds / 60));
  return `${n} minute${n === 1 ? "" : "s"}`;
}

function body(fields: FormField[], values: Record<string, string>): Record<string, unknown> {
  return { ...Object.fromEntries(fields.map((f) => [f.key, (values[f.key] ?? "").trim()])), understood: true };
}

function Platform({ row, read, reload, note }: { row: Available; read: ChannelsRead; reload: () => void; note: string | null }) {
  const one = read.channels.find((c) => c.binding.platform === row.platform);
  const pairing = read.pairing?.[row.platform];
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [understood, setUnderstood] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [code, setCode] = useState<string | null>(null);
  // The read the code was shown over: only a read after it can say hostd no longer holds the code.
  const shownOver = useRef<ChannelsRead | null>(null);
  const ready = row.fields.every((f) => (values[f.key] ?? "").trim()) && understood;
  const claimed = pairing?.claimed;
  const waiting = Boolean(code) && !claimed;
  useEffect(() => {
    if (!waiting) return undefined;
    // A timer on purpose: who sent the code is the channels service's, which no SSE frame carries; it runs only while a code is shown.
    const every = window.setInterval(reload, POLL_MS);
    return () => window.clearInterval(every);
  }, [waiting, reload]);
  useEffect(() => {
    // THE SERVER SAYS WHETHER THE CODE LIVES, never a browser timer: a read after the code with no `pairing` ends it, and the polling with it.
    if (code && read !== shownOver.current && !pairing) {
      setCode(null);
      setSaid({ text: CODE_EXPIRED, bad: true });
    }
  }, [code, read, pairing]);
  const path = `/channels/${row.platform}`;
  const forget = () => setValues((was) => Object.fromEntries(Object.entries(was).filter(([k]) => !row.fields.some((f) => f.secret && f.key === k))));

  const check = () => api<{ identity: Identity }>(`${path}/check`, { method: "POST" })
    .then((got) => setSaid({ text: `Connected as ${got.identity.bot_name}.` }))
    .catch((e: unknown) => setSaid({ text: `Not connected: ${errorText(e)}`, bad: true }))
    .finally(reload);
  const run = (work: () => Promise<unknown>) => { setBusy(true); setSaid(null); work().finally(() => setBusy(false)); };

  const enrol = () => run(() => api(path, { method: "PUT", body: body(row.fields, values) })
    .then(() => { forget(); setOpen(false); return check(); })
    .catch((e: unknown) => setSaid({ text: `Not enrolled: ${errorText(e)}`, bad: true })));
  const pair = () => run(() => api<{ code: string }>(`${path}/pair`, { method: "POST" })
    .then((got) => { shownOver.current = read; setCode(got.code); setUnderstood(false); reload(); })
    .catch((e: unknown) => setSaid({ text: `No code: ${errorText(e)}`, bad: true })));
  const enrolPaired = () => run(() => api(path, { method: "PUT", body: { pair: true, understood: true } })
    .then(() => { setCode(null); setUnderstood(false); return check(); })
    .catch((e: unknown) => setSaid({ text: `Not enrolled: ${errorText(e)}`, bad: true })));
  const invite = one?.identity && row.invite ? row.invite.replace("{application_id}", one.identity.application_id) : "";
  const link = one?.identity && row.pair_link && code ? row.pair_link.replace("{application_id}", one.identity.application_id).replace("{code}", code) : "";
  const remove = () => run(() => api(path, { method: "DELETE" })
    .then(() => setSaid({ text: "Removed. The bot is disconnected and its token is gone from the vault." }))
    .catch((e: unknown) => setSaid({ text: `Not removed: ${errorText(e)}`, bad: true }))
    .finally(reload));

  return (
    <Item title={row.title} desc={state(row.title, one)} data-spec={`settings.channels.${row.platform}`}
      below={(<>
        <Said text={said?.text ?? null} bad={said?.bad} />
        {note ? <p className="m-0 mt-1 text-meta text-fg-dim">{note}</p> : null}
        {invite ? <p className="m-0 mt-1 text-meta"><a href={invite} target="_blank" rel="noreferrer">Add the bot to your server</a></p> : null}
        {waiting && link ? (
          <p className="m-0 mt-2 text-body text-fg">
            From your own account, <a href={link} target="_blank" rel="noreferrer">open the bot in {row.title}</a> and press Start, or send
            it <code className="font-mono">{code}</code> in a DM. It works once, for {minutes(pairing?.expires_s ?? 600)}.
          </p>
        ) : waiting ? (
          <p className="m-0 mt-2 text-body text-fg">
            From your own account, send the bot <code className="font-mono">{code}</code> in a DM, or in the one channel it should answer
            in. It works once, for {minutes(pairing?.expires_s ?? 600)}.
          </p>
        ) : null}
        {claimed && !open ? (
          <div className="mt-3 flex flex-col gap-2" aria-label="Enrol the account that sent the code" role="group">
            <p className="m-0 text-body text-fg">
              {claimed.name || "An account"} (ID {claimed.user_id}) sent the code {claimed.place === "dm" ? "in a DM" : "in a server channel"}.
              Enrol it as yours? Only this account is obeyed, only there.
            </p>
            <p className="m-0 text-body text-fg">{row.card}</p>
            <label className="flex items-center gap-2 text-meta text-fg-dim">
              <input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} />
              I understand
            </label>
            <div className="flex justify-end">
              <Button primary size="xs" busy={busy} disabled={!understood} onClick={enrolPaired}>Enrol</Button>
            </div>
          </div>
        ) : null}
        {open ? (
          <form aria-label={`Enrol a ${row.title} bot`} className="mt-3 flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); if (ready && !busy) enrol(); }}>
            {row.fields.map((f) => (
              <Field key={f.key} label={f.label} type={f.secret ? "password" : undefined} mono autoComplete={f.secret ? "off" : undefined}
                value={values[f.key] ?? ""} placeholder={f.placeholder || undefined}
                hint={f.hint || undefined} onChange={(e) => { const v = e.target.value; setValues((was) => ({ ...was, [f.key]: v })); }} />
            ))}
            <p className="m-0 text-body text-fg">{row.card}</p>
            <label className="flex items-center gap-2 text-meta text-fg-dim">
              <input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} />
              I understand
            </label>
            <div className="flex justify-end gap-2">
              <Button ghost size="xs" onClick={() => { setOpen(false); forget(); }}>Cancel</Button>
              <Button primary type="submit" busy={busy} disabled={!ready} title="paste the token and tick I understand first">Connect</Button>
            </div>
          </form>
        ) : null}
      </>)}>
      {!open ? (
        <div className="flex gap-2">
          {one ? <Button size="xs" busy={busy} onClick={() => run(check)}>Check</Button> : null}
          {one?.connected ? <Button size="xs" busy={busy} onClick={pair}>{one.binding.owner_id ? "Pair again" : "Pair"}</Button> : null}
          {one ? <Button size="xs" ghost busy={busy} onClick={remove}>Remove</Button> : null}
          <Button size="xs" primary={!one} onClick={() => { setOpen(true); setSaid(null); }}>{one ? "Replace" : "Set up"}</Button>
        </div>
      ) : null}
    </Item>
  );
}

export function Channels() {
  const read = useResource<ChannelsRead>(() => api<ChannelsRead>("/channels"), []);
  if (!read.data) {
    return <Item title="Chat channels" data-spec="settings.channels" desc={read.error ? `Could not read the chat channels: ${read.error}` : "Reading…"} />;
  }
  const data = read.data;
  if (data.unavailable) return <Item title="Chat channels" data-spec="settings.channels" desc={data.unavailable} />;
  const note = read.error ? `Could not read the chat channels: ${read.error}` : ignored(data.drops);
  return <>{(data.available ?? []).map((row) => <Platform key={row.platform} row={row} read={data} reload={() => read.reload()} note={note} />)}</>;
}
