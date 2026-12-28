/* The banner above a plugin's page when the sign-in it needs is not held (`state` is `needs_reconnect`): the one tap that starts it. The consent is the console's own door
 * (`POST /plugins/{name}/connect`, for the scopes the owner accepted on the card) and opens in a tab of its own; when the owner comes back the page is read again, and the
 * vault's own answer decides whether it says connected. A card that offers levels (Read, Read and draft, Read, draft and send) lets the owner choose how far before Google's screen, starting at Read; the console asks
 * for that part and no more. The install card's last step draws the same picker (`ConnectStep`). Raising a level is only ever this page's tap, to a named level; lowering one is Disconnect first.
 * A machine with no Google client set up (`GET /connect/status`: `client_configured` is false for the vendor) cannot sign
 * in, so the banner says so and points at the one place that sets it up, and draws no button that would answer with a refusal. */
import { useState } from "react";
import { useLocation } from "react-router-dom";

import { useAnchor } from "../../kernel/lib/anchor";
import { api } from "../../kernel/lib/api";
import { openConsent } from "../../kernel/lib/consent";
import { useResource } from "../../kernel/lib/useResource";
import { errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Fold, Seg } from "../../kernel/ui/kit";
import type { ConnectStatus } from "../settings/parts";
import { providerOf, SETUP_STEPS, SIGN_IN } from "./words";
import type { PluginDetail } from "./types";

type Level = NonNullable<NonNullable<PluginDetail["services"]>[number]["levels"]>[number];

/** The tap that starts plugin `plugin`'s sign-in for the secret `name`, and what the page says of it: the consent opens in a tab of its own, and the page reads again when the owner is back.
 *  `start(more)` adds to the body what the owner chose: a `level` of the card, or `add` (permissions on top of what is granted). Nothing added asks for the whole card. */
export function useStart(plugin: string, name: string | undefined, provider: string, reload: () => void) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const start = (more: { level?: string; add?: string[] } = {}) => {
    if (busy || !name) return;
    setBusy(true);
    setSaid(null);
    api<{ url: string }>(`/plugins/${encodeURIComponent(plugin)}/connect`, { method: "POST", body: { secret: name, ...more } })
      .then(({ url }) => { openConsent(url, reload); setSaid(SIGN_IN.opened(provider)); })
      .catch((e: unknown) => setSaid(SIGN_IN.notStarted(errorText(e))))
      .finally(() => setBusy(false));
  };
  return { busy, said, start };
}

/** How far to sign in, narrowest first, and the picked level's meaning under it: the plugin page and the install card draw this one picker. */
export function LevelPick({ levels, value, onChange }: { levels: Level[]; value: Level; onChange: (id: string) => void }) {
  return (
    <div className="flex w-full flex-col gap-1">
      <Seg radio small label={SIGN_IN.level} value={value.id} onChange={onChange} options={levels.map((l) => ({ key: l.id, label: l.name }))} />
      <span className="text-meta text-fg-dim">{value.means}</span>
    </div>
  );
}

function Banner({ plugin, reload }: { plugin: PluginDetail; reload: () => void }) {
  const status = useResource<ConnectStatus>(() => api<ConnectStatus>("/connect/status"), []);
  const grant = (plugin.secrets ?? []).find((s) => s.kind === "oauth" && !s.held);
  const provider = providerOf(plugin.services?.[0]?.provider ?? grant?.name ?? "");
  const vendor = (plugin.services?.[0]?.provider ?? "").toLowerCase();
  const { busy, said, start } = useStart(plugin.name, grant?.name, provider, reload);
  /* How far to sign in, before Google's screen: the card's levels when it has more than one, starting at the narrowest. */
  const levels = plugin.services?.[0]?.levels ?? [];
  const [level, setLevel] = useState(levels[0]?.id ?? "");
  const picked = levels.find((l) => l.id === level) ?? levels[0];
  /* Only a read that says so is taken for "no client": a failed read, or a vendor it does not list, leaves the button, whose own answer is then the word. */
  const unset = !status.error && (status.data?.items ?? []).some((item) => item.vendor.toLowerCase() === vendor && item.live.known && !item.live.client_configured);
  return (
    <div role="status" id="plugin-sign-in" className="flex flex-wrap items-center gap-3 rounded-m bg-signal-soft px-4 py-3 text-ui text-fg">
      <Icon name="key" size={16} className="shrink-0 text-signal" />
      <p className="m-0 min-w-0 flex-1">
        <b>{SIGN_IN.title}</b>{` ${unset ? SIGN_IN.unset(provider) : plugin.limited?.needs_update ? plugin.limited.says : SIGN_IN.needs(provider)}`}
        {said ? <span className="block text-meta text-fg-dim">{said}</span> : null}
      </p>
      {!unset && picked ? <LevelPick levels={levels} value={picked} onChange={setLevel} /> : null}
      {unset ? <Button primary to="/settings/security">{SIGN_IN.openSettings}</Button>
        : <Button primary busy={busy} onClick={() => start(picked ? { level: picked.id } : {})}>{SIGN_IN.button(provider)}</Button>}
    </div>
  );
}

