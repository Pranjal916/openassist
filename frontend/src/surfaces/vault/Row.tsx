/* One secret of the Vault and the things the owner does to it. Add and Replace open a masked field and post the value once, to the plugin's own door
 * for a token a plugin names (`POST /plugins/{name}/secrets`, which refuses a name its spec does not declare) and to `PUT /vault/{kind}/{name}` for
 * any other; the value lives in this component until the answer and is never drawn back. Forget names what it stops before it writes
 * (`DELETE /vault/{kind}/{name}`); Keep and Escape write nothing. A running room keeps the file it was lent, and the line says so. A sign-in and
 * the account password have a door of their own, so their rows carry a way there and no Replace or Forget; a box's credential nothing reads now
 * takes Forget only. */
import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { openConsent } from "../../kernel/lib/consent";
import { visible } from "../../kernel/lib/visible";
import { Field } from "../../kernel/ui/Field";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button, Pill } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { agoWords } from "../../kernel/lib/morning";
import { KEY_REFUSED } from "../../kernel/lib/keyRefused";
import { CONNECTABLE, EDITABLE, FORGETTABLE, forgetSays, KIND_WORD, lastUsed, OTHER_SAYS, SCOPE, scopeNone, type Kind, type SecretRow } from "./rows";

type Mode = "idle" | "typing" | "forgetting";

/** Where the kinds with a door of their own are managed. */
const HOME: Partial<Record<Kind, string>> = { oauth_token: "/settings/security", password: "/settings", channel: "/settings/notifications" };

