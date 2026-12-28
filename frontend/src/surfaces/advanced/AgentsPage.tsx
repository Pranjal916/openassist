/* Advanced's Agents page, `/advanced/agents`: every agent at once, with its own heading, and `/advanced/agents/<name>` one agent's page: what it may touch, what it did last and
 * what it never does. Both are the read-only panels of `settings/roster/`, which How it works also draws as a section. */
import { Suspense, lazy } from "react";
import { useLocation } from "react-router-dom";

import { Page } from "../../kernel/ui/kit";

const Roster = lazy(() => import("../settings/roster/Roster"));

export default function AgentsPage() {
  const [name] = useLocation().pathname.replace(/^\/advanced\/agents\/?/, "").split("/");
  return (
    <Page title="Agents">
      <Suspense fallback={null}><Roster name={name || undefined} /></Suspense>
    </Page>
  );
}