/** Drawn only for a plugin whose state says the sign-in lapsed and whose grant the vault does not hold. */
export function NeedsSignIn({ plugin, reload }: { plugin: PluginDetail; reload: () => void }) {
  const lapsed = plugin.state === "needs_reconnect" && (plugin.secrets ?? []).some((s) => s.kind === "oauth" && !s.held);
  return lapsed ? <Banner plugin={plugin} reload={reload} /> : null;
}

/** Drawn for a plugin signed in with less than its card asked for (`limited`). At a level the owner chose (`limited.level`), one tap per named level above it, the top one "Grant send" when
 *  it holds send: a raise always lands on a named level. A grant the provider cut short instead keeps "Grant send" (what is granted and send) and asks the provider again for the whole card.
 *  None takes anything away. */
export function LimitedSignIn({ plugin, reload }: { plugin: PluginDetail; reload: () => void }) {
  const provider = providerOf(plugin.services?.[0]?.provider ?? "");
  const { busy, said, start } = useStart(plugin.name, plugin.limited?.secret, provider, reload);
  if (!plugin.limited || plugin.state === "needs_reconnect") return null;
  const levels = plugin.services?.[0]?.levels ?? [];
  const at = plugin.limited.level ? levels.findIndex((l) => l.id === plugin.limited!.level) : -1;
  const higher = at < 0 ? [] : levels.slice(at + 1);
  const send = plugin.limited.send;
  return (
    <div role="status" id="plugin-sign-in" className="flex flex-wrap items-center gap-3 rounded-m bg-signal-soft px-4 py-3 text-ui text-fg">
      <Icon name="key" size={16} className="shrink-0 text-signal" />
      <p className="m-0 min-w-0 flex-1">
        {plugin.limited.says}
        {higher.length ? <span className="block text-meta text-fg-dim">{SIGN_IN.asksAgain(provider, higher.at(-1)!.name)}</span> : null}
        {said ? <span className="block text-meta text-fg-dim">{said}</span> : null}
      </p>
      {higher.length ? higher.map((l, i) => (
        <Button key={l.id} primary={i === higher.length - 1} busy={busy} title={SIGN_IN.asksAgain(provider, l.name)} onClick={() => start({ level: l.id })}>
          {send && l.scopes.includes(send) ? SIGN_IN.grantSend : l.name}
        </Button>
      )) : (<>
        {send ? <Button primary busy={busy} onClick={() => start({ add: [send] })}>{SIGN_IN.grantSend}</Button> : null}
        <Button busy={busy} onClick={() => start()}>{SIGN_IN.again(provider)}</Button>
      </>)}
    </div>
  );
}

/** The steps that set up the OAuth client a plugin's sign-in needs (`setup` on `GET /connect/status`, the card `core/connectors/setup.py` holds), one
 *  tap away on the page of every plugin that signs in with an account: folded, and open while the provider has no client on this machine, since
 *  then nothing else on the page can work, or when a link lands on `#plugin-setup` (a Google API not turned on, `core/tools/mcp_session.py`).
 *  The card is the console's own text, drawn as written; a read that fails or carries none draws nothing. */
export function SetupSteps({ plugin }: { plugin: PluginDetail }) {
  const landed = useLocation().hash === "#plugin-setup";
  const oauth = (plugin.secrets ?? []).some((s) => s.kind === "oauth");
  const status = useResource<ConnectStatus>(() => (oauth ? api<ConnectStatus>("/connect/status") : Promise.resolve(null as never)), [oauth]);
  const setup = status.error ? "" : status.data?.setup ?? "";
  useAnchor(Boolean(oauth && setup));  // drawn after the status read, which lands after the page's own anchor ran
  if (!oauth || !setup) return null;
  const vendor = (plugin.services?.[0]?.provider ?? "").toLowerCase();
  const unset = (status.data?.items ?? []).some((item) => item.vendor.toLowerCase() === vendor && item.live.known && !item.live.client_configured);
  return (
    <div id="plugin-setup"><Fold label={SETUP_STEPS.label(providerOf(plugin.services?.[0]?.provider ?? ""))} defaultOpen={unset || landed} testId="setup-steps">
      <pre className="m-0 mt-2 max-w-full overflow-x-auto whitespace-pre-wrap rounded-m bg-surface-2 p-3 font-mono text-meta text-fg [overflow-wrap:anywhere]">{setup}</pre>
    </Fold></div>
  );
}
