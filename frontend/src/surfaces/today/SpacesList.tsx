/* Spaces on Today: one row for each installed space, its name, how much is in it, and an alert tag when a read it depends on could not be
 * refreshed. The count of alerts is the rule states of the space's own blocks; a space whose blocks could not be read gets no tag, because an
 * unread space is not a quiet one. */
import { Link } from "react-router-dom";

import { installedOf, spaceIcon } from "../../kernel/lib/spaces";
import { Icon } from "../../kernel/ui/Icon";
import { TAP } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Failed } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";
import type { Resource } from "../../kernel/lib/useResource";
import type { Plugin, SpaceLine } from "./types";
import { ICON, ICON_NOTE, ICON_ROW, READS, SPACES, TAG_TONE } from "./words";
import { Tile } from "./Row";

export function SpacesList({ spaces, plugins }: { spaces: Resource<SpaceLine[]>; plugins: Resource<Plugin[]> }) {
  const rows = spaces.error ? [] : spaces.data ?? [];
  /* HOW MANY PLUGINS A SPACE HAS is how many of the ones it names are installed (`installedOf`); with the plugin list unread the line says its chats only, never a count it cannot stand behind. */
  const installed = !plugins.error && Array.isArray(plugins.data) ? plugins.data : null;
  if (!spaces.error && !rows.length) return null;
  return (
    <section aria-label={SPACES.title} className="mt-6">
      <h2 className="m-0 mb-3 flex items-center gap-2 text-title font-semibold">
        {SPACES.title}
        <Link to={SPACES.to} className={`ml-auto text-body font-medium text-brand no-underline hover:underline ${TAP}`}>{SPACES.all}</Link>
      </h2>
      {spaces.error ? <Failed error={spaces.error} retry={spaces.reload} read={READS.spaces} /> : null}
      {rows.length ? (
        <ul className="card m-0 list-none overflow-hidden p-0">
          {rows.map((s) => (
            <li key={s.name} className="border-t border-line first:border-t-0">
              <Link to={SPACES.one(s.name)} className="flex min-h-14 items-center gap-3 px-4 py-3 text-fg no-underline hover:bg-surface-2 active:bg-surface-3">
                <Tile><Icon name={spaceIcon(s.icon)} size={ICON_NOTE} /></Tile>
                <span className="min-w-0 flex-1">
                  <span className="block text-lead font-medium [overflow-wrap:anywhere]"><Shown text={s.title} /></span>
                  {/* ONE STATUS LINE: what the space's newest good read said, else its counts. */}
                  <span className="block text-body text-fg-dim [overflow-wrap:anywhere]">{s.says ? <Shown text={s.says} /> : <span className="tnum">{SPACES.line(installed ? installedOf(s.named, installed).length : null, s.chats)}</span>}</span>
                </span>
                {s.alerts ? <Tag tone={TAG_TONE}>{SPACES.alert(s.alerts)}</Tag> : null}
                <Icon name={ICON.next} size={ICON_ROW} className="text-fg-dimmer" />
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
