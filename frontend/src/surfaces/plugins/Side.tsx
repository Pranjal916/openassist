/* A card of the side column of a plugin's page. */
import type { ReactNode } from "react";

/** A card of the side column: the prototype's `h3` in a card, where Card's own title is an `h2`. */
export function Side({ title, id, children }: { title: string; id?: string; children: ReactNode }) {
  return (
    <section id={id} className="card card-pad min-w-0">
      <h3 className="m-0 mb-3 text-ui font-semibold text-fg">{title}</h3>
      {children}
    </section>
  );
}
