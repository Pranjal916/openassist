/* The pieces Settings shares: the lever and connector shapes the server sends, the save signature,
 * and the three boxes the long page is built from: a Section (its address and heading), a Group (the
 * card that holds rows) and an Item (a title and a line of words, its control at the right). */
import type { ComponentPropsWithoutRef, ReactNode } from "react";

export type Setting = {
  key: string; label: string; help: string;
  kind: "int" | "float" | "bool" | "enum" | "string" | "list";
  unit?: string; choices: string[];
  minimum: number | null; maximum: number | null;
  value: number | boolean | string | string[];
  inert?: string;
  // "default" | "set" — whether this is the shown-not-silent default (e.g. `models.utility`'s
  // own alphabetical pick) or something the owner actually chose.
  source?: "default" | "set";
};
export type SettingsPayload = { settings: Setting[] };
export type Connector = {
  slug: string; name: string; vendor: string;
  manifest?: { disconnect?: string };
  siblings?: { slug: string; name: string }[];
  live: { known: boolean; connected: boolean; account: string | null; client_configured: boolean };
};
/** `setup` is the OAuth client's setup steps as a page shows them (`core.connectors.setup.setup_card(page=True)`). */
export type ConnectStatus = { items: Connector[]; hostd_reachable: boolean; setup?: string };

/** A lever's write. `said` is what the page's toast says of it in place of "Saved." (the main model's "Moved … to the top of your model order."), where the page has one. */
export type Save = (key: string, value: unknown, said?: string) => Promise<void>;

/* `errorText` and `Said` moved to `kernel/ui/feedback.tsx` — shared feedback atoms
 * belong in the kernel, not imported across surfaces (the three-rings rule). */


/** One section of the page. Its id is its address (`/settings/<id>`) and the side link's target. */
export function Section({ id, title, note, more, children }: {
  id: string; title: string; note?: string; more?: ReactNode; children: ReactNode;
}) {
  return (
    <section id={`set-${id}`} aria-labelledby={`set-${id}-h`} tabIndex={-1}
      className="mt-8 scroll-mt-6 first:mt-0">
      {/* `more` is the heading's own link, inside it as the prototype draws it (`<h2>Things you've allowed<a>All permissions</a></h2>`). */}
      <h2 id={`set-${id}-h`} className="m-0 mb-3 flex items-center gap-2 text-title font-semibold text-fg">
        {title}{more ? <span className="ml-auto text-body font-medium">{more}</span> : null}
      </h2>
      {children}
      {note ? <p className="m-0 mt-2 max-w-[var(--measure)] text-body text-fg-dimmer">{note}</p> : null}
    </section>
  );
}

/** A small heading over a Group when a section holds more than one. */
export function Label({ children, note }: { children: ReactNode; note?: string }) {
  return (
    <h3 className="m-0 mb-2 mt-5 flex flex-wrap items-baseline gap-x-2 text-ui font-semibold text-fg-dim">
      {children}{note ? <span className="text-meta font-normal text-fg-dimmer">{note}</span> : null}
    </h3>
  );
}

export function Group({ label, children }: { label?: string; children: ReactNode }) {
  return <ul aria-label={label} className="card m-0 list-none overflow-hidden p-0">{children}</ul>;
}

/** A row of a Group: `title` over `desc`, `children` at the right edge, `below` under both. */
export function Item({ title, desc, tag, below, children, ...rest }: {
  title: ReactNode; desc?: ReactNode; tag?: ReactNode; below?: ReactNode; children?: ReactNode;
} & Omit<ComponentPropsWithoutRef<"li">, "title" | "children">) {
  return (
    <li {...rest}
      className="flex min-h-14 scroll-mt-6 flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-0 flex-1 basis-56">
        <div className="flex flex-wrap items-center gap-2 text-lead font-semibold text-fg">{title}{tag}</div>
        {desc ? <div className="mt-px max-w-[var(--measure)] text-body text-fg-dim">{desc}</div> : null}
        {below}
      </div>
      {children}
    </li>
  );
}

/** The drawing of a switch, for a row that is itself the control (`SwitchRow`) or one that shows a setting it cannot yet change: a track and a knob, hidden from
 *  assistive technology, because the row names the setting and its state. */
export function SwitchDrawing({ on = false, dim = false }: { on?: boolean; dim?: boolean }) {
  return (
    <span aria-hidden="true" className={`relative inline-flex h-[1.625rem] w-[2.625rem] shrink-0 rounded-pill border ${dim ? "opacity-50" : ""} ${on ? "border-brand bg-brand" : "border-line-ctl bg-surface-3"}`}>
      <span className={`absolute top-[0.125rem] size-5 rounded-pill [box-shadow:var(--shadow-1)] ${on ? "left-[1.125rem] bg-brand-ink" : "left-[0.125rem] bg-surface"}`} />
    </span>
  );
}

/** A row that is one switch, as the prototype draws Push: the whole row is the control, `role="switch"`, named by its words, with the drawing at the right edge. */
export function SwitchRow({ title, desc, on, busy = false, onToggle, testId }: {
  title: ReactNode; desc?: ReactNode; on: boolean; busy?: boolean; onToggle: () => void; testId?: string;
}) {
  return (
    <li className="border-t border-line first:border-t-0">
      <button type="button" role="switch" aria-checked={on} aria-busy={busy || undefined} disabled={busy} data-testid={testId} onClick={onToggle}
        className="flex min-h-14 w-full cursor-pointer items-center gap-3 border-0 bg-transparent px-4 py-3 text-left text-fg hover:bg-surface-2 active:bg-surface-3 disabled:cursor-progress disabled:opacity-70">
        <span className="min-w-0 flex-1">
          <span className="block text-lead font-semibold">{title}</span>
          {desc ? <span className="mt-px block max-w-[var(--measure)] text-body text-fg-dim">{desc}</span> : null}
        </span>
        <SwitchDrawing on={on} />
      </button>
    </li>
  );
}
