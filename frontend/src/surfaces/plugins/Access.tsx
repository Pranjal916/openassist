/* The Access card at the side of a plugin's page: what the plugin may reach, in the words the install card said, and the banner above the page
 * when a token it needs is not in the vault. A plugin whose files are not whole has none of this to say, and a card that claims it reaches no host cannot back it. The folders are
 * `FolderRows`' (`Files.tsx`), which the owner edits in place. */
import { reachOf } from "../../kernel/lib/reach";
import { Button } from "../../kernel/ui/kit";
import { Icon, type IconName } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { SkillSwitches } from "../../kernel/ui/SkillSwitches";
import { LanRows } from "./Lan";
import { Side } from "./Side";
import { TierMark } from "../../kernel/ui/Tier";
import type { PluginDetail } from "./types";
import { cap, secretLabel } from "./words";

const MONO = "m-0 flex list-none flex-col gap-1 p-0 font-mono text-meta text-fg";
const DT = "m-0 text-ui text-fg-dim";
const DD = "m-0 min-w-0 [overflow-wrap:anywhere]";

function Rows({ label, icon, items }: { label: string; icon: IconName; items: [string, string?][] }) {
  return (
    <ul aria-label={label} className={MONO}>
      {items.map(([name, note]) => (
        <li key={name} className="flex items-center gap-2 [overflow-wrap:anywhere]">
          <Icon name={icon} size={14} className="shrink-0 text-fg-dim" />
          <span className="min-w-0"><Shown text={name} /></span>
          {note ? <span className="font-sans text-meta text-fg-dim">{note}</span> : null}
        </li>
      ))}
    </ul>
  );
}

const NONE = <span className="text-fg-dim">None</span>;

export function Access({ plugin }: { plugin: PluginDetail }) {
  /* A plugin whose files are not whole has a page of its row alone: `one` in `pages.py` leaves out `_detail`, the only source of `hosts`,
     `secrets`, `tier` and `card`, because the console cannot read what they come from. It says nothing here, and a page that claims it
     reaches no host cannot back it. */
  if (!plugin.card && !plugin.hosts) return null;
  const hosts = plugin.hosts ?? [];
  const secrets = plugin.secrets ?? [];
  const skills = plugin.skills ?? [];
  const lan = plugin.lan ?? [];
  return (
    <Side title="Access">
      {/* The prototype's key and value list, one column wide: what the plugin may reach, in the words the install card said. */}
      <dl className="m-0 grid grid-cols-1 gap-1">
        {plugin.tier ? (<>
          <dt className={DT}>Risk</dt>
          <dd className={DD}><TierMark tier={plugin.tier.in_force} bare /><p className="m-0 mt-0.5 text-meta text-fg-dimmer">{cap(plugin.tier.reason)}</p></dd>
        </>) : null}
        {plugin.hosts ? (<>
          <dt className={`${DT} mt-2.5`}>Hosts</dt>
          <dd className={DD}>
            {/* "None, offline" is decided as How it works decides it (`reachOf`): neither a public host nor one of your own network. */}
            {hosts.length ? <Rows label="hosts" icon="globe" items={hosts.map((h) => [h])} /> : reachOf(plugin).length ? null : <span className="text-fg-dim">None, offline</span>}
            {lan.length ? <div className={hosts.length ? "mt-2" : ""}><LanRows entries={lan} pins={false} /></div> : null}
          </dd>
        </>) : null}
        {/* Folders, or the account when it reads none, lead the page (`Lead`): they are not said twice here. */}
        {plugin.files?.length || !secrets.length ? (<>
          <dt className={`${DT} mt-2.5`}>Secrets</dt>
          <dd className={DD}>
            {secrets.length ? <Rows label="secrets" icon="key" items={secrets.map((s) => [secretLabel(s), s.held ? s.kind === "oauth" ? "connected" : "held" : s.kind === "oauth" ? "not signed in" : s.optional ? "not added" : "missing"])} /> : NONE}
          </dd>
        </>) : null}
        {skills.length ? (<>
          <dt className={`${DT} mt-2.5`}>Skills</dt>
          {/* Each skill with the owner's switch; one whose scripts the card listed as not loaded is registered off. */}
          <dd className={DD}><SkillSwitches source={`plugin:${plugin.name}`} /></dd>
        </>) : null}
      </dl>
    </Side>
  );
}

/** A token the vault does not hold stops the plugin from starting; the way to add it is the plugin tokens page. An oauth sign-in is not typed. */
export function NeedsToken({ plugin }: { plugin: PluginDetail }) {
  const missing = (plugin.secrets ?? []).filter((s) => s.kind === "token" && !s.held).map((s) => s.name);
  if (plugin.state !== "needs_secret" || !missing.length) return null;
  return (
    <div role="status" className="flex flex-wrap items-center gap-3 rounded-m bg-signal-soft px-4 py-3 text-ui text-fg">
      <Icon name="key" size={16} className="shrink-0 text-signal" />
      <p className="m-0 min-w-0 flex-1"><b>Add its token to start it.</b> {`It needs ${missing.join(", ")}.`}</p>
      <Button primary to="/vault">Add token</Button>
    </div>
  );
}
