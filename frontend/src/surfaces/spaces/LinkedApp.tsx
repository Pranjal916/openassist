/* A linked app: a service the owner runs that refuses to be shown inside another page (a budgeting app that sends `X-Frame-Options: SAMEORIGIN`), so the space names it and links out, with
 * no frame. The link opens in a new tab and says which address it opens. The name, the address and the line are the template's own words, drawn through `Shown`
 * all the same, since a package's space carries them too. The app's live tiles are blocks of watch rules beside this one. */
import type { SpaceApp } from "../../contract/wire";
import { hostOf } from "../../kernel/lib/format";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";

export function LinkedApp({ app, title }: { app: SpaceApp; title: string }) {
  return (
    <section aria-label={title} data-state="app" className="card flex min-w-0 flex-wrap items-center gap-4 px-[1.125rem] py-4">
      <span aria-hidden="true" className="grid h-11 w-11 shrink-0 place-items-center rounded-[0.75rem] bg-fg text-[1.125rem] font-bold text-bg">{app.name.charAt(0)}</span>
      <div className="min-w-[12.5rem] flex-1">
        <h3 className="m-0 text-head font-semibold text-fg"><Shown text={app.name} /></h3>
        <p className="m-0 font-mono text-meta text-fg-dim [overflow-wrap:anywhere]"><Shown text={hostOf(app.open)} /></p>
        <p className="m-0 mt-0.5 text-meta text-fg-dim"><Shown text={app.says} /></p>
      </div>
      <a href={app.open} target="_blank" rel="noopener noreferrer"
        className="inline-flex h-9 items-center justify-center gap-1.5 rounded-sm border border-brand bg-brand px-3.5 text-ui font-semibold text-brand-ink no-underline hover:bg-brand-2 max-nav:min-h-11">
        Open <Shown text={app.name} /><Icon name="external" size={14} />
      </a>
    </section>
  );
}
