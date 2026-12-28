/* What a plugin's sandbox can reach, as every page that says it reads it: its public hosts (`hosts`, the names its smokescreen admits) and the hosts of the
 * owner's own network its `lan` pins, each to one address. `GET /plugins` and `GET /plugins/{name}` carry both fields from one place
 * (`core/plugins/app/pages.py`), and the plugin's Access card and How it works draw them through this, so the safety page cannot call a plugin offline
 * while its own page lists the machines it reaches. */
import type { LanEntry } from "../../contract/wire";

/** One place a sandbox can reach: `lan` for a host of the owner's own network (with how it is spoken to), else a public host. */
export type Reach = { host: string; lan: boolean; scheme?: LanEntry["scheme"] };

export function reachOf(plugin: { hosts?: readonly string[]; lan?: readonly LanEntry[] }): Reach[] {
  const pub = [...new Set(plugin.hosts ?? [])].map((host): Reach => ({ host, lan: false }));
  const own = (plugin.lan ?? []).map((entry): Reach => ({ host: entry.host, lan: true, scheme: entry.scheme }));
  return [...pub, ...own];
}

/** How a host of the owner's network is named beside it: SSH says what a command there can do. */
export const LAN_WORD = "your network";
export const lanNote = (reach: Reach): string => (reach.scheme === "ssh" ? `${LAN_WORD} · SSH` : LAN_WORD);
