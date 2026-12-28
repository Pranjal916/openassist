/* A plugin's tile: its first letter on a neutral ground, or an icon (the door's own by default) where a row belongs to no plugin. No hue: a colour
 * with no token name is a failed review, and the plugin's own icon (`plugin.json`) takes this place when the list serves one.
 * `large` is the head of a plugin's page and of its install card. */
import { Icon, type IconName } from "./Icon";

export function PluginAvatar({ name, icon = "approvals", large }: { name?: string | null; icon?: IconName; large?: boolean }) {
  return (
    <span aria-hidden="true"
      className={`grid shrink-0 place-items-center bg-surface-3 font-bold text-fg-dim
        ${large ? "size-14 rounded-l text-sheet" : "size-9 rounded-m text-lead"}`}>
      {name ? name.slice(0, 1).toUpperCase() : <Icon name={icon} size={large ? 28 : 18} />}
    </span>
  );
}
