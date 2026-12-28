/* THE ADDRESS OF A CHAT'S CHILD SESSIONS, `/chat/<id>/watch/<child>`: holds the lazy import, so the page and its log stay out of the entry chunk. */
import { lazy, Suspense } from "react";

import { Mono } from "../../kernel/ui/kit";

const WatchPage = lazy(() => import("./WatchPage"));

export function WatchRoute() {
  return (
    <Suspense fallback={<Mono dim>loading the child sessions…</Mono>}>
      <WatchPage />
    </Suspense>
  );
}
