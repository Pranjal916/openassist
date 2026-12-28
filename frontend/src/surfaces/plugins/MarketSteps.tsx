/* The Marketplace's one path, Browse › Install › Scope › First use, as the prototype draws it under the filters: where this page is on it. Drawn on the catalog's pages only: the install page's own steps (`Stepper`) are its one progress row. Browse is the catalog,
 * Install is a plugin being fetched and checked, Scope is its card (what it can reach, which you accept), First use is the plugin's own page once it is in. A crumb
 * and not a stepper: nothing here is clickable, because the way along is the buttons on the page. */
const STEPS = ["Browse", "Install", "Scope", "First use"] as const;
export type MarketStep = (typeof STEPS)[number];

export function MarketSteps({ at }: { at: MarketStep }) {
  return (
    <ol aria-label="Marketplace steps" className="m-0 flex list-none flex-wrap items-center gap-x-1.5 p-0 text-meta text-fg-dimmer">
      {STEPS.map((step, i) => (
        <li key={step} className="flex items-center gap-1.5">
          {i > 0 ? <span aria-hidden="true">›</span> : null}
          <span aria-current={step === at ? "step" : undefined} className={step === at ? "font-semibold text-fg" : ""}>{step}</span>
        </li>
      ))}
    </ol>
  );
}