export function Row({ row, reload, onDone, open = false }: {
  row: SecretRow; reload: () => void; onDone: (said: string) => void;
  /** The address asked for this row (`/vault?replace=<plugin>`, where "Key rejected · Replace" leads): it is scrolled to, and a held key opens on Replace. */
  open?: boolean;
}) {
  const [mode, setMode] = useState<Mode>(() => (open && row.state === "held" && EDITABLE.includes(row.kind) ? "typing" : "idle"));
  const item = useRef<HTMLLIElement>(null);
  useEffect(() => { if (open) item.current?.scrollIntoView?.({ block: "center" }); }, [open]);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);
  const opener = useRef<HTMLSpanElement>(null);
  const keep = useRef<HTMLSpanElement>(null);
  const left = useRef(false);
  const name = visible(row.secret);
  const held = row.state !== "missing";
  const editable = EDITABLE.includes(row.kind);
  const forgettable = FORGETTABLE.includes(row.kind);
  /* The button that opened the panel, so closing it hands the hand back to that one and not to the first in the row. */
  const from = useRef("");
  const at = `/vault/${row.kind}/${encodeURIComponent(row.secret)}`;

  /* The hand goes onto Keep, the safe answer; when a panel closes it returns to the button that opened it. */
  useEffect(() => {
    if (mode === "forgetting") keep.current?.querySelector("button")?.focus();
    if (mode !== "idle") left.current = true;
    else if (left.current) {
      left.current = false;
      const buttons = [...(opener.current?.querySelectorAll("button") ?? [])];
      (buttons.find((b) => b.getAttribute("aria-label")?.startsWith(from.current)) ?? buttons[0])?.focus();
    }
  }, [mode]);

  const close = () => { setMode("idle"); setValue(""); setRefused(null); };
  const keydown = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy) close(); };

  const save = () => {
    if (busy) return;
    setBusy(true);
    setRefused(null);
    onDone("");
    const send = row.plugin
      ? api<{ held?: boolean }>(`/plugins/${encodeURIComponent(row.plugin.name)}/secrets`, { method: "POST", body: { name: row.secret, value } })
      : api<{ held?: boolean }>(at, { method: "PUT", body: { value } });
    send
      .then((answer) => {
        if (answer.held !== true) throw new Error("the vault did not say it holds it");
        close();
        onDone(`Stored ${name}. It is not shown again.`);
        reload();
      })
      .catch((e: unknown) => setRefused(`Not stored: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };

  /* A plugin's sign-in is started where the plugin's own page starts it, and the consent opens in a tab of its own: this page reads again when the owner comes back. */
  const connect = () => {
    if (!row.plugin || connecting) return;
    const plugin = row.plugin;
    setConnecting(true);
    setRefused(null);
    onDone("");
    api<{ url: string }>(`/plugins/${encodeURIComponent(plugin.name)}/connect`, { method: "POST", body: { secret: row.secret } })
      .then(({ url }) => {
        openConsent(url, reload);
        onDone(`Finish signing in for ${visible(plugin.title)} in the tab that opened. This list reads again when you come back.`);
      })
      .catch((e: unknown) => setRefused(`Not started: ${errorText(e)}`))
      .finally(() => setConnecting(false));
  };

  const forget = () => {
    if (busy) return;
    setBusy(true);
    setRefused(null);
    onDone("");
    api<{ forgotten?: boolean }>(at, { method: "DELETE" })
      .then((answer) => {
        close();
        onDone(answer.forgotten === false ? `The vault held nothing under ${name}.` : `Forgot ${name}.`);
        reload();
      })
      .catch((e: unknown) => setRefused(`Not forgotten: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };

  return (
    <li ref={item} className="border-t border-line px-4 py-3 first:border-t-0">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <PluginAvatar icon="key" />
        <div className="min-w-[11rem] flex-1">
          <p className="m-0 flex flex-wrap items-center gap-2 text-ui font-medium text-fg [overflow-wrap:anywhere]">
            <bdi><Shown text={row.secret} /></bdi>
            <Pill outline>{KIND_WORD[row.kind]}</Pill>
            {row.state === "missing" ? <Pill tone="signal">Missing</Pill> : null}
            {row.state === "unreadable" ? <Pill tone="stop">unreadable</Pill> : null}
            {row.refused ? <Pill tone="stop">{row.kind === "oauth" ? KEY_REFUSED.signInTag : KEY_REFUSED.tag}</Pill> : null}
          </p>
          {row.refused && row.plugin ? (
            <p data-testid="vault-key-refused" className="m-0 text-body text-stop [overflow-wrap:anywhere]">
              {KEY_REFUSED.says(visible(row.plugin.title), row.kind === "oauth" ? { ...row.refused, sign_in: true } : row.refused, agoWords(row.refused.at, Date.now()))}
            </p>
          ) : null}
          <p className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]">
            {row.plugin ? <Link to={`/plugins/${encodeURIComponent(row.plugin.name)}`} className="text-brand no-underline hover:underline"><bdi><Shown text={row.plugin.title} /></bdi></Link> : null}
            {row.plugin ? " · " : null}
            {row.kind !== "secret" ? OTHER_SAYS[row.kind] : row.plugin ? SCOPE : scopeNone(row.unsure)}
            {held && (row.kind !== "oauth" || row.lastUsedMs !== null) ? ` · ${lastUsed(row.lastUsedMs)}` : null}
          </p>
        </div>
        <span ref={opener} className="flex shrink-0 flex-wrap gap-1.5">
          {mode === "idle" && CONNECTABLE.includes(row.kind) && row.plugin
            ? <Button size="xs" primary={!held} busy={connecting} label={`${held ? "Reconnect" : "Connect"} ${name}`} onClick={connect}>{held ? "Reconnect" : "Connect"}</Button> : null}
          {mode === "idle" && HOME[row.kind] ? <Button size="xs" to={HOME[row.kind]}>Open Settings</Button> : null}
          {mode === "idle" && !held ? <Button size="xs" label={`Add ${name}`} onClick={() => { from.current = "Add"; setMode("typing"); }}>Add</Button> : null}
          {mode === "idle" && editable && held ? <Button size="xs" label={`Replace ${name}`} onClick={() => { from.current = "Replace"; setMode("typing"); }}>Replace</Button> : null}
          {mode === "idle" && forgettable && held ? <Button size="xs" label={`Forget ${name}`} onClick={() => { from.current = "Forget"; setMode("forgetting"); }}>Forget</Button> : null}
        </span>
      </div>
      {mode === "typing" ? (
        <form aria-label={`${held ? "Replace" : "Add"} ${name}`} onKeyDown={keydown} className="mt-2 flex max-w-xl flex-col gap-2"
          onSubmit={(e) => { e.preventDefault(); save(); }}>
          <Field label={`${held ? "New value" : "Value"} for ${name}`} type="password" mono autoComplete="off" autoFocus value={value}
            hint="goes to the vault; not shown again" onChange={(e) => setValue(e.target.value)} />
          <div className="flex gap-2">
            <Button size="xs" primary type="submit" busy={busy} disabled={!value.trim()} title={value.trim() ? undefined : "type the value first"}>Save</Button>
            <Button size="xs" ghost disabled={busy} title={busy ? "it is being saved" : undefined} onClick={close}>Cancel</Button>
          </div>
        </form>
      ) : null}
      {mode === "forgetting" ? (
        <div role="group" aria-label={`Forget ${name}`} onKeyDown={keydown} className="mt-2 flex flex-wrap items-center gap-2">
          <span className="max-w-[62ch] text-meta text-fg-dim">{forgetSays(row)}</span>
          <span className="w-full text-meta italic text-fg-dimmer">Revoke it at the provider too if it may have leaked.</span>
          <Button tone="stop" label={`Forget ${name}`} busy={busy} busyLabel="Forgetting…" onClick={forget}>Forget</Button>
          <span ref={keep}><Button label={`Keep ${name}`} disabled={busy} title={busy ? "it is being forgotten" : undefined} onClick={close}>Keep</Button></span>
        </div>
      ) : null}
      <Said text={refused} bad />
    </li>
  );
}
