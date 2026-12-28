/* ONE "NEEDS SETUP" WIDGET for a plugin a space reads that is not installed (`needs.ts`): its name, "Needs setup", the checked list's own sentence when it says what is missing, and one Set up
 * button. A plugin that only waits for the owner to accept its install card sets up from here (the card opens); one the list says cannot be installed yet (an address of the owner's that is not
 * given) is explained on the Marketplace, where its card says the same sentence. */
import { Button } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Tag } from "../../kernel/ui/Tag";
import type { Plugins } from "./known";
import type { Need } from "./needs";
import { SETUP } from "./words";

export function NeedsSetup({ need, plugins }: { need: Need; plugins: Plugins }) {
  return (
    <section aria-label={`${need.title}: ${SETUP.tag}`} data-testid="needs-setup" data-plugin={need.name} className="card flex min-w-0 flex-col gap-2.5 px-4 py-3.5">
      <div className="flex items-center gap-2.5">
        <PluginAvatar name={need.title} />
        <b className="min-w-0 flex-1 truncate text-ui font-semibold text-fg"><Shown text={need.title} /></b>
        <Tag>{SETUP.tag}</Tag>
      </div>
      <p className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]"><Shown text={need.says ? need.says.replace(/^Needs setup:\s*/, "").replace(/^./, (c) => c.toUpperCase()) : SETUP.plain(need.title)} /></p>
      <div>
        {need.says
          ? <Button size="xs" to="/plugins/marketplace" label={`${SETUP.button} ${need.title}`}>{SETUP.button}</Button>
          : <Button size="xs" busy={plugins.starting === need.name} label={`${SETUP.button} ${need.title}`} onClick={() => plugins.start(need.name)}>{SETUP.button}</Button>}
      </div>
    </section>
  );
}
