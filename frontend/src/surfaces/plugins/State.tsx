/* A plugin's state in the words the Plugins pages share: one word on a tag, or for a plugin the sentinel reads as off or whose
 * tools drifted, the sentence that says why, in the one amber, since both wait on the owner. A page head holds one line of actions, so
 * there the tag is the word alone (`compact`) and the sentence is `Says`, a line of the page that wraps. */
import { StateTag } from "../../kernel/ui/PluginState";
import type { Plugin } from "./types";
import { DRIFT_SAYS, OFF_SAYS, offForHosts } from "./words";

type Of = Pick<Plugin, "state" | "code" | "unadmitted">;

/** What the rooms read says of a plugin that is fine: `running` when its room is up, `idle` when it is not (it starts on first use), and nothing when the read
 *  is not back or failed, which leaves the tag at Installed. */
export type RoomState = "running" | "idle" | undefined;
export const roomState = (by: ReadonlyMap<string, unknown> | null, name: string): RoomState => (by === null ? undefined : by.has(name) ? "running" : "idle");

/** The sentence for a plugin the sentinel reads as off or whose tools drifted, and nothing for any other state. A plugin off for a host
 *  names it, when the console could. */
const sentence = (plugin: Of) => {
  if (plugin.state === "drift") return DRIFT_SAYS;
  if (plugin.state !== "off") return undefined;
  return plugin.code === "host_not_admitted" && plugin.unadmitted?.length ? offForHosts(plugin.unadmitted) : OFF_SAYS[plugin.code ?? ""];
};

export function State({ plugin, compact, room }: { plugin: Of; compact?: boolean; room?: RoomState }) {
  if (!compact && (plugin.state === "off" || plugin.state === "drift")) {
    return <span className="text-meta text-signal" title={plugin.code}>{sentence(plugin) ?? "off"}</span>;
  }
  return <StateTag state={plugin.state} code={plugin.code} room={room} />;
}

export function Says({ plugin }: { plugin: Of }) {
  const says = sentence(plugin);
  return says ? <p role="status" className="m-0 text-meta text-signal [overflow-wrap:anywhere]">{says}</p> : null;
}
